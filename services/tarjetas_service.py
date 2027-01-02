import calendar
import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from core.timezone import (
    current_local_time,
    get_user_timezone,
    to_local_date,
    to_local_time,
    today_local,
)
from models.categoria import Categoria, TipoMovimientoEnum
from models.cuenta import Cuenta
from models.flujo import Flujo
from models.tarjeta import TarjetaCorte, TarjetaPagoVinculado, TarjetaPlanCuotas
from models.transferencia import Transferencia
from services.cuentas_service import _get_or_create_categoria, calcular_saldos_por_cuenta


def tmv_to_ea(tmv_pct: float) -> float:
    if tmv_pct <= 0:
        return 0.0
    return round(((1.0 + tmv_pct / 100.0) ** 12 - 1.0) * 100.0, 4)


def ea_to_tmv(ea_pct: float) -> float:
    if ea_pct <= 0:
        return 0.0
    return round(((1.0 + ea_pct / 100.0) ** (1.0 / 12.0) - 1.0) * 100.0, 4)


def _clamp_date(year: int, month: int, day: int) -> date:
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(max(1, day), last_day))


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return total // 12, (total % 12) + 1


def calcular_fechas_ciclo(
    ref_date: date, dia_corte: int | None, dia_pago: int | None
) -> tuple[date, date, date]:
    corte_day = dia_corte or 15
    pago_day = dia_pago or 4

    corte_actual = _clamp_date(ref_date.year, ref_date.month, corte_day)
    if ref_date <= corte_actual:
        periodo_fin = corte_actual
        prev_y, prev_m = _shift_month(ref_date.year, ref_date.month, -1)
    else:
        next_y, next_m = _shift_month(ref_date.year, ref_date.month, 1)
        periodo_fin = _clamp_date(next_y, next_m, corte_day)
        prev_y, prev_m = ref_date.year, ref_date.month

    prev_corte = _clamp_date(prev_y, prev_m, corte_day)
    periodo_inicio = prev_corte + timedelta(days=1)

    if pago_day > corte_day:
        fecha_pago = _clamp_date(periodo_fin.year, periodo_fin.month, pago_day)
    else:
        py, pm = _shift_month(periodo_fin.year, periodo_fin.month, 1)
        fecha_pago = _clamp_date(py, pm, pago_day)

    return periodo_inicio, periodo_fin, fecha_pago


def siguiente_ciclo(
    periodo_fin_actual: date, dia_corte: int | None, dia_pago: int | None
) -> tuple[date, date, date]:
    corte_day = dia_corte or periodo_fin_actual.day
    pago_day = dia_pago or 4

    ny, nm = _shift_month(periodo_fin_actual.year, periodo_fin_actual.month, 1)
    nuevo_fin = _clamp_date(ny, nm, corte_day)
    nuevo_inicio = periodo_fin_actual + timedelta(days=1)

    if pago_day > corte_day:
        nueva_pago = _clamp_date(nuevo_fin.year, nuevo_fin.month, pago_day)
    else:
        py, pm = _shift_month(nuevo_fin.year, nuevo_fin.month, 1)
        nueva_pago = _clamp_date(py, pm, pago_day)

    return nuevo_inicio, nuevo_fin, nueva_pago


def get_credit_card_or_404(db: Session, usuario_id: str, cuenta_id: int) -> Cuenta:
    cuenta = (
        db.query(Cuenta)
        .filter(
            Cuenta.id == cuenta_id,
            Cuenta.usuario_id == usuario_id,
            Cuenta.tipo == "tarjeta_credito",
        )
        .first()
    )
    if not cuenta:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tarjeta de crédito no encontrada",
        )
    return cuenta


def serialize_corte(corte: TarjetaCorte) -> dict:
    min_calc = float(corte.pago_minimo_calculado or 0)
    tot_calc = float(corte.pago_total_calculado or 0)
    min_man = float(corte.pago_minimo_manual) if corte.pago_minimo_manual is not None else None
    tot_man = float(corte.pago_total_manual) if corte.pago_total_manual is not None else None
    has_manual = (
        min_man is not None
        or tot_man is not None
        or str(corte.origen) == "manual"
    )
    return {
        "id": int(corte.id),  # type: ignore[arg-type]
        "cuenta_id": int(corte.cuenta_id),  # type: ignore[arg-type]
        "periodo_inicio": corte.periodo_inicio,
        "periodo_fin": corte.periodo_fin,
        "fecha_limite_pago": corte.fecha_limite_pago,
        "pago_minimo_calculado": round(min_calc, 2),
        "pago_total_calculado": round(tot_calc, 2),
        "pago_minimo_manual": round(min_man, 2) if min_man is not None else None,
        "pago_total_manual": round(tot_man, 2) if tot_man is not None else None,
        "pago_minimo_efectivo": round(min_man if min_man is not None else min_calc, 2),
        "pago_total_efectivo": round(tot_man if tot_man is not None else tot_calc, 2),
        "intereses_corrientes": (
            round(float(corte.intereses_corrientes), 2)
            if corte.intereses_corrientes is not None
            else None
        ),
        "intereses_mora": round(float(corte.intereses_mora or 0), 2),
        "otros_cargos": (
            round(float(corte.otros_cargos), 2) if corte.otros_cargos is not None else None
        ),
        "saldo_anterior": round(float(corte.saldo_anterior or 0), 2),
        "pagos_abonos": round(float(corte.pagos_abonos or 0), 2),
        "estado": str(corte.estado),
        "monto_pagado": round(float(corte.monto_pagado or 0), 2),
        "fecha_pago_real": corte.fecha_pago_real,
        "origen": str(corte.origen),
        "tiene_ajuste_manual": has_manual,
        "notas": corte.notas,
    }


def serialize_plan(plan: TarjetaPlanCuotas) -> dict:
    return {
        "id": int(plan.id),  # type: ignore[arg-type]
        "cuenta_id": int(plan.cuenta_id),  # type: ignore[arg-type]
        "flujo_id": int(plan.flujo_id) if plan.flujo_id is not None else None,  # type: ignore[arg-type]
        "numero_autorizacion": plan.numero_autorizacion,
        "descripcion": str(plan.descripcion),
        "tipo_operacion": str(plan.tipo_operacion),
        "fecha_compra": plan.fecha_compra,
        "valor_original": round(float(plan.valor_original), 2),
        "num_cuotas": int(plan.num_cuotas),  # type: ignore[arg-type]
        "cuota_actual": int(plan.cuota_actual),  # type: ignore[arg-type]
        "cuota_capital": round(float(plan.cuota_capital), 2),
        "saldo_pendiente": round(float(plan.saldo_pendiente), 2),
        "tasa_mensual": round(float(plan.tasa_mensual or 0), 4),
        "tasa_ea": round(float(plan.tasa_ea or 0), 4),
        "moneda_original": plan.moneda_original,
        "valor_moneda_original": (
            round(float(plan.valor_moneda_original), 2)
            if plan.valor_moneda_original is not None
            else None
        ),
        "activo": bool(plan.activo),
        "notas": plan.notas,
    }


@dataclass
class _SimPlan:
    descripcion: str
    tipo_operacion: str
    fecha_compra: date
    cuota_capital: float
    saldo: float
    tasa_mensual: float
    cuota_actual: int
    num_cuotas: int


def _resolve_anchor_cycle(
    today: date, cuenta: Cuenta, cortes: list[TarjetaCorte]
) -> tuple[date, date, date, bool]:
    """Returns (periodo_inicio, periodo_fin, fecha_limite_pago, is_anchored_on_statement)."""
    dia_corte = int(cuenta.dia_corte) if cuenta.dia_corte is not None else 15  # type: ignore[arg-type]
    dia_pago = int(cuenta.dia_pago) if cuenta.dia_pago is not None else 4  # type: ignore[arg-type]

    open_statements = [
        c
        for c in cortes
        if str(c.estado) in ("facturado", "parcial") and c.fecha_limite_pago >= today
    ]
    if open_statements:
        latest = max(open_statements, key=lambda c: c.periodo_fin)
        return latest.periodo_inicio, latest.periodo_fin, latest.fecha_limite_pago, True

    inicio, fin, pago = calcular_fechas_ciclo(today, dia_corte, dia_pago)
    return inicio, fin, pago, False


