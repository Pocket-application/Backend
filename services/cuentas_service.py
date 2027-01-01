from decimal import Decimal

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from core.timezone import current_local_time, get_user_timezone, today_local

from models.categoria import Categoria, TipoMovimientoEnum
from models.cuenta import Cuenta
from models.flujo import Flujo


def _get_or_create_categoria(
    db: Session, usuario_id: str, nombre: str, tipo_movimiento: str
) -> Categoria:
    cat = (
        db.query(Categoria)
        .filter(
            Categoria.usuario_id == usuario_id,
            Categoria.nombre == nombre,
            Categoria.tipo_movimiento == tipo_movimiento,
        )
        .first()
    )
    if cat is None:
        cat = Categoria(
            usuario_id=usuario_id,
            nombre=nombre,
            tipo_movimiento=TipoMovimientoEnum(tipo_movimiento),
        )
        db.add(cat)
        db.flush()
    return cat


def calcular_saldos_por_cuenta(db: Session, usuario_id: str) -> dict[int, float]:
    rows = (
        db.query(
            Flujo.cuenta_id,
            func.coalesce(
                func.sum(
                    case(
                        (Flujo.tipo_movimiento == "Ingreso", Flujo.monto),
                        else_=-Flujo.monto,
                    )
                ),
                0,
            ),
        )
        .filter(Flujo.usuario_id == usuario_id, Flujo.estado == "Confirmado")
        .group_by(Flujo.cuenta_id)
        .all()
    )
    return {int(cid): float(total) for cid, total in rows}


def serialize_cuenta(cuenta: Cuenta, saldo: float) -> dict:
    tipo = str(cuenta.tipo or "banco")
    cupo = float(cuenta.cupo_credito or 0)
    is_credit = tipo == "tarjeta_credito"
    is_debt = tipo in ("tarjeta_credito", "prestamo")
    deuda = round(abs(saldo), 2) if (is_debt and saldo < 0) else 0.0
    utilizacion_pct = (
        round((deuda / cupo) * 100, 1) if (is_credit and cupo > 0) else None
    )
    return {
        "id": int(cuenta.id),  # type: ignore[arg-type]
        "nombre": str(cuenta.nombre),
        "tipo": tipo,
        "cupo_credito": cupo,
        "color": str(cuenta.color or "#10B981"),
        "icono": str(cuenta.icono or "wallet"),
        "institucion": cuenta.institucion,
        "activa": bool(cuenta.activa),
        "saldo": round(saldo, 2),
        "deuda": deuda,
        "utilizacion_pct": utilizacion_pct,
        "dia_corte": int(cuenta.dia_corte) if cuenta.dia_corte is not None else None,  # type: ignore[arg-type]
        "dia_pago": int(cuenta.dia_pago) if cuenta.dia_pago is not None else None,  # type: ignore[arg-type]
        "tasa_mensual_default": round(float(cuenta.tasa_mensual_default or 0), 4),
        "tasa_ea_default": round(float(cuenta.tasa_ea_default or 0), 4),
        "cuota_manejo_mensual": round(float(cuenta.cuota_manejo_mensual or 0), 2),
        "comision_avance_default": round(float(cuenta.comision_avance_default or 0), 2),
        "ultimos_digitos": cuenta.ultimos_digitos,
    }


def obtener_resumen_cuentas(db: Session, usuario_id: str) -> dict:
    cuentas = (
        db.query(Cuenta)
        .filter(Cuenta.usuario_id == usuario_id)
        .order_by(Cuenta.nombre)
        .all()
    )
    saldos_map = calcular_saldos_por_cuenta(db, usuario_id)
    items = [serialize_cuenta(c, saldos_map.get(int(c.id), 0.0)) for c in cuentas]  # type: ignore[arg-type]

    activos = 0.0
    pasivos = 0.0
    for item in items:
        if item["tipo"] in ("tarjeta_credito", "prestamo"):
            if item["saldo"] < 0:
                pasivos += abs(item["saldo"])
            else:
                activos += item["saldo"]
        else:
            if item["saldo"] >= 0:
                activos += item["saldo"]
            else:
                pasivos += abs(item["saldo"])

    activos = round(activos, 2)
    pasivos = round(pasivos, 2)
    return {
        "cuentas": items,
        "activos": activos,
        "pasivos": pasivos,
        "patrimonio_neto": round(activos - pasivos, 2),
    }


def registrar_ajuste_saldo(
    db: Session,
    usuario_id: str,
    cuenta: Cuenta,
    saldo_real: Decimal,
    descripcion: str = "Reajuste de saldo",
    categoria_nombre: str = "Reajuste de saldo",
) -> float:
    saldos_map = calcular_saldos_por_cuenta(db, usuario_id)
    saldo_actual = Decimal(str(saldos_map.get(int(cuenta.id), 0.0)))  # type: ignore[arg-type]
    diferencia = saldo_real - saldo_actual

    if diferencia == 0:
        return float(saldo_actual)

    if diferencia > 0:
        tipo_mov = "Ingreso"
        monto = diferencia
        tipo_egreso = None
    else:
        tipo_mov = "Egreso"
        monto = abs(diferencia)
        tipo_egreso = "Variable"

    user_tz = get_user_timezone(db, usuario_id)
    categoria = _get_or_create_categoria(db, usuario_id, categoria_nombre, tipo_mov)
    movimiento = Flujo(
        usuario_id=usuario_id,
        fecha=today_local(user_tz),
        hora=current_local_time(user_tz),
        descripcion=descripcion,
        categoria_id=categoria.id,
        cuenta_id=cuenta.id,
        tipo_movimiento=tipo_mov,
        tipo_egreso=tipo_egreso,
        estado="Confirmado",
        monto=monto,
    )
    db.add(movimiento)
    db.flush()
    return float(saldo_real)
