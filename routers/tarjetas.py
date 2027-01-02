import hashlib
import logging
from datetime import timedelta
from decimal import Decimal

import anyio
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Security, UploadFile, status
from sqlalchemy.orm import Session

from core.cache import cache_delete_pattern, cache_get, cache_set
from core.settings import settings
from dependencies import CurrentUser, get_current_user, get_db
from models.cuenta import Cuenta
from models.tarjeta import TarjetaCorte, TarjetaPlanCuotas
from schemas.tarjeta import (
    CorteTarjetaOut,
    CorteTarjetaUpsert,
    ExtractoConfirmIn,
    ExtractoConfirmOut,
    ExtractoPreviewOut,
    FlujoCandidatoTarjetaOut,
    PagoVinculadoOut,
    PlanCuotasCreate,
    PlanCuotasOut,
    PlanCuotasUpdate,
    RegistrarCompraTarjetaIn,
    RegistrarCompraTarjetaOut,
    RegistrarPagoTarjetaIn,
    RegistrarPagoTarjetaOut,
    SimulacionIn,
    SimulacionOut,
    SugerirInteresIn,
    SugerirInteresOut,
    TarjetaConfigUpdate,
    TarjetaDetalleOut,
    TarjetaResumenOut,
    VincularFlujoTarjetaIn,
)
from services.bancolombia_pdf_parser import parse_bancolombia_pdf_bytes
from services.cuentas_service import calcular_saldos_por_cuenta
from services.gemini_statement_parser import (
    StatementPasswordError,
    decrypt_pdf_if_needed,
    detect_statement_mime_type,
    parse_statement_with_bridge,
    parse_statement_with_gemini,
)
from services.tarjetas_ai_service import sugerir_interes_compra
from services.tarjetas_service import (
    build_tarjeta_resumen,
    calcular_fechas_ciclo,
    confirmar_extracto_tarjeta,
    desvincular_pago_tarjeta,
    ea_to_tmv,
    get_credit_card_or_404,
    listar_flujos_candidatos,
    obtener_detalle_tarjeta,
    registrar_compra_tarjeta,
    registrar_pago_tarjeta,
    serialize_corte,
    serialize_plan,
    simular_pagos_tarjeta,
    tmv_to_ea,
    vincular_flujo_a_tarjeta,
)

MAX_PDF_BYTES = 10 * 1024 * 1024

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/tarjetas", tags=["Tarjetas"])