def _simulate_cycles(
    cuenta: Cuenta,
    planes: list[TarjetaPlanCuotas],
    cortes_by_fin: dict[date, TarjetaCorte],
    today: date,
    meses: int,
    abono_extra_mensual: float = 0.0,
    pago_fijo_mensual: float | None = None,
) -> tuple[list[dict], date | None, float]:
    dia_corte = int(cuenta.dia_corte) if cuenta.dia_corte is not None else 15  # type: ignore[arg-type]
    dia_pago = int(cuenta.dia_pago) if cuenta.dia_pago is not None else 4  # type: ignore[arg-type]
    cuota_manejo_default = float(cuenta.cuota_manejo_mensual or 0)
    comision_avance_default = float(cuenta.comision_avance_default or 0)

    sim_plans = [
        _SimPlan(
            descripcion=str(p.descripcion),
            tipo_operacion=str(p.tipo_operacion),
            fecha_compra=p.fecha_compra,  # type: ignore[arg-type]
            cuota_capital=float(p.cuota_capital),
            saldo=float(p.saldo_pendiente),
            tasa_mensual=float(p.tasa_mensual or 0),
            cuota_actual=int(p.cuota_actual),  # type: ignore[arg-type]
            num_cuotas=int(p.num_cuotas),  # type: ignore[arg-type]
        )
        for p in planes
        if p.activo and float(p.saldo_pendiente) > 0.009
    ]

    all_cortes = list(cortes_by_fin.values())
    periodo_inicio, periodo_fin, fecha_limite_pago, anchored = _resolve_anchor_cycle(
        today, cuenta, all_cortes
    )

    ciclos: list[dict] = []
    fecha_libre: date | None = None
    intereses_totales = 0.0

    for idx in range(meses):
        saved = cortes_by_fin.get(periodo_fin)
        eff_inicio = saved.periodo_inicio if saved is not None else periodo_inicio
        eff_fin = saved.periodo_fin if saved is not None else periodo_fin
        eff_pago = saved.fecha_limite_pago if saved is not None else fecha_limite_pago

        is_facturado_anchor = (
            idx == 0 and anchored and saved is not None and str(saved.estado) in ("facturado", "parcial")
        )

        saldo_inicial = round(sum(p.saldo for p in sim_plans if p.saldo > 0.009 and p.fecha_compra <= eff_fin), 2)

        capital_cuotas = 0.0
        intereses_calc = 0.0
        comisiones_avances = 0.0
        cuotas_finalizan: list[str] = []

        eligible_plans = [p for p in sim_plans if p.saldo > 0.009 and p.fecha_compra <= eff_fin]

        for p in eligible_plans:
            cap = min(p.cuota_capital, p.saldo) if p.cuota_capital > 0 else p.saldo
            # Guarantee final installment clears tiny rounding dust
            if p.cuota_actual + 1 >= p.num_cuotas:
                cap = p.saldo
            capital_cuotas += cap

            if not is_facturado_anchor and p.tasa_mensual > 0:
                if p.cuota_actual == 0 and p.fecha_compra >= eff_inicio:
                    dias = max(1, (eff_fin - p.fecha_compra).days)
                    intereses_calc += p.saldo * (p.tasa_mensual / 100.0) * (dias / 30.0)
                else:
                    intereses_calc += p.saldo * (p.tasa_mensual / 100.0)

            if not is_facturado_anchor and p.tipo_operacion == "avance" and p.cuota_actual == 0:
                comisiones_avances += comision_avance_default

        cuota_manejo = cuota_manejo_default if (saldo_inicial > 0 or cuota_manejo_default > 0) else 0.0
        otros_cargos_calc = round(cuota_manejo + comisiones_avances, 2)
        intereses_calc = round(intereses_calc, 2)

        if saved is not None and saved.intereses_corrientes is not None:
            intereses_eff = round(float(saved.intereses_corrientes), 2)
        else:
            intereses_eff = intereses_calc

        intereses_mora = round(float(saved.intereses_mora or 0), 2) if saved is not None else 0.0

        if saved is not None and saved.otros_cargos is not None:
            otros_cargos_eff = round(float(saved.otros_cargos), 2)
        else:
            otros_cargos_eff = otros_cargos_calc

        if is_facturado_anchor and saved is not None:
            min_calc = float(saved.pago_minimo_calculado or 0)
            tot_calc = float(saved.pago_total_calculado or 0)
            if min_calc <= 0:
                min_calc = float(math.ceil(capital_cuotas + intereses_eff + intereses_mora + otros_cargos_eff))
            if tot_calc <= 0:
                tot_calc = float(math.ceil(saldo_inicial + intereses_eff + intereses_mora + otros_cargos_eff))
        else:
            raw_min = capital_cuotas + intereses_eff + intereses_mora + otros_cargos_eff
            raw_tot = saldo_inicial + intereses_eff + intereses_mora + otros_cargos_eff
            min_calc = float(math.ceil(raw_min)) if (saldo_inicial > 0 or otros_cargos_eff > 0) else 0.0
            tot_calc = float(math.ceil(raw_tot)) if (saldo_inicial > 0 or otros_cargos_eff > 0) else 0.0

        min_manual = (
            float(saved.pago_minimo_manual)
            if (saved is not None and saved.pago_minimo_manual is not None)
            else None
        )
        tot_manual = (
            float(saved.pago_total_manual)
            if (saved is not None and saved.pago_total_manual is not None)
            else None
        )
        min_eff = round(min_manual if min_manual is not None else min_calc, 2)
        tot_eff = round(tot_manual if tot_manual is not None else tot_calc, 2)

        tiene_ajuste = saved is not None and (
            min_manual is not None or tot_manual is not None or str(saved.origen) == "manual"
        )
        estado = str(saved.estado) if saved is not None else "proyectado"
        origen = str(saved.origen) if saved is not None else "calculado"

        if saldo_inicial > 0:
            intereses_totales += intereses_eff + intereses_mora

        # Advance balances:
        # When anchored on an imported/facturado statement, current balances in DB already reflect
        # the post-billing remaining principal, so cycle 0 shows the statement without double-subtracting.
        if is_facturado_anchor:
            for p in eligible_plans:
                if p.cuota_actual >= p.num_cuotas or p.saldo <= 0.009:
                    cuotas_finalizan.append(p.descripcion)
            extra_principal = 0.0
            if pago_fijo_mensual is not None and pago_fijo_mensual > min_eff:
                extra_principal = pago_fijo_mensual - min_eff
            elif abono_extra_mensual > 0:
                extra_principal = abono_extra_mensual
        else:
            for p in eligible_plans:
                cap = min(p.cuota_capital, p.saldo) if p.cuota_capital > 0 else p.saldo
                if p.cuota_actual + 1 >= p.num_cuotas:
                    cap = p.saldo
                p.saldo = max(0.0, round(p.saldo - cap, 2))
                p.cuota_actual += 1
                if p.saldo <= 0.009:
                    p.saldo = 0.0
                    cuotas_finalizan.append(p.descripcion)

            extra_principal = 0.0
            if pago_fijo_mensual is not None and saldo_inicial > 0:
                extra_principal = max(0.0, pago_fijo_mensual - min_eff)
            elif abono_extra_mensual > 0 and saldo_inicial > 0:
                extra_principal = abono_extra_mensual

        # Apply extra payment using avalanche (highest interest rate first)
        if extra_principal > 0:
            ordered = sorted(
                [p for p in sim_plans if p.saldo > 0.009 and p.fecha_compra <= eff_fin],
                key=lambda x: (-x.tasa_mensual, x.saldo),
            )
            rem = extra_principal
            for p in ordered:
                if rem <= 0.009:
                    break
                applied = min(rem, p.saldo)
                p.saldo = max(0.0, round(p.saldo - applied, 2))
                rem = round(rem - applied, 2)
                if p.saldo <= 0.009 and p.descripcion not in cuotas_finalizan:
                    p.saldo = 0.0
                    cuotas_finalizan.append(p.descripcion)

        saldo_final = round(sum(p.saldo for p in sim_plans if p.saldo > 0.009), 2)
        if saldo_inicial > 0 and saldo_final <= 0.009 and fecha_libre is None:
            fecha_libre = eff_pago

        ciclos.append(
            {
                "indice": idx + 1,
                "corte_id": int(saved.id) if saved is not None else None,  # type: ignore[arg-type]
                "periodo_inicio": eff_inicio,
                "periodo_fin": eff_fin,
                "fecha_limite_pago": eff_pago,
                "capital_cuotas": round(capital_cuotas, 2),
                "intereses_corrientes": intereses_eff,
                "intereses_mora": intereses_mora,
                "otros_cargos": otros_cargos_eff,
                "cuota_manejo": round(cuota_manejo, 2),
                "comisiones_avances": round(comisiones_avances, 2),
                "pago_minimo_calculado": round(min_calc, 2),
                "pago_total_calculado": round(tot_calc, 2),
                "pago_minimo_efectivo": min_eff,
                "pago_total_efectivo": tot_eff,
                "saldo_inicial": saldo_inicial,
                "saldo_final": saldo_final,
                "estado": estado,
                "tiene_ajuste_manual": tiene_ajuste,
                "origen": origen,
                "cuotas_finalizan": cuotas_finalizan,
                "notas": saved.notas if saved is not None else None,
            }
        )

        periodo_inicio, periodo_fin, fecha_limite_pago = siguiente_ciclo(
            eff_fin, dia_corte, dia_pago
        )

    return ciclos, fecha_libre, round(intereses_totales, 2)


_VALID_RATE_TYPES = {
    "compra_una_cuota",
    "compra_cuotas",
    "compra_internacional",
    "avances",
    "impuestos",
    "mora",
    "otra",
}


