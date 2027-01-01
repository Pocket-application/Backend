from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Security
from sqlalchemy.orm import Session

from core.cache import cache_delete_pattern
from dependencies import CurrentUser, get_current_user, get_db
from models.cuenta import Cuenta
from models.flujo import Flujo
from schemas.cuenta import (
    CuentaCreate,
    CuentaOut,
    CuentaReconcileIn,
    CuentasResumenOut,
    CuentaUpdate,
)
from services.cuentas_service import (
    calcular_saldos_por_cuenta,
    obtener_resumen_cuentas,
    registrar_ajuste_saldo,
    serialize_cuenta,
)
from services.icon_defaults import infer_account_icon
from services.tarjetas_service import ea_to_tmv, tmv_to_ea

router = APIRouter(prefix="/cuentas", tags=["Cuentas"])


@router.get("/resumen", response_model=CuentasResumenOut)
def resumen_cuentas(
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    return obtener_resumen_cuentas(db, user.id)


@router.post("/", response_model=CuentaOut)
async def crear_cuenta(
    data: CuentaCreate,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    if (
        db.query(Cuenta)
        .filter(Cuenta.usuario_id == user.id, Cuenta.nombre == data.nombre)
        .first()
    ):
        raise HTTPException(status_code=400, detail="La cuenta ya existe")

    tmv = Decimal(str(data.tasa_mensual_default or 0))
    tea = Decimal(str(data.tasa_ea_default or 0))
    if tmv > 0 and tea == 0:
        tea = Decimal(str(tmv_to_ea(float(tmv))))
    elif tea > 0 and tmv == 0:
        tmv = Decimal(str(ea_to_tmv(float(tea))))

    resolved_icon = (data.icono or "").strip() or infer_account_icon(data.nombre, data.tipo)
    cuenta = Cuenta(
        nombre=data.nombre,
        usuario_id=user.id,
        tipo=data.tipo,
        cupo_credito=data.cupo_credito,
        color=data.color,
        icono=resolved_icon,
        institucion=data.institucion,
        activa=data.activa,
        dia_corte=data.dia_corte,
        dia_pago=data.dia_pago,
        tasa_mensual_default=tmv,
        tasa_ea_default=tea,
        cuota_manejo_mensual=data.cuota_manejo_mensual,
        comision_avance_default=data.comision_avance_default,
        ultimos_digitos=data.ultimos_digitos,
    )

    db.add(cuenta)
    db.flush()

    saldo = 0.0
    if data.saldo_inicial != Decimal("0"):
        saldo = registrar_ajuste_saldo(
            db,
            user.id,
            cuenta,
            data.saldo_inicial,
            descripcion="Saldo inicial",
            categoria_nombre="Saldo inicial",
        )

    db.commit()
    db.refresh(cuenta)

    await cache_delete_pattern(f"saldos:*:{user.id}*")
    await cache_delete_pattern(f"flujo:list:{user.id}")

    return serialize_cuenta(cuenta, saldo)


@router.get("/", response_model=list[CuentaOut])
def listar_cuentas(
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuentas = (
        db.query(Cuenta)
        .filter(Cuenta.usuario_id == user.id)
        .order_by(Cuenta.nombre)
        .all()
    )
    saldos_map = calcular_saldos_por_cuenta(db, user.id)
    return [serialize_cuenta(c, saldos_map.get(int(c.id), 0.0)) for c in cuentas]  # type: ignore[arg-type]


@router.put("/{cuenta_id}", response_model=CuentaOut)
async def actualizar_cuenta(
    cuenta_id: int,
    data: CuentaUpdate,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = (
        db.query(Cuenta)
        .filter(Cuenta.id == cuenta_id, Cuenta.usuario_id == user.id)
        .first()
    )
    if not cuenta:
        raise HTTPException(status_code=404, detail="Cuenta no encontrada")

    updates = data.model_dump(exclude_unset=True)
    if "tasa_mensual_default" in updates and "tasa_ea_default" not in updates and updates["tasa_mensual_default"] is not None:
        updates["tasa_ea_default"] = Decimal(str(tmv_to_ea(float(updates["tasa_mensual_default"]))))
    elif "tasa_ea_default" in updates and "tasa_mensual_default" not in updates and updates["tasa_ea_default"] is not None:
        updates["tasa_mensual_default"] = Decimal(str(ea_to_tmv(float(updates["tasa_ea_default"]))))
    for field, value in updates.items():
        setattr(cuenta, field, value)

    db.commit()
    db.refresh(cuenta)

    await cache_delete_pattern(f"saldos:*:{user.id}*")
    saldos_map = calcular_saldos_por_cuenta(db, user.id)
    return serialize_cuenta(cuenta, saldos_map.get(int(cuenta.id), 0.0))  # type: ignore[arg-type]


@router.post("/{cuenta_id}/reconcile", response_model=CuentaOut)
async def conciliar_cuenta(
    cuenta_id: int,
    data: CuentaReconcileIn,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = (
        db.query(Cuenta)
        .filter(Cuenta.id == cuenta_id, Cuenta.usuario_id == user.id)
        .first()
    )
    if not cuenta:
        raise HTTPException(status_code=404, detail="Cuenta no encontrada")

    saldo = registrar_ajuste_saldo(
        db,
        user.id,
        cuenta,
        data.saldo_real,
        descripcion=data.descripcion or "Reajuste de saldo",
        categoria_nombre="Reajuste de saldo",
    )
    db.commit()
    db.refresh(cuenta)

    await cache_delete_pattern(f"saldos:*:{user.id}*")
    await cache_delete_pattern(f"flujo:list:{user.id}")

    return serialize_cuenta(cuenta, saldo)


@router.delete("/{cuenta_id}")
async def eliminar_cuenta(
    cuenta_id: int,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = (
        db.query(Cuenta)
        .filter(Cuenta.id == cuenta_id, Cuenta.usuario_id == user.id)
        .first()
    )
    if not cuenta:
        raise HTTPException(status_code=404, detail="Cuenta no encontrada")

    has_movements = (
        db.query(Flujo.id)
        .filter(Flujo.cuenta_id == cuenta.id, Flujo.usuario_id == user.id)
        .first()
        is not None
    )
    if has_movements:
        raise HTTPException(
            status_code=409,
            detail="No se puede eliminar una cuenta con movimientos asociados",
        )

    db.delete(cuenta)
    db.commit()

    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return {"detail": "Cuenta eliminada correctamente"}