@router.get("/", response_model=list[TarjetaResumenOut])
def listar_tarjetas(
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    tarjetas = (
        db.query(Cuenta)
        .filter(
            Cuenta.usuario_id == user.id,
            Cuenta.tipo == "tarjeta_credito",
        )
        .order_by(Cuenta.nombre.asc())
        .all()
    )
    saldos_map = calcular_saldos_por_cuenta(db, user.id)
    return [build_tarjeta_resumen(db, user.id, c, saldos_map=saldos_map) for c in tarjetas]


@router.get("/{cuenta_id}", response_model=TarjetaDetalleOut)
def detalle_tarjeta(
    cuenta_id: int,
    meses: int = Query(default=12, ge=1, le=36),
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = get_credit_card_or_404(db, user.id, cuenta_id)
    return obtener_detalle_tarjeta(db, user.id, cuenta, meses=meses)


@router.put("/{cuenta_id}/config", response_model=TarjetaResumenOut)
async def actualizar_config_tarjeta(
    cuenta_id: int,
    data: TarjetaConfigUpdate,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = get_credit_card_or_404(db, user.id, cuenta_id)
    updates = data.model_dump(exclude_unset=True)
    if (
        "tasa_mensual_default" in updates
        and "tasa_ea_default" not in updates
        and updates["tasa_mensual_default"] is not None
    ):
        updates["tasa_ea_default"] = Decimal(
            str(tmv_to_ea(float(updates["tasa_mensual_default"])))
        )
    elif (
        "tasa_ea_default" in updates
        and "tasa_mensual_default" not in updates
        and updates["tasa_ea_default"] is not None
    ):
        updates["tasa_mensual_default"] = Decimal(
            str(ea_to_tmv(float(updates["tasa_ea_default"])))
        )

    if "tasas_interes" in updates:
        tasas_val = updates.pop("tasas_interes")
        if tasas_val is not None:
            cuenta.tasas_interes_detalle = [
                item.model_dump() if hasattr(item, "model_dump") else dict(item)
                for item in tasas_val
            ]

    for field, value in updates.items():
        setattr(cuenta, field, value)

    db.commit()
    db.refresh(cuenta)
    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return build_tarjeta_resumen(db, user.id, cuenta)


@router.post("/{cuenta_id}/planes", response_model=PlanCuotasOut)
def crear_plan_cuotas(
    cuenta_id: int,
    data: PlanCuotasCreate,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = get_credit_card_or_404(db, user.id, cuenta_id)
    cid = int(cuenta.id)  # type: ignore[arg-type]

    cuota_capital = (
        data.cuota_capital
        if data.cuota_capital is not None
        else (data.valor_original / Decimal(data.num_cuotas)).quantize(Decimal("0.01"))
    )
    if data.saldo_pendiente is not None:
        saldo_pendiente = data.saldo_pendiente
    else:
        remaining = max(0, data.num_cuotas - data.cuota_actual)
        saldo_pendiente = (
            Decimal("0")
            if remaining == 0
            else min(data.valor_original, cuota_capital * Decimal(remaining)).quantize(
                Decimal("0.01")
            )
        )

    tmv = float(data.tasa_mensual or 0)
    tea = float(data.tasa_ea) if data.tasa_ea is not None else tmv_to_ea(tmv)

    plan = TarjetaPlanCuotas(
        usuario_id=user.id,
        cuenta_id=cid,
        flujo_id=data.flujo_id,
        numero_autorizacion=data.numero_autorizacion,
        descripcion=data.descripcion.strip(),
        tipo_operacion=data.tipo_operacion,
        fecha_compra=data.fecha_compra,
        valor_original=data.valor_original,
        num_cuotas=data.num_cuotas,
        cuota_actual=min(data.cuota_actual, data.num_cuotas),
        cuota_capital=cuota_capital,
        saldo_pendiente=saldo_pendiente,
        tasa_mensual=Decimal(str(round(tmv, 4))),
        tasa_ea=Decimal(str(round(tea, 4))),
        moneda_original=data.moneda_original,
        valor_moneda_original=data.valor_moneda_original,
        activo=saldo_pendiente > Decimal("0.009"),
        notas=data.notas,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return serialize_plan(plan)


@router.put("/{cuenta_id}/planes/{plan_id}", response_model=PlanCuotasOut)
def actualizar_plan_cuotas(
    cuenta_id: int,
    plan_id: int,
    data: PlanCuotasUpdate,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    get_credit_card_or_404(db, user.id, cuenta_id)
    plan = (
        db.query(TarjetaPlanCuotas)
        .filter(
            TarjetaPlanCuotas.id == plan_id,
            TarjetaPlanCuotas.cuenta_id == cuenta_id,
            TarjetaPlanCuotas.usuario_id == user.id,
        )
        .first()
    )
    if not plan:
        raise HTTPException(status_code=404, detail="Plan de cuotas no encontrado")

    updates = data.model_dump(exclude_unset=True)
    if "tasa_mensual" in updates and "tasa_ea" not in updates and updates["tasa_mensual"] is not None:
        updates["tasa_ea"] = Decimal(str(tmv_to_ea(float(updates["tasa_mensual"]))))
    elif "tasa_ea" in updates and "tasa_mensual" not in updates and updates["tasa_ea"] is not None:
        updates["tasa_mensual"] = Decimal(str(ea_to_tmv(float(updates["tasa_ea"]))))

    for field, value in updates.items():
        setattr(plan, field, value)

    if "saldo_pendiente" in updates and "activo" not in updates:
        plan.activo = Decimal(str(plan.saldo_pendiente)) > Decimal("0.009")

    db.commit()
    db.refresh(plan)
    return serialize_plan(plan)


@router.delete("/{cuenta_id}/planes/{plan_id}", status_code=status.HTTP_204_NO_CONTENT)
def eliminar_plan_cuotas(
    cuenta_id: int,
    plan_id: int,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    get_credit_card_or_404(db, user.id, cuenta_id)
    plan = (
        db.query(TarjetaPlanCuotas)
        .filter(
            TarjetaPlanCuotas.id == plan_id,
            TarjetaPlanCuotas.cuenta_id == cuenta_id,
            TarjetaPlanCuotas.usuario_id == user.id,
        )
        .first()
    )
    if not plan:
        raise HTTPException(status_code=404, detail="Plan de cuotas no encontrado")
    db.delete(plan)
    db.commit()


@router.put("/{cuenta_id}/cortes", response_model=CorteTarjetaOut)
def upsert_corte_manual(
    cuenta_id: int,
    data: CorteTarjetaUpsert,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = get_credit_card_or_404(db, user.id, cuenta_id)
    cid = int(cuenta.id)  # type: ignore[arg-type]

    default_inicio, _, default_pago = calcular_fechas_ciclo(
        data.periodo_fin,
        int(cuenta.dia_corte) if cuenta.dia_corte is not None else data.periodo_fin.day,  # type: ignore[arg-type]
        int(cuenta.dia_pago) if cuenta.dia_pago is not None else 4,  # type: ignore[arg-type]
    )

    corte = (
        db.query(TarjetaCorte)
        .filter(
            TarjetaCorte.usuario_id == user.id,
            TarjetaCorte.cuenta_id == cid,
            TarjetaCorte.periodo_fin == data.periodo_fin,
        )
        .first()
    )

    if corte is None:
        corte = TarjetaCorte(
            usuario_id=user.id,
            cuenta_id=cid,
            periodo_inicio=data.periodo_inicio or (data.periodo_fin - timedelta(days=29) if default_inicio >= data.periodo_fin else default_inicio),
            periodo_fin=data.periodo_fin,
            fecha_limite_pago=data.fecha_limite_pago or default_pago,
            pago_minimo_calculado=Decimal("0"),
            pago_total_calculado=Decimal("0"),
            estado=data.estado or "proyectado",
            origen="calculado" if data.limpiar_ajustes_manuales else "manual",
        )
        db.add(corte)
        db.flush()

    if data.limpiar_ajustes_manuales:
        corte.pago_minimo_manual = None
        corte.pago_total_manual = None
        corte.intereses_corrientes = None
        corte.otros_cargos = None
        corte.origen = "calculado"
    else:
        payload = data.model_dump(exclude_unset=True)
        for field in (
            "periodo_inicio",
            "fecha_limite_pago",
            "pago_minimo_manual",
            "pago_total_manual",
            "intereses_corrientes",
            "intereses_mora",
            "otros_cargos",
            "saldo_anterior",
            "pagos_abonos",
            "estado",
            "notas",
        ):
            if field in payload:
                setattr(corte, field, payload[field])
        if (
            data.pago_minimo_manual is not None
            or data.pago_total_manual is not None
            or data.intereses_corrientes is not None
            or data.otros_cargos is not None
        ):
            corte.origen = "manual"

    db.commit()
    db.refresh(corte)
    return serialize_corte(corte)


@router.delete("/{cuenta_id}/cortes/{corte_id}", status_code=status.HTTP_204_NO_CONTENT)
def eliminar_corte(
    cuenta_id: int,
    corte_id: int,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    get_credit_card_or_404(db, user.id, cuenta_id)
    corte = (
        db.query(TarjetaCorte)
        .filter(
            TarjetaCorte.id == corte_id,
            TarjetaCorte.cuenta_id == cuenta_id,
            TarjetaCorte.usuario_id == user.id,
        )
        .first()
    )
    if not corte:
        raise HTTPException(status_code=404, detail="Corte no encontrado")
    db.delete(corte)
    db.commit()


@router.post("/{cuenta_id}/simular", response_model=SimulacionOut)
def simular_tarjeta(
    cuenta_id: int,
    data: SimulacionIn,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = get_credit_card_or_404(db, user.id, cuenta_id)
    return simular_pagos_tarjeta(
        db,
        user.id,
        cuenta,
        abono_extra_mensual=float(data.abono_extra_mensual or 0),
        pago_fijo_mensual=float(data.pago_fijo_mensual) if data.pago_fijo_mensual is not None else None,
        max_meses=data.max_meses,
    )


@router.post("/{cuenta_id}/sugerir-interes", response_model=SugerirInteresOut)
async def sugerir_interes_endpoint(
    cuenta_id: int,
    data: SugerirInteresIn,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = get_credit_card_or_404(db, user.id, cuenta_id)
    key_raw = (
        f"{data.descripcion.strip().lower()}|{data.num_cuotas}|{data.tipo_operacion}|"
        f"{data.idioma}|{cuenta.tasa_mensual_default}|{len(cuenta.tasas_interes_detalle or [])}"
    )
    key_hash = hashlib.sha256(key_raw.encode("utf-8")).hexdigest()[:16]
    cache_key = f"tarjetas:ai_rate:{user.id}:{cuenta_id}:{key_hash}"
    cached = await cache_get(cache_key)
    if cached:
        return cached

    planes = (
        db.query(TarjetaPlanCuotas)
        .filter(
            TarjetaPlanCuotas.usuario_id == user.id,
            TarjetaPlanCuotas.cuenta_id == cuenta_id,
        )
        .order_by(TarjetaPlanCuotas.fecha_compra.desc())
        .limit(40)
        .all()
    )
    result = await anyio.to_thread.run_sync(
        lambda: sugerir_interes_compra(
            cuenta,
            planes,
            descripcion=data.descripcion,
            num_cuotas=data.num_cuotas,
            tipo_operacion=data.tipo_operacion,
            monto=float(data.monto) if data.monto is not None else None,
            idioma=data.idioma,
        )
    )
    ttl = 300 if result.get("origen") in ("antigravity_bridge", "gemini") else 60
    await cache_set(cache_key, result, ttl=ttl)
    return result


@router.post("/{cuenta_id}/compras", response_model=RegistrarCompraTarjetaOut)
async def registrar_compra_tarjeta_endpoint(
    cuenta_id: int,
    data: RegistrarCompraTarjetaIn,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = get_credit_card_or_404(db, user.id, cuenta_id)
    result = registrar_compra_tarjeta(db, user.id, cuenta, data)
    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return result


@router.post("/{cuenta_id}/registrar-pago", response_model=RegistrarPagoTarjetaOut)
async def pagar_tarjeta(
    cuenta_id: int,
    data: RegistrarPagoTarjetaIn,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = get_credit_card_or_404(db, user.id, cuenta_id)
    result = registrar_pago_tarjeta(
        db,
        user.id,
        cuenta,
        modo=data.modo,
        monto=data.monto,
        fecha=data.fecha,
        periodo_fin=data.periodo_fin,
        cuenta_origen_id=data.cuenta_origen_id,
        descripcion=data.descripcion,
        plan_destino_id=data.plan_destino_id,
    )
    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return result


@router.get("/{cuenta_id}/flujos-candidatos", response_model=list[FlujoCandidatoTarjetaOut])
def flujos_candidatos_tarjeta(
    cuenta_id: int,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = get_credit_card_or_404(db, user.id, cuenta_id)
    return listar_flujos_candidatos(db, user.id, cuenta)


@router.post("/{cuenta_id}/vincular-flujo", response_model=PagoVinculadoOut)
async def vincular_flujo_tarjeta_endpoint(
    cuenta_id: int,
    data: VincularFlujoTarjetaIn,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = get_credit_card_or_404(db, user.id, cuenta_id)
    res = vincular_flujo_a_tarjeta(
        db,
        user.id,
        cuenta,
        flujo_id=data.flujo_id,
        periodo_fin=data.periodo_fin,
        plan_destino_id=data.plan_destino_id,
        convertir_a_transferencia=data.convertir_a_transferencia,
        notas=data.notas,
    )
    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return res


@router.delete("/{cuenta_id}/pagos-vinculados/{vinculo_id}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar_pago_vinculado(
    cuenta_id: int,
    vinculo_id: int,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = get_credit_card_or_404(db, user.id, cuenta_id)
    desvincular_pago_tarjeta(db, user.id, cuenta, vinculo_id)
    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")


@router.post("/{cuenta_id}/extracto/preview", response_model=ExtractoPreviewOut)
async def preview_extracto_pdf(
    cuenta_id: int,
    file: UploadFile = File(...),
    password: str | None = Form(default=None),
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    get_credit_card_or_404(db, user.id, cuenta_id)
    raw = await file.read()
    if len(raw) > MAX_PDF_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El archivo supera el límite permitido de 10 MB",
        )
    mime_type = detect_statement_mime_type(raw)
    if mime_type is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Formato no soportado. Sube un extracto en PDF o imagen (PNG, JPG, WebP).",
        )

    processed = raw
    if mime_type == "application/pdf":
        try:
            processed = decrypt_pdf_if_needed(raw, password=password or None)
        except StatementPasswordError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            )
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No se pudo abrir el archivo PDF. Verifica que no esté dañado.",
            )

    ai_attempted = False
    if settings.antigravity_bridge_url:
        ai_attempted = True
        try:
            bridge_url = settings.antigravity_bridge_url
            bridge_key = settings.antigravity_bridge_api_key
            bridge_model = settings.antigravity_bridge_model
            return await anyio.to_thread.run_sync(
                lambda: parse_statement_with_bridge(
                    processed,
                    mime_type=mime_type,
                    bridge_url=bridge_url,
                    api_key=bridge_key,
                    model=bridge_model,
                )
            )
        except Exception as exc:
            logger.warning("Antigravity bridge statement parsing failed (%s)", type(exc).__name__)

    if settings.gemini_api_key:
        ai_attempted = True
        try:
            api_key = settings.gemini_api_key
            model = settings.gemini_model
            return await anyio.to_thread.run_sync(
                lambda: parse_statement_with_gemini(
                    processed,
                    mime_type=mime_type,
                    api_key=api_key,
                    model=model,
                )
            )
        except Exception as exc:
            logger.warning("Gemini statement parsing failed (%s)", type(exc).__name__)

    if ai_attempted:
        if mime_type == "application/pdf":
            try:
                fallback = parse_bancolombia_pdf_bytes(processed)
                warnings = list(fallback.get("advertencias") or [])
                warnings.insert(
                    0,
                    "No se pudo analizar con Gemini IA; se usó el lector local de Bancolombia como respaldo.",
                )
                fallback["advertencias"] = warnings
                return fallback
            except Exception:
                pass
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se pudo analizar el extracto con IA en este momento. Intenta de nuevo en unos segundos.",
        )

    if mime_type != "application/pdf":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Para analizar imágenes de extractos se requiere configurar ANTIGRAVITY_BRIDGE_URL o GEMINI_API_KEY en el servidor.",
        )

    try:
        return parse_bancolombia_pdf_bytes(processed)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se pudo leer el extracto PDF. Verifica que no esté protegido con contraseña.",
        )


@router.post("/{cuenta_id}/extracto/confirmar", response_model=ExtractoConfirmOut)
async def confirmar_extracto_pdf(
    cuenta_id: int,
    data: ExtractoConfirmIn,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = get_credit_card_or_404(db, user.id, cuenta_id)
    result = confirmar_extracto_tarjeta(db, user.id, cuenta, data)
    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return result