def normalize_tasas_interes(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        etiqueta = str(item.get("etiqueta") or "").strip()[:80]
        if not etiqueta:
            continue
        tipo = str(item.get("tipo") or "otra")
        if tipo not in _VALID_RATE_TYPES:
            tipo = "otra"
        key = (tipo, etiqueta.lower())
        if key in seen:
            continue
        seen.add(key)
        try:
            tmv = max(0.0, round(float(item.get("tasa_mensual") or 0), 4))
        except (TypeError, ValueError):
            tmv = 0.0
        try:
            tea = max(0.0, round(float(item.get("tasa_ea") or 0), 4))
        except (TypeError, ValueError):
            tea = 0.0
        if tmv > 0 and tea <= 0:
            tea = tmv_to_ea(tmv)
        elif tea > 0 and tmv <= 0:
            tmv = ea_to_tmv(tea)
        out.append(
            {
                "tipo": tipo,
                "etiqueta": etiqueta,
                "tasa_mensual": tmv,
                "tasa_ea": tea,
            }
        )
    return out


def resolve_default_rate_for_operation(
    cuenta: Cuenta, tipo_operacion: str, num_cuotas: int
) -> tuple[float, float]:
    rates = normalize_tasas_interes(cuenta.tasas_interes_detalle)
    def_mv = round(float(cuenta.tasa_mensual_default or 0), 4)
    def_ea = round(float(cuenta.tasa_ea_default or 0), 4)
    if def_mv > 0 and def_ea <= 0:
        def_ea = tmv_to_ea(def_mv)

    if tipo_operacion == "avance":
        match = next((r for r in rates if r["tipo"] == "avances" and r["tasa_mensual"] > 0), None)
        if match:
            return match["tasa_mensual"], match["tasa_ea"]
        return def_mv, def_ea

    if num_cuotas <= 1:
        match = next((r for r in rates if r["tipo"] == "compra_una_cuota"), None)
        if match:
            return match["tasa_mensual"], match["tasa_ea"]
        return 0.0, 0.0

    match = next((r for r in rates if r["tipo"] == "compra_cuotas" and r["tasa_mensual"] > 0), None)
    if match:
        return match["tasa_mensual"], match["tasa_ea"]
    return def_mv, def_ea


def registrar_compra_tarjeta(
    db: Session,
    usuario_id: str,
    cuenta: Cuenta,
    data,
) -> dict:
    cid = int(cuenta.id)  # type: ignore[arg-type]
    user_tz = get_user_timezone(db, usuario_id)
    if data.registrar_en_flujo and data.fecha > today_local(user_tz):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se pueden registrar compras confirmadas con fecha futura",
        )

    desc = data.descripcion.strip()
    monto_dec = Decimal(str(round(float(data.monto), 2)))
    num_cuotas = max(1, int(data.num_cuotas))
    cuota_capital = (monto_dec / Decimal(num_cuotas)).quantize(Decimal("0.01"))

    if data.sin_interes:
        tmv, tea = 0.0, 0.0
    elif data.tasa_mensual is not None:
        tmv = round(float(data.tasa_mensual), 4)
        tea = round(float(data.tasa_ea), 4) if data.tasa_ea is not None else tmv_to_ea(tmv)
    elif data.tasa_ea is not None:
        tea = round(float(data.tasa_ea), 4)
        tmv = ea_to_tmv(tea)
    else:
        tmv, tea = resolve_default_rate_for_operation(cuenta, data.tipo_operacion, num_cuotas)

    flujo = None
    if data.registrar_en_flujo:
        if data.categoria_id is not None:
            cat = (
                db.query(Categoria)
                .filter(Categoria.id == data.categoria_id, Categoria.usuario_id == usuario_id)
                .first()
            )
            if not cat:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Categoría no encontrada",
                )
        else:
            cat = _get_or_create_categoria(db, usuario_id, "Compras", "Egreso")

        flujo = Flujo(
            usuario_id=usuario_id,
            fecha=data.fecha,
            hora=current_local_time(user_tz),
            descripcion=desc,
            categoria_id=int(cat.id),  # type: ignore[arg-type]
            cuenta_id=cid,
            tipo_movimiento=TipoMovimientoEnum("Egreso"),
            tipo_egreso=data.tipo_egreso,
            estado="Confirmado",
            monto=monto_dec,
        )
        db.add(flujo)
        db.flush()

    plan = TarjetaPlanCuotas(
        usuario_id=usuario_id,
        cuenta_id=cid,
        flujo_id=int(flujo.id) if flujo is not None else None,  # type: ignore[arg-type]
        descripcion=desc,
        tipo_operacion=data.tipo_operacion,
        fecha_compra=data.fecha,
        valor_original=monto_dec,
        num_cuotas=num_cuotas,
        cuota_actual=0,
        cuota_capital=cuota_capital,
        saldo_pendiente=monto_dec,
        tasa_mensual=Decimal(str(round(tmv, 4))),
        tasa_ea=Decimal(str(round(tea, 4))),
        moneda_original=data.moneda_original.strip().upper()[:8] if data.moneda_original else None,
        valor_moneda_original=data.valor_moneda_original,
        activo=True,
        notas=data.notas.strip() if data.notas else None,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)

    interes_primer_mes = round(float(monto_dec) * (tmv / 100.0), 2)
    cuota_mensual_est = round(float(cuota_capital) + interes_primer_mes, 2)
    return {
        "flujo_id": int(flujo.id) if flujo is not None else None,  # type: ignore[arg-type]
        "plan": serialize_plan(plan),
        "cuota_mensual_estimada": cuota_mensual_est,
        "interes_primer_mes_estimado": interes_primer_mes,
    }


_MERCHANT_ALIASES: list[tuple[str, ...]] = [
    ("amazon", "amzn", "kindle", "prime video"),
    ("mercadolibre", "mercado libre", "mercpago", "mercado pago", "meli"),
    ("anthropic", "claude"),
    ("openai", "chatgpt"),
    ("aliexpress", "ali express", "alibaba"),
    ("temu",),
    ("shein",),
    ("hbomax", "hbo max", "hbo"),
    ("google", "play store"),
    ("apple", "icloud", "app store"),
    ("netflix",),
    ("spotify",),
    ("disney",),
    ("uber",),
    ("rappi",),
    ("falabella", "linio"),
    ("unidrogas",),
]


def _normalize_match_text(value: str | None) -> str:
    nfkd = unicodedata.normalize("NFKD", value or "")
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped).strip().lower()


def _share_merchant_signal(a: str | None, b: str | None) -> bool:
    na = _normalize_match_text(a)
    nb = _normalize_match_text(b)
    if not na or not nb:
        return False
    for group in _MERCHANT_ALIASES:
        if any(kw in na for kw in group) and any(kw in nb for kw in group):
            return True
    stop = {"compra", "pago", "tarjeta", "cuota", "cuotas", "sub", "com", "col", "colombia", "web", "app", "usd", "cop", "sucursal", "virtual"}
    ta = {t for t in re.split(r"[^a-z0-9]+", na) if len(t) >= 3 and t not in stop}
    tb = {t for t in re.split(r"[^a-z0-9]+", nb) if len(t) >= 3 and t not in stop}
    return bool(ta & tb)


def _find_matching_plan(
    existing_plans: list[TarjetaPlanCuotas],
    matched_ids: set[int],
    item,
) -> TarjetaPlanCuotas | None:
    unmatched = [p for p in existing_plans if int(p.id) not in matched_ids]  # type: ignore[arg-type]
    if not unmatched:
        return None

    item_val = float(item.valor_original)
    item_date: date = item.fecha_compra

    # 1. Exact authorization code within ±5 days
    if item.numero_autorizacion:
        auth = item.numero_autorizacion.strip()
        for p in unmatched:
            if p.numero_autorizacion and p.numero_autorizacion.strip() == auth:
                if abs((p.fecha_compra - item_date).days) <= 5:  # type: ignore[operator]
                    return p

    # 2. Exact normalized description + exact date + near-exact amount
    item_norm = _normalize_match_text(item.descripcion)
    val_tol_strict = max(50.0, item_val * 0.01)
    for p in unmatched:
        if (
            _normalize_match_text(str(p.descripcion)) == item_norm
            and p.fecha_compra == item_date
            and abs(float(p.valor_original) - item_val) <= val_tol_strict
        ):
            return p

    # 3. Fuzzy match for manually recorded purchases (no authorization code yet)
    val_tol_fuzzy = max(500.0, item_val * 0.05)
    best: tuple[int, float, TarjetaPlanCuotas] | None = None
    for p in unmatched:
        if p.numero_autorizacion is not None:
            continue
        day_diff = abs((p.fecha_compra - item_date).days)  # type: ignore[operator]
        if day_diff > 4:
            continue
        amt_diff = abs(float(p.valor_original) - item_val)
        if amt_diff > val_tol_fuzzy:
            continue
        has_signal = _share_merchant_signal(str(p.descripcion), item.descripcion)
        exact_amt_close_date = amt_diff <= 1.0 and day_diff <= 2
        if not (has_signal or exact_amt_close_date):
            continue
        score = (0 if has_signal else 1, day_diff + amt_diff / max(1.0, item_val))
        if best is None or (score[0], score[1]) < (best[0], best[1]):
            best = (score[0], score[1], p)

    return best[2] if best is not None else None


def _find_matching_egreso_flujo(
    flujos: list[Flujo],
    used_flujo_ids: set[int],
    fecha: date,
    monto: float,
) -> Flujo | None:
    tol = max(500.0, monto * 0.05)
    best: tuple[int, float, Flujo] | None = None
    for f in flujos:
        fid = int(f.id)  # type: ignore[arg-type]
        if fid in used_flujo_ids:
            continue
        day_diff = abs((f.fecha - fecha).days)  # type: ignore[operator]
        if day_diff > 4:
            continue
        amt_diff = abs(float(f.monto) - monto)
        if amt_diff > tol:
            continue
        if best is None or (day_diff, amt_diff) < (best[0], best[1]):
            best = (day_diff, amt_diff, f)
    return best[2] if best is not None else None


def confirmar_extracto_tarjeta(
    db: Session,
    usuario_id: str,
    cuenta: Cuenta,
    data,
) -> dict:
    cid = int(cuenta.id)  # type: ignore[arg-type]
    user_tz = get_user_timezone(db, usuario_id)
    today = today_local(user_tz)

    config_actualizada = False
    if data.actualizar_config_tarjeta:
        cuenta.dia_corte = data.periodo_fin.day
        cuenta.dia_pago = data.fecha_limite_pago.day
        if data.ultimos_digitos:
            cuenta.ultimos_digitos = data.ultimos_digitos
        if data.cupo_total is not None and data.cupo_total > 0:
            cuenta.cupo_credito = data.cupo_total
        if data.cuota_manejo_mensual is not None:
            cuenta.cuota_manejo_mensual = data.cuota_manejo_mensual
        if data.entidad and data.entidad.strip().lower() != "desconocida" and not cuenta.institucion:
            cuenta.institucion = data.entidad.strip()[:80]
        if data.tasas_interes:
            cuenta.tasas_interes_detalle = [item.model_dump() for item in data.tasas_interes]
        if data.tasa_mensual_default is not None and data.tasa_mensual_default > 0:
            cuenta.tasa_mensual_default = data.tasa_mensual_default
            cuenta.tasa_ea_default = (
                data.tasa_ea_default
                if data.tasa_ea_default is not None and data.tasa_ea_default > 0
                else Decimal(str(tmv_to_ea(float(data.tasa_mensual_default))))
            )
        elif data.tasas_interes:
            std_rate = next(
                (r for r in data.tasas_interes if r.tipo == "compra_cuotas" and r.tasa_mensual > 0),
                None,
            ) or next(
                (r for r in data.tasas_interes if r.tipo == "compra_internacional" and r.tasa_mensual > 0),
                None,
            )
            if std_rate is not None:
                cuenta.tasa_mensual_default = Decimal(str(round(std_rate.tasa_mensual, 4)))
                cuenta.tasa_ea_default = Decimal(
                    str(
                        round(std_rate.tasa_ea, 4)
                        if std_rate.tasa_ea > 0
                        else tmv_to_ea(std_rate.tasa_mensual)
                    )
                )
        config_actualizada = True

    periodo_inicio = data.periodo_inicio or (data.periodo_fin - timedelta(days=29))
    corte = (
        db.query(TarjetaCorte)
        .filter(
            TarjetaCorte.usuario_id == usuario_id,
            TarjetaCorte.cuenta_id == cid,
            TarjetaCorte.periodo_fin == data.periodo_fin,
        )
        .first()
    )
    if corte is None:
        corte = TarjetaCorte(
            usuario_id=usuario_id,
            cuenta_id=cid,
            periodo_inicio=periodo_inicio,
            periodo_fin=data.periodo_fin,
            fecha_limite_pago=data.fecha_limite_pago,
            origen="extracto_pdf",
        )
        db.add(corte)
        db.flush()

    corte.periodo_inicio = periodo_inicio
    corte.fecha_limite_pago = data.fecha_limite_pago
    corte.pago_minimo_calculado = data.pago_minimo
    corte.pago_total_calculado = data.pago_total
    corte.pago_minimo_manual = data.pago_minimo if data.usar_montos_extracto_como_manual else None
    corte.pago_total_manual = data.pago_total if data.usar_montos_extracto_como_manual else None
    corte.saldo_anterior = data.saldo_anterior
    corte.intereses_corrientes = data.intereses_corrientes
    corte.intereses_mora = data.intereses_mora
    corte.otros_cargos = data.otros_cargos
    corte.pagos_abonos = data.pagos_abonos
    corte.origen = "extracto_pdf"

    pagado_prev = float(corte.monto_pagado or 0)
    pago_total_f = float(data.pago_total)
    pago_min_f = float(data.pago_minimo)
    if (
        pago_total_f <= 0.009
        or pagado_prev >= pago_total_f - 0.01
        or (pago_min_f > 0.009 and pagado_prev >= pago_min_f - 0.01)
    ):
        corte.estado = "pagado"
    elif pagado_prev > 0.009:
        corte.estado = "parcial"
    else:
        corte.estado = "facturado"

    if data.notas is not None:
        corte.notas = data.notas

    existing_plans = (
        db.query(TarjetaPlanCuotas)
        .filter(
            TarjetaPlanCuotas.usuario_id == usuario_id,
            TarjetaPlanCuotas.cuenta_id == cid,
        )
        .all()
    )
    matched_ids: set[int] = set()

    egreso_flujos: list[Flujo] = []
    used_flujo_ids: set[int] = {
        int(p.flujo_id) for p in existing_plans if p.flujo_id is not None  # type: ignore[arg-type]
    }
    if data.crear_flujos_faltantes:
        egreso_flujos = (
            db.query(Flujo)
            .filter(
                Flujo.usuario_id == usuario_id,
                Flujo.cuenta_id == cid,
                Flujo.tipo_movimiento == "Egreso",
                Flujo.fecha >= periodo_inicio - timedelta(days=5),
                Flujo.fecha <= data.periodo_fin + timedelta(days=5),
            )
            .all()
        )

    planes_creados = 0
    planes_actualizados = 0
    planes_cerrados = 0
    flujos_creados = 0
    default_compra_cat: Categoria | None = None

    for item in data.movimientos:
        if not item.incluir or item.es_cargo_resumen:
            continue

        existing = _find_matching_plan(existing_plans, matched_ids, item)

        tmv = round(item.tasa_mensual, 4)
        tea = round(item.tasa_ea, 4) if item.tasa_ea else tmv_to_ea(tmv)
        saldo = max(0.0, round(item.saldo_pendiente, 2))
        activo = saldo > 0.009
        cuota_act = min(item.cuota_actual, item.num_cuotas)
        valor_dec = Decimal(str(round(item.valor_original, 2)))

        if existing is not None:
            was_active = bool(existing.activo)
            was_manual = existing.numero_autorizacion is None

            existing.cuota_actual = cuota_act
            existing.num_cuotas = item.num_cuotas
            existing.cuota_capital = Decimal(str(round(item.cuota_capital, 2)))
            existing.saldo_pendiente = Decimal(str(saldo))
            existing.tasa_mensual = Decimal(str(tmv))
            existing.tasa_ea = Decimal(str(tea))
            existing.activo = activo
            existing.tipo_operacion = item.tipo_operacion
            if item.numero_autorizacion and not existing.numero_autorizacion:
                existing.numero_autorizacion = item.numero_autorizacion
            if item.moneda_original:
                existing.moneda_original = item.moneda_original
            if item.valor_moneda_original is not None:
                existing.valor_moneda_original = Decimal(str(round(item.valor_moneda_original, 2)))

            if was_manual:
                existing.fecha_compra = item.fecha_compra
                existing.valor_original = valor_dec
                if existing.flujo_id is not None:
                    linked_flujo = (
                        db.query(Flujo)
                        .filter(Flujo.id == existing.flujo_id, Flujo.usuario_id == usuario_id)
                        .first()
                    )
                    if linked_flujo is not None:
                        linked_flujo.monto = valor_dec
                        if item.fecha_compra <= today:
                            linked_flujo.fecha = item.fecha_compra

            matched_ids.add(int(existing.id))  # type: ignore[arg-type]
            if was_active and not activo:
                planes_cerrados += 1
            else:
                planes_actualizados += 1
            plan_ref = existing
        else:
            plan = TarjetaPlanCuotas(
                usuario_id=usuario_id,
                cuenta_id=cid,
                numero_autorizacion=item.numero_autorizacion,
                descripcion=item.descripcion.strip(),
                tipo_operacion=item.tipo_operacion,
                fecha_compra=item.fecha_compra,
                valor_original=valor_dec,
                num_cuotas=item.num_cuotas,
                cuota_actual=cuota_act,
                cuota_capital=Decimal(str(round(item.cuota_capital, 2))),
                saldo_pendiente=Decimal(str(saldo)),
                tasa_mensual=Decimal(str(tmv)),
                tasa_ea=Decimal(str(tea)),
                moneda_original=item.moneda_original,
                valor_moneda_original=(
                    Decimal(str(round(item.valor_moneda_original, 2)))
                    if item.valor_moneda_original is not None
                    else None
                ),
                activo=activo,
            )
            db.add(plan)
            db.flush()
            existing_plans.append(plan)
            matched_ids.add(int(plan.id))  # type: ignore[arg-type]
            planes_creados += 1
            plan_ref = plan

        if (
            data.crear_flujos_faltantes
            and plan_ref.flujo_id is None
            and periodo_inicio <= item.fecha_compra <= data.periodo_fin
            and item.fecha_compra <= today
        ):
            found_flujo = _find_matching_egreso_flujo(
                egreso_flujos,
                used_flujo_ids,
                item.fecha_compra,
                float(item.valor_original),
            )
            if found_flujo is not None:
                fid = int(found_flujo.id)  # type: ignore[arg-type]
                plan_ref.flujo_id = fid
                used_flujo_ids.add(fid)
            else:
                if default_compra_cat is None:
                    default_compra_cat = _get_or_create_categoria(
                        db, usuario_id, "Compras", "Egreso"
                    )
                new_flujo = Flujo(
                    usuario_id=usuario_id,
                    fecha=item.fecha_compra,
                    hora=current_local_time(user_tz),
                    descripcion=item.descripcion.strip(),
                    categoria_id=int(default_compra_cat.id),  # type: ignore[arg-type]
                    cuenta_id=cid,
                    tipo_movimiento=TipoMovimientoEnum("Egreso"),
                    tipo_egreso="Variable",
                    estado="Confirmado",
                    monto=valor_dec,
                )
                db.add(new_flujo)
                db.flush()
                nfid = int(new_flujo.id)  # type: ignore[arg-type]
                plan_ref.flujo_id = nfid
                egreso_flujos.append(new_flujo)
                used_flujo_ids.add(nfid)
                flujos_creados += 1

    if data.reconciliar_saldos and (len(data.movimientos) > 0 or pago_total_f <= 0.009):
        for sp in existing_plans:
            sp_id = int(sp.id)  # type: ignore[arg-type]
            if (
                bool(sp.activo)
                and sp.fecha_compra <= data.periodo_fin  # type: ignore[operator]
                and sp_id not in matched_ids
            ):
                sp.saldo_pendiente = Decimal("0")
                sp.cuota_actual = sp.num_cuotas
                sp.activo = False
                planes_cerrados += 1

    db.commit()
    db.refresh(corte)
    return {
        "corte_id": int(corte.id),  # type: ignore[arg-type]
        "planes_creados": planes_creados,
        "planes_actualizados": planes_actualizados,
        "planes_cerrados": planes_cerrados,
        "flujos_creados": flujos_creados,
        "config_actualizada": config_actualizada,
    }


def build_tarjeta_resumen(
    db: Session,
    usuario_id: str,
    cuenta: Cuenta,
    saldos_map: dict[int, float] | None = None,
    today: date | None = None,
) -> dict:
    cid = int(cuenta.id)  # type: ignore[arg-type]
    if saldos_map is None:
        saldos_map = calcular_saldos_por_cuenta(db, usuario_id)
    if today is None:
        today = today_local(get_user_timezone(db, usuario_id))

    planes = (
        db.query(TarjetaPlanCuotas)
        .filter(
            TarjetaPlanCuotas.usuario_id == usuario_id,
            TarjetaPlanCuotas.cuenta_id == cid,
        )
        .all()
    )
    cortes = (
        db.query(TarjetaCorte)
        .filter(TarjetaCorte.usuario_id == usuario_id, TarjetaCorte.cuenta_id == cid)
        .all()
    )
    cortes_by_fin = {c.periodo_fin: c for c in cortes}

    activos = [p for p in planes if p.activo and float(p.saldo_pendiente) > 0.009]
    deuda_planes = round(sum(float(p.saldo_pendiente) for p in activos), 2)
    saldo_contable = float(saldos_map.get(cid, 0.0))
    deuda_contable = round(abs(saldo_contable), 2) if saldo_contable < 0 else 0.0
    cupo = float(cuenta.cupo_credito or 0)
    deuda_ref = max(deuda_contable, deuda_planes)
    disponible = round(max(0.0, cupo - deuda_ref), 2) if cupo > 0 else 0.0
    utilizacion = round((deuda_ref / cupo) * 100.0, 1) if cupo > 0 else None

    ciclos, _, _ = _simulate_cycles(cuenta, planes, cortes_by_fin, today, meses=1)  # type: ignore[arg-type]
    next_cycle = ciclos[0] if ciclos else None

    return {
        "cuenta_id": cid,
        "nombre": str(cuenta.nombre),
        "institucion": cuenta.institucion,
        "ultimos_digitos": cuenta.ultimos_digitos,
        "color": str(cuenta.color or "#10B981"),
        "icono": str(cuenta.icono or "credit-card"),
        "cupo_credito": round(cupo, 2),
        "deuda_contable": deuda_contable,
        "deuda_planes": deuda_planes,
        "disponible": disponible,
        "utilizacion_pct": utilizacion,
        "dia_corte": int(cuenta.dia_corte) if cuenta.dia_corte is not None else None,  # type: ignore[arg-type]
        "dia_pago": int(cuenta.dia_pago) if cuenta.dia_pago is not None else None,  # type: ignore[arg-type]
        "tasa_mensual_default": round(float(cuenta.tasa_mensual_default or 0), 4),
        "tasa_ea_default": round(float(cuenta.tasa_ea_default or 0), 4),
        "cuota_manejo_mensual": round(float(cuenta.cuota_manejo_mensual or 0), 2),
        "comision_avance_default": round(float(cuenta.comision_avance_default or 0), 2),
        "planes_activos": len(activos),
        "proximo_periodo_fin": next_cycle["periodo_fin"] if next_cycle else None,
        "proxima_fecha_pago": next_cycle["fecha_limite_pago"] if next_cycle else None,
        "pago_minimo_estimado": next_cycle["pago_minimo_efectivo"] if next_cycle else 0.0,
        "pago_total_estimado": next_cycle["pago_total_efectivo"] if next_cycle else 0.0,
        "tiene_ajuste_manual": next_cycle["tiene_ajuste_manual"] if next_cycle else False,
        "tasas_interes": normalize_tasas_interes(cuenta.tasas_interes_detalle),
    }


def obtener_detalle_tarjeta(
    db: Session, usuario_id: str, cuenta: Cuenta, meses: int = 12
) -> dict:
    cid = int(cuenta.id)  # type: ignore[arg-type]
    today = today_local(get_user_timezone(db, usuario_id))
    planes = (
        db.query(TarjetaPlanCuotas)
        .filter(
            TarjetaPlanCuotas.usuario_id == usuario_id,
            TarjetaPlanCuotas.cuenta_id == cid,
        )
        .order_by(TarjetaPlanCuotas.activo.desc(), TarjetaPlanCuotas.fecha_compra.desc(), TarjetaPlanCuotas.id.desc())
        .all()
    )
    cortes = (
        db.query(TarjetaCorte)
        .filter(TarjetaCorte.usuario_id == usuario_id, TarjetaCorte.cuenta_id == cid)
        .order_by(TarjetaCorte.periodo_fin.desc())
        .all()
    )
    cortes_by_fin = {c.periodo_fin: c for c in cortes}
    resumen = build_tarjeta_resumen(db, usuario_id, cuenta, today=today)
    proyeccion, fecha_libre, intereses_totales = _simulate_cycles(
        cuenta, planes, cortes_by_fin, today, meses=max(1, min(meses, 60))
    )
    return {
        "tarjeta": resumen,
        "planes": [serialize_plan(p) for p in planes],
        "cortes": [serialize_corte(c) for c in cortes],
        "proyeccion": proyeccion,
        "fecha_libre_deuda": fecha_libre,
        "intereses_totales_proyectados": intereses_totales,
        "pagos_vinculados": _listar_pagos_vinculados(db, usuario_id, cid),
    }


def _listar_pagos_vinculados(db: Session, usuario_id: str, cuenta_id: int) -> list[dict]:
    rows = (
        db.query(TarjetaPagoVinculado)
        .filter(
            TarjetaPagoVinculado.usuario_id == usuario_id,
            TarjetaPagoVinculado.cuenta_id == cuenta_id,
        )
        .order_by(TarjetaPagoVinculado.fecha.desc(), TarjetaPagoVinculado.id.desc())
        .all()
    )
    if not rows:
        return []
    flujo_ids = [int(r.flujo_origen_id) for r in rows]  # type: ignore[arg-type]
    flujos = (
        db.query(Flujo)
        .filter(Flujo.usuario_id == usuario_id, Flujo.id.in_(flujo_ids))
        .all()
    )
    flujos_map = {int(f.id): f for f in flujos}  # type: ignore[arg-type]
    cuentas = {
        int(c.id): str(c.nombre)  # type: ignore[arg-type]
        for c in db.query(Cuenta).filter(Cuenta.usuario_id == usuario_id).all()
    }
    out: list[dict] = []
    for r in rows:
        fo = flujos_map.get(int(r.flujo_origen_id))  # type: ignore[arg-type]
        out.append(
            {
                "id": int(r.id),  # type: ignore[arg-type]
                "cuenta_id": int(r.cuenta_id),  # type: ignore[arg-type]
                "corte_id": int(r.corte_id) if r.corte_id is not None else None,  # type: ignore[arg-type]
                "flujo_origen_id": int(r.flujo_origen_id),  # type: ignore[arg-type]
                "flujo_abono_id": int(r.flujo_abono_id) if r.flujo_abono_id is not None else None,  # type: ignore[arg-type]
                "plan_destino_id": int(r.plan_destino_id) if r.plan_destino_id is not None else None,  # type: ignore[arg-type]
                "fecha": r.fecha,
                "monto": round(float(r.monto), 2),
                "monto_a_minimo": round(float(r.monto_a_minimo or 0), 2),
                "monto_a_capital": round(float(r.monto_a_capital or 0), 2),
                "descripcion_origen": str(fo.descripcion or "") if fo is not None else "",
                "cuenta_origen_nombre": cuentas.get(int(fo.cuenta_id), "") if fo is not None else "",  # type: ignore[arg-type]
                "notas": r.notas,
            }
        )
    return out


def simular_pagos_tarjeta(
    db: Session,
    usuario_id: str,
    cuenta: Cuenta,
    abono_extra_mensual: float = 0.0,
    pago_fijo_mensual: float | None = None,
    max_meses: int = 60,
) -> dict:
    cid = int(cuenta.id)  # type: ignore[arg-type]
    today = today_local(get_user_timezone(db, usuario_id))
    planes = (
        db.query(TarjetaPlanCuotas)
        .filter(
            TarjetaPlanCuotas.usuario_id == usuario_id,
            TarjetaPlanCuotas.cuenta_id == cid,
        )
        .all()
    )
    cortes = (
        db.query(TarjetaCorte)
        .filter(TarjetaCorte.usuario_id == usuario_id, TarjetaCorte.cuenta_id == cid)
        .all()
    )
    cortes_by_fin = {c.periodo_fin: c for c in cortes}

    base_ciclos, fecha_base, int_base = _simulate_cycles(
        cuenta, planes, cortes_by_fin, today, meses=max_meses, abono_extra_mensual=0.0
    )
    sim_ciclos, fecha_sim, int_sim = _simulate_cycles(
        cuenta,
        planes,
        cortes_by_fin,
        today,
        meses=max_meses,
        abono_extra_mensual=abono_extra_mensual,
        pago_fijo_mensual=pago_fijo_mensual,
    )

    meses_base = next(
        (c["indice"] for c in base_ciclos if c["saldo_final"] <= 0.009), max_meses
    )
    meses_sim = next(
        (c["indice"] for c in sim_ciclos if c["saldo_final"] <= 0.009), max_meses
    )

    limit = max(meses_base, meses_sim)
    limit = min(max(limit, 1), min(max_meses, 24))
    ciclos_out = []
    for i in range(min(limit, len(base_ciclos), len(sim_ciclos))):
        bc = base_ciclos[i]
        sc = sim_ciclos[i]
        pay_sim = (
            max(sc["pago_minimo_efectivo"], pago_fijo_mensual)
            if pago_fijo_mensual is not None
            else sc["pago_minimo_efectivo"] + abono_extra_mensual
        )
        if sc["saldo_inicial"] <= 0.009:
            pay_sim = sc["pago_minimo_efectivo"]
        ciclos_out.append(
            {
                "indice": bc["indice"],
                "periodo_fin": bc["periodo_fin"],
                "fecha_limite_pago": bc["fecha_limite_pago"],
                "pago_base": bc["pago_minimo_efectivo"],
                "saldo_base": bc["saldo_final"],
                "pago_simulado": round(min(pay_sim, sc["pago_total_efectivo"]), 2)
                if sc["saldo_inicial"] > 0.009
                else 0.0,
                "saldo_simulado": sc["saldo_final"],
                "intereses_base": bc["intereses_corrientes"],
                "intereses_simulado": sc["intereses_corrientes"],
            }
        )

    return {
        "meses_base": meses_base,
        "meses_simulado": meses_sim,
        "meses_ahorrados": max(0, meses_base - meses_sim),
        "intereses_base": int_base,
        "intereses_simulado": int_sim,
        "ahorro_intereses": round(max(0.0, int_base - int_sim), 2),
        "fecha_libre_base": fecha_base,
        "fecha_libre_simulada": fecha_sim,
        "ciclos": ciclos_out,
    }


def _get_or_create_category(
    db: Session, usuario_id: str, nombre: str, tipo: str
) -> Categoria:
    cat = (
        db.query(Categoria)
        .filter(
            Categoria.usuario_id == usuario_id,
            Categoria.nombre == nombre,
            Categoria.tipo_movimiento == tipo,
        )
        .first()
    )
    if cat is None:
        cat = Categoria(
            usuario_id=usuario_id,
            nombre=nombre,
            tipo_movimiento=TipoMovimientoEnum(tipo),
        )
        db.add(cat)
        db.flush()
    return cat


def _aplicar_pago_a_corte_y_planes(
    db: Session,
    usuario_id: str,
    cuenta: Cuenta,
    *,
    monto_float: float,
    fecha: date,
    modo: str,
    periodo_fin: date | None,
    plan_destino_id: int | None = None,
) -> tuple[TarjetaCorte, float, float, int]:
    """Applies a payment to the statement & installment plans.

    Important Bancolombia rule:
    For an already-billed ('facturado'/'parcial'/'pagado') statement imported from PDF,
    each plan's `saldo_pendiente` already excludes the installment included in the billed
    minimum payment (`Pago Total = Pago Mínimo + Σ Saldos Pendientes`). Therefore only the
    excess over the unpaid portion of the minimum payment reduces `saldo_pendiente`.
    """
    cid = int(cuenta.id)  # type: ignore[arg-type]
    today = today_local(get_user_timezone(db, usuario_id))
    planes_activos = (
        db.query(TarjetaPlanCuotas)
        .filter(
            TarjetaPlanCuotas.usuario_id == usuario_id,
            TarjetaPlanCuotas.cuenta_id == cid,
            TarjetaPlanCuotas.activo.is_(True),
        )
        .all()
    )

    corte: TarjetaCorte | None = None
    if periodo_fin is not None:
        corte = (
            db.query(TarjetaCorte)
            .filter(
                TarjetaCorte.usuario_id == usuario_id,
                TarjetaCorte.cuenta_id == cid,
                TarjetaCorte.periodo_fin == periodo_fin,
            )
            .first()
        )
    if corte is None:
        all_cortes = (
            db.query(TarjetaCorte)
            .filter(TarjetaCorte.usuario_id == usuario_id, TarjetaCorte.cuenta_id == cid)
            .order_by(TarjetaCorte.periodo_fin.desc())
            .all()
        )
        open_c = [
            c for c in all_cortes if str(c.estado) in ("facturado", "parcial") and c.fecha_limite_pago >= today
        ]
        if open_c and periodo_fin is None:
            corte = open_c[0]

    dia_corte = int(cuenta.dia_corte) if cuenta.dia_corte is not None else 15  # type: ignore[arg-type]
    dia_pago = int(cuenta.dia_pago) if cuenta.dia_pago is not None else 4  # type: ignore[arg-type]

    if corte is None:
        cortes_all = (
            db.query(TarjetaCorte)
            .filter(TarjetaCorte.usuario_id == usuario_id, TarjetaCorte.cuenta_id == cid)
            .all()
        )
        ciclos, _, _ = _simulate_cycles(
            cuenta, planes_activos, {c.periodo_fin: c for c in cortes_all}, today, meses=1
        )
        proy = ciclos[0] if ciclos else None
        target_fin = periodo_fin or (proy["periodo_fin"] if proy else fecha)
        target_inicio = proy["periodo_inicio"] if proy else fecha - timedelta(days=30)
        target_pago = proy["fecha_limite_pago"] if proy else fecha
        min_eff = proy["pago_minimo_efectivo"] if proy else 0.0
        tot_eff = proy["pago_total_efectivo"] if proy else 0.0
        corte = TarjetaCorte(
            usuario_id=usuario_id,
            cuenta_id=cid,
            periodo_inicio=target_inicio,
            periodo_fin=target_fin,
            fecha_limite_pago=target_pago,
            pago_minimo_calculado=Decimal(str(min_eff)),
            pago_total_calculado=Decimal(str(tot_eff)),
            estado="proyectado",
            monto_pagado=Decimal("0"),
            origen="calculado",
        )
        db.add(corte)
        db.flush()
    else:
        min_eff = float(
            corte.pago_minimo_manual
            if corte.pago_minimo_manual is not None
            else (corte.pago_minimo_calculado or 0)
        )
        tot_eff = float(
            corte.pago_total_manual
            if corte.pago_total_manual is not None
            else (corte.pago_total_calculado or 0)
        )

    is_billed_statement = str(corte.estado) in ("facturado", "parcial", "pagado") or str(corte.origen) == "extracto_pdf"
    already_paid = float(corte.monto_pagado or 0)
    pendiente_minimo = max(0.0, round(min_eff - already_paid, 2))
    planes_cerrados = 0

    if modo == "total":
        monto_a_minimo = round(min(monto_float, pendiente_minimo), 2)
        monto_a_capital = round(max(0.0, monto_float - monto_a_minimo), 2)
        for p in planes_activos:
            p.saldo_pendiente = Decimal("0")
            p.cuota_actual = p.num_cuotas
            p.activo = False
            planes_cerrados += 1
    elif is_billed_statement:
        monto_a_minimo = round(min(monto_float, pendiente_minimo), 2)
        monto_a_capital = round(max(0.0, monto_float - monto_a_minimo), 2)
        rem = monto_a_capital

        if plan_destino_id is not None and rem > 0.01:
            target_plan = next(
                (p for p in planes_activos if int(p.id) == plan_destino_id and float(p.saldo_pendiente) > 0.01),  # type: ignore[arg-type]
                None,
            )
            if target_plan is not None:
                saldo = float(target_plan.saldo_pendiente)
                applied = min(rem, saldo)
                new_saldo = max(0.0, round(saldo - applied, 2))
                target_plan.saldo_pendiente = Decimal(str(new_saldo))
                rem = round(rem - applied, 2)
                if new_saldo <= 0.01:
                    target_plan.saldo_pendiente = Decimal("0")
                    target_plan.cuota_actual = target_plan.num_cuotas
                    target_plan.activo = False
                    planes_cerrados += 1

        if rem > 0.01:
            ordered = sorted(
                [p for p in planes_activos if p.activo and float(p.saldo_pendiente) > 0.01],
                key=lambda x: (-float(x.tasa_mensual or 0), float(x.saldo_pendiente)),
            )
            for p in ordered:
                if rem <= 0.01:
                    break
                saldo = float(p.saldo_pendiente)
                applied = min(rem, saldo)
                new_saldo = max(0.0, round(saldo - applied, 2))
                p.saldo_pendiente = Decimal(str(new_saldo))
                rem = round(rem - applied, 2)
                if new_saldo <= 0.01:
                    p.saldo_pendiente = Decimal("0")
                    p.cuota_actual = p.num_cuotas
                    p.activo = False
                    planes_cerrados += 1
    else:
        non_principal = float(corte.intereses_corrientes or 0) + float(corte.intereses_mora or 0) + float(corte.otros_cargos or 0)
        principal_available = max(0.0, monto_float - non_principal)
        monto_a_minimo = round(min(monto_float, pendiente_minimo), 2)
        for p in planes_activos:
            saldo = float(p.saldo_pendiente)
            if saldo <= 0:
                p.activo = False
                continue
            cap = min(float(p.cuota_capital), saldo) if float(p.cuota_capital) > 0 else saldo
            if principal_available <= 0:
                break
            applied = min(cap, principal_available)
            new_saldo = max(0.0, round(saldo - applied, 2))
            p.saldo_pendiente = Decimal(str(new_saldo))
            if applied >= cap - 0.01:
                p.cuota_actual = min(int(p.num_cuotas), int(p.cuota_actual) + 1)  # type: ignore[arg-type]
            principal_available = round(principal_available - applied, 2)
            if new_saldo <= 0.01:
                p.saldo_pendiente = Decimal("0")
                p.activo = False
                planes_cerrados += 1

        monto_a_capital = round(max(0.0, monto_float - monto_a_minimo), 2)
        if principal_available > 0.01:
            if plan_destino_id is not None:
                target_plan = next(
                    (p for p in planes_activos if int(p.id) == plan_destino_id and p.activo and float(p.saldo_pendiente) > 0.01),  # type: ignore[arg-type]
                    None,
                )
                if target_plan is not None:
                    saldo = float(target_plan.saldo_pendiente)
                    applied = min(principal_available, saldo)
                    new_saldo = max(0.0, round(saldo - applied, 2))
                    target_plan.saldo_pendiente = Decimal(str(new_saldo))
                    principal_available = round(principal_available - applied, 2)
                    if new_saldo <= 0.01:
                        target_plan.saldo_pendiente = Decimal("0")
                        target_plan.activo = False
                        planes_cerrados += 1

            ordered = sorted(
                [p for p in planes_activos if p.activo and float(p.saldo_pendiente) > 0.01],
                key=lambda x: (-float(x.tasa_mensual or 0), float(x.saldo_pendiente)),
            )
            for p in ordered:
                if principal_available <= 0.01:
                    break
                saldo = float(p.saldo_pendiente)
                applied = min(principal_available, saldo)
                new_saldo = max(0.0, round(saldo - applied, 2))
                p.saldo_pendiente = Decimal(str(new_saldo))
                principal_available = round(principal_available - applied, 2)
                if new_saldo <= 0.01:
                    p.saldo_pendiente = Decimal("0")
                    p.activo = False
                    planes_cerrados += 1

    total_pagado_corte = round(already_paid + monto_float, 2)
    corte.monto_pagado = Decimal(str(total_pagado_corte))
    corte.fecha_pago_real = fecha
    if modo == "total" or (min_eff > 0 and total_pagado_corte >= min_eff - 1):
        corte.estado = "pagado"
    else:
        corte.estado = "parcial"

    # Keep corte_fin aligned if needed
    _ = (dia_corte, dia_pago, tot_eff)
    return corte, monto_a_minimo, monto_a_capital, planes_cerrados


def registrar_pago_tarjeta(
    db: Session,
    usuario_id: str,
    cuenta: Cuenta,
    *,
    modo: str,
    monto: Decimal | None,
    fecha: date,
    periodo_fin: date | None,
    cuenta_origen_id: int | None,
    descripcion: str | None,
    plan_destino_id: int | None = None,
) -> dict:
    user_tz = get_user_timezone(db, usuario_id)
    if fecha > today_local(user_tz):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se pueden aprobar movimientos con fecha futura",
        )

    cid = int(cuenta.id)  # type: ignore[arg-type]
    detalle = obtener_detalle_tarjeta(db, usuario_id, cuenta, meses=1)
    proy = detalle["proyeccion"][0] if detalle["proyeccion"] else None

    min_eff = proy["pago_minimo_efectivo"] if proy else 0.0
    tot_eff = proy["pago_total_efectivo"] if proy else 0.0

    if modo == "minimo":
        monto_pagar = Decimal(str(monto if monto is not None else min_eff))
    elif modo == "total":
        monto_pagar = Decimal(str(monto if monto is not None else tot_eff))
    else:
        if monto is None or monto <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Debe especificar un monto válido para el pago personalizado",
            )
        monto_pagar = monto

    if monto_pagar <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El monto del pago debe ser mayor a cero",
        )

    transferencia_id: int | None = None
    if cuenta_origen_id is not None:
        if cuenta_origen_id == cid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="La cuenta origen y destino no pueden ser la misma",
            )
        origen = (
            db.query(Cuenta)
            .filter(Cuenta.id == cuenta_origen_id, Cuenta.usuario_id == usuario_id)
            .first()
        )
        if not origen:
            raise HTTPException(status_code=404, detail="Cuenta origen no encontrada")
        desc = descripcion or f"Pago tarjeta {cuenta.nombre}"
        now_utc = datetime.now(timezone.utc)
        hora_mov = to_local_time(now_utc, user_tz)
        transferencia = Transferencia(
            usuario_id=usuario_id,
            cuenta_origen_id=cuenta_origen_id,
            cuenta_destino_id=cid,
            monto=monto_pagar,
            comision=Decimal("0"),
            descripcion=desc,
            estado="Confirmado",
            created_at=now_utc,
        )
        db.add(transferencia)
        db.flush()
        cat_eg = _get_or_create_category(db, usuario_id, "Transferencias entre cuentas", "Egreso")
        cat_in = _get_or_create_category(db, usuario_id, "Transferencias entre cuentas", "Ingreso")
        db.add_all(
            [
                Flujo(
                    usuario_id=usuario_id,
                    fecha=fecha,
                    hora=hora_mov,
                    descripcion=desc,
                    categoria_id=cat_eg.id,
                    cuenta_id=cuenta_origen_id,
                    tipo_movimiento="Egreso",
                    tipo_egreso="Variable",
                    estado="Confirmado",
                    monto=monto_pagar,
                    transferencia_id=transferencia.id,
                ),
                Flujo(
                    usuario_id=usuario_id,
                    fecha=fecha,
                    hora=hora_mov,
                    descripcion=desc,
                    categoria_id=cat_in.id,
                    cuenta_id=cid,
                    tipo_movimiento="Ingreso",
                    estado="Confirmado",
                    monto=monto_pagar,
                    transferencia_id=transferencia.id,
                ),
            ]
        )
        transferencia_id = int(transferencia.id)  # type: ignore[arg-type]

    corte, _, _, planes_cerrados = _aplicar_pago_a_corte_y_planes(
        db,
        usuario_id,
        cuenta,
        monto_float=float(monto_pagar),
        fecha=fecha,
        modo=modo,
        periodo_fin=periodo_fin,
        plan_destino_id=plan_destino_id,
    )

    db.commit()

    deuda_restante = round(
        sum(
            float(p.saldo_pendiente)
            for p in db.query(TarjetaPlanCuotas)
            .filter(
                TarjetaPlanCuotas.usuario_id == usuario_id,
                TarjetaPlanCuotas.cuenta_id == cid,
                TarjetaPlanCuotas.activo.is_(True),
            )
            .all()
        ),
        2,
    )
    return {
        "monto_pagado": round(float(monto_pagar), 2),
        "fecha": fecha,
        "modo": modo,
        "transferencia_id": transferencia_id,
        "deuda_planes_restante": deuda_restante,
        "corte_estado": str(corte.estado),
        "planes_cerrados": planes_cerrados,
    }


def listar_flujos_candidatos(db: Session, usuario_id: str, cuenta: Cuenta) -> list[dict]:
    cid = int(cuenta.id)  # type: ignore[arg-type]
    linked_ids = {
        int(r.flujo_origen_id)  # type: ignore[arg-type]
        for r in db.query(TarjetaPagoVinculado.flujo_origen_id)
        .filter(TarjetaPagoVinculado.usuario_id == usuario_id)
        .all()
    }
    cuentas = {
        int(c.id): c  # type: ignore[arg-type]
        for c in db.query(Cuenta).filter(Cuenta.usuario_id == usuario_id).all()
    }
    categorias = {
        int(cat.id): str(cat.nombre)  # type: ignore[arg-type]
        for cat in db.query(Categoria).filter(Categoria.usuario_id == usuario_id).all()
    }
    non_card_ids = [
        int(c.id) for c in cuentas.values() if int(c.id) != cid and str(c.tipo) != "tarjeta_credito"  # type: ignore[arg-type]
    ]
    if not non_card_ids:
        return []

    flujos = (
        db.query(Flujo)
        .filter(
            Flujo.usuario_id == usuario_id,
            Flujo.tipo_movimiento == "Egreso",
            Flujo.transferencia_id.is_(None),
            Flujo.cuenta_id.in_(non_card_ids),
        )
        .order_by(Flujo.fecha.desc(), Flujo.id.desc())
        .limit(120)
        .all()
    )

    tokens = {
        tok
        for tok in (
            str(cuenta.nombre).lower().replace("*", " ").split()
            + ([str(cuenta.ultimos_digitos)] if cuenta.ultimos_digitos else [])
        )
        if len(tok) >= 3 and tok not in ("bancolombia", "banco", "tarjeta", "credito", "crédito")
    }
    if "american" in str(cuenta.nombre).lower() or "express" in str(cuenta.nombre).lower():
        tokens.add("amex")

    items: list[dict] = []
    for f in flujos:
        fid = int(f.id)  # type: ignore[arg-type]
        if fid in linked_ids:
            continue
        desc = str(f.descripcion or "")
        cat_name = categorias.get(int(f.categoria_id), "")  # type: ignore[arg-type]
        hay = f"{desc} {cat_name}".lower()
        suggested = any(tok in hay for tok in tokens) or (
            "obligaciones financieras" in cat_name.lower()
        )
        items.append(
            {
                "id": fid,
                "fecha": f.fecha,
                "descripcion": desc or cat_name or "—",
                "monto": round(float(f.monto), 2),
                "cuenta_id": int(f.cuenta_id),  # type: ignore[arg-type]
                "cuenta_nombre": str(cuentas[int(f.cuenta_id)].nombre),  # type: ignore[arg-type]
                "categoria_nombre": cat_name,
                "coincidencia_sugerida": suggested,
            }
        )

    items.sort(key=lambda x: (not x["coincidencia_sugerida"], -x["fecha"].toordinal(), -x["id"]))
    return items


def vincular_flujo_a_tarjeta(
    db: Session,
    usuario_id: str,
    cuenta: Cuenta,
    *,
    flujo_id: int,
    periodo_fin: date | None = None,
    plan_destino_id: int | None = None,
    convertir_a_transferencia: bool = False,
    notas: str | None = None,
) -> dict:
    cid = int(cuenta.id)  # type: ignore[arg-type]
    flujo = (
        db.query(Flujo)
        .filter(Flujo.id == flujo_id, Flujo.usuario_id == usuario_id)
        .first()
    )
    if not flujo:
        raise HTTPException(status_code=404, detail="Movimiento no encontrado")
    if str(flujo.tipo_movimiento) != "Egreso":
        raise HTTPException(status_code=400, detail="Solo se pueden vincular movimientos de egreso")
    if int(flujo.cuenta_id) == cid:  # type: ignore[arg-type]
        raise HTTPException(status_code=400, detail="El movimiento ya pertenece a esta tarjeta")

    existing = (
        db.query(TarjetaPagoVinculado)
        .filter(TarjetaPagoVinculado.flujo_origen_id == flujo_id)
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Este movimiento ya está vinculado a una tarjeta",
        )

    cat_in = _get_or_create_category(db, usuario_id, "Transferencias entre cuentas", "Ingreso")
    desc = str(flujo.descripcion or f"Pago tarjeta {cuenta.nombre}")
    transferencia_id: int | None = None

    if convertir_a_transferencia and flujo.transferencia_id is None:
        cat_eg = _get_or_create_category(db, usuario_id, "Transferencias entre cuentas", "Egreso")
        created_dt = datetime.combine(flujo.fecha, flujo.hora or datetime.min.time(), tzinfo=timezone.utc)  # type: ignore[arg-type]
        tr = Transferencia(
            usuario_id=usuario_id,
            cuenta_origen_id=int(flujo.cuenta_id),  # type: ignore[arg-type]
            cuenta_destino_id=cid,
            monto=flujo.monto,
            comision=Decimal("0"),
            descripcion=desc,
            estado="Confirmado",
            created_at=created_dt,
        )
        db.add(tr)
        db.flush()
        transferencia_id = int(tr.id)  # type: ignore[arg-type]
        flujo.transferencia_id = transferencia_id
        flujo.categoria_id = cat_eg.id

    flujo_abono = Flujo(
        usuario_id=usuario_id,
        fecha=flujo.fecha,
        hora=flujo.hora,
        descripcion=f"Abono: {desc}",
        categoria_id=cat_in.id,
        cuenta_id=cid,
        tipo_movimiento="Ingreso",
        estado="Confirmado",
        monto=flujo.monto,
        transferencia_id=transferencia_id,
    )
    db.add(flujo_abono)
    db.flush()

    corte, a_minimo, a_capital, _ = _aplicar_pago_a_corte_y_planes(
        db,
        usuario_id,
        cuenta,
        monto_float=float(flujo.monto),
        fecha=flujo.fecha,  # type: ignore[arg-type]
        modo="personalizado",
        periodo_fin=periodo_fin,
        plan_destino_id=plan_destino_id,
    )

    vinculo = TarjetaPagoVinculado(
        usuario_id=usuario_id,
        cuenta_id=cid,
        corte_id=int(corte.id),  # type: ignore[arg-type]
        flujo_origen_id=int(flujo.id),  # type: ignore[arg-type]
        flujo_abono_id=int(flujo_abono.id),  # type: ignore[arg-type]
        plan_destino_id=plan_destino_id,
        fecha=flujo.fecha,
        monto=flujo.monto,
        monto_a_minimo=Decimal(str(a_minimo)),
        monto_a_capital=Decimal(str(a_capital)),
        notas=notas,
    )
    db.add(vinculo)
    db.commit()
    db.refresh(vinculo)

    origen_cuenta = db.query(Cuenta).filter(Cuenta.id == flujo.cuenta_id).first()
    return {
        "id": int(vinculo.id),  # type: ignore[arg-type]
        "cuenta_id": cid,
        "corte_id": int(corte.id),  # type: ignore[arg-type]
        "flujo_origen_id": int(flujo.id),  # type: ignore[arg-type]
        "flujo_abono_id": int(flujo_abono.id),  # type: ignore[arg-type]
        "plan_destino_id": plan_destino_id,
        "fecha": vinculo.fecha,
        "monto": round(float(vinculo.monto), 2),
        "monto_a_minimo": round(float(vinculo.monto_a_minimo), 2),
        "monto_a_capital": round(float(vinculo.monto_a_capital), 2),
        "descripcion_origen": str(flujo.descripcion or ""),
        "cuenta_origen_nombre": str(origen_cuenta.nombre) if origen_cuenta else "",
        "notas": vinculo.notas,
    }


def desvincular_pago_tarjeta(
    db: Session, usuario_id: str, cuenta: Cuenta, vinculo_id: int
) -> None:
    cid = int(cuenta.id)  # type: ignore[arg-type]
    vinculo = (
        db.query(TarjetaPagoVinculado)
        .filter(
            TarjetaPagoVinculado.id == vinculo_id,
            TarjetaPagoVinculado.cuenta_id == cid,
            TarjetaPagoVinculado.usuario_id == usuario_id,
        )
        .first()
    )
    if not vinculo:
        raise HTTPException(status_code=404, detail="Pago vinculado no encontrado")

    if vinculo.corte_id is not None:
        corte = db.query(TarjetaCorte).filter(TarjetaCorte.id == vinculo.corte_id).first()
        if corte is not None:
            new_paid = max(0.0, round(float(corte.monto_pagado or 0) - float(vinculo.monto), 2))
            corte.monto_pagado = Decimal(str(new_paid))
            min_eff = float(
                corte.pago_minimo_manual
                if corte.pago_minimo_manual is not None
                else (corte.pago_minimo_calculado or 0)
            )
            if new_paid <= 0.01:
                corte.estado = "facturado" if str(corte.origen) == "extracto_pdf" else "proyectado"
                corte.fecha_pago_real = None
            elif new_paid < min_eff - 1:
                corte.estado = "parcial"

    if vinculo.flujo_abono_id is not None:
        abono = db.query(Flujo).filter(Flujo.id == vinculo.flujo_abono_id).first()
        if abono is not None:
            db.delete(abono)

    db.delete(vinculo)
    db.commit()


def obtener_vencimientos_mes(
    db: Session, usuario_id: str, year: int, month: int
) -> list[dict]:
    tarjetas = (
        db.query(Cuenta)
        .filter(
            Cuenta.usuario_id == usuario_id,
            Cuenta.tipo == "tarjeta_credito",
            Cuenta.activa.is_(True),
        )
        .order_by(Cuenta.nombre.asc())
        .all()
    )
    today = today_local(get_user_timezone(db, usuario_id))
    vencimientos: list[dict] = []

    for cuenta in tarjetas:
        cid = int(cuenta.id)  # type: ignore[arg-type]
        planes = (
            db.query(TarjetaPlanCuotas)
            .filter(
                TarjetaPlanCuotas.usuario_id == usuario_id,
                TarjetaPlanCuotas.cuenta_id == cid,
            )
            .all()
        )
        cortes = (
            db.query(TarjetaCorte)
            .filter(
                TarjetaCorte.usuario_id == usuario_id,
                TarjetaCorte.cuenta_id == cid,
            )
            .all()
        )
        if not planes and not cortes and float(cuenta.cuota_manejo_mensual or 0) <= 0:
            continue

        cortes_by_fin = {c.periodo_fin: c for c in cortes}
        found_fin: set[date] = set()
        for c_saved in cortes:
            fp_s: date = c_saved.fecha_limite_pago  # type: ignore[assignment]
            if fp_s.year == year and fp_s.month == month:
                min_s = float(
                    c_saved.pago_minimo_manual
                    if c_saved.pago_minimo_manual is not None
                    else (c_saved.pago_minimo_calculado or 0)
                )
                tot_s = float(
                    c_saved.pago_total_manual
                    if c_saved.pago_total_manual is not None
                    else (c_saved.pago_total_calculado or 0)
                )
                if min_s > 0 or tot_s > 0:
                    vencimientos.append(
                        {
                            "cuenta_id": cid,
                            "cuenta_nombre": str(cuenta.nombre),
                            "ultimos_digitos": cuenta.ultimos_digitos,
                            "periodo_fin": c_saved.periodo_fin,
                            "fecha_limite_pago": fp_s,
                            "pago_minimo": round(min_s, 2),
                            "pago_total": round(tot_s, 2),
                            "estado": str(c_saved.estado),
                            "tiene_ajuste_manual": (
                                c_saved.pago_minimo_manual is not None
                                or c_saved.pago_total_manual is not None
                                or str(c_saved.origen) == "manual"
                            ),
                        }
                    )
                    found_fin.add(c_saved.periodo_fin)  # type: ignore[arg-type]

        ciclos, _, _ = _simulate_cycles(cuenta, planes, cortes_by_fin, today, meses=24)
        for c in ciclos:
            fp: date = c["fecha_limite_pago"]
            if fp.year == year and fp.month == month and c["periodo_fin"] not in found_fin:
                if c["pago_minimo_efectivo"] > 0 or c["pago_total_efectivo"] > 0:
                    vencimientos.append(
                        {
                            "cuenta_id": cid,
                            "cuenta_nombre": str(cuenta.nombre),
                            "ultimos_digitos": cuenta.ultimos_digitos,
                            "periodo_fin": c["periodo_fin"],
                            "fecha_limite_pago": fp,
                            "pago_minimo": c["pago_minimo_efectivo"],
                            "pago_total": c["pago_total_efectivo"],
                            "estado": c["estado"],
                            "tiene_ajuste_manual": c["tiene_ajuste_manual"],
                        }
                    )
                break

    vencimientos.sort(key=lambda x: (x["fecha_limite_pago"], x["cuenta_nombre"]))
    return vencimientos
