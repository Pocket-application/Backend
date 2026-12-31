from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Security
from sqlalchemy.orm import Session

from core.cache import cache_delete_pattern
from core.timezone import get_user_timezone, today_local
from dependencies import CurrentUser, get_current_user, get_db
from models.categoria import Categoria
from models.compromiso import Compromiso
from models.cuenta import Cuenta
from schemas.compromiso import (
    CalendarioMesOut,
    CompromisoCreate,
    CompromisoOut,
    EjecucionOut,
    EjecutarCompromisoIn,
    ReversionOut,
    RevertirCompromisoIn,
)
from services.calendario_service import (
    ejecutar_compromiso,
    obtener_calendario_mes,
    revertir_ejecucion_compromiso,
)

router = APIRouter(prefix="/calendario", tags=["Calendario"])


@router.post("/compromisos", response_model=CompromisoOut)
async def crear_compromiso(
    data: CompromisoCreate,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    cuenta = (
        db.query(Cuenta)
        .filter(Cuenta.id == data.cuenta_id, Cuenta.usuario_id == user.id)
        .first()
    )
    if not cuenta:
        raise HTTPException(status_code=404, detail="Cuenta no encontrada")

    cat = (
        db.query(Categoria)
        .filter(Categoria.id == data.categoria_id, Categoria.usuario_id == user.id)
        .first()
    )
    if not cat:
        raise HTTPException(status_code=404, detail="Categoría no encontrada")

    cat_tipo = (
        cat.tipo_movimiento.value
        if hasattr(cat.tipo_movimiento, "value")
        else str(cat.tipo_movimiento)
    )
    if cat_tipo != data.tipo_movimiento:
        raise HTTPException(
            status_code=400,
            detail="La categoría no coincide con el tipo de movimiento",
        )

    if data.fecha_fin is not None and data.fecha_fin < data.fecha_inicio:
        raise HTTPException(
            status_code=400,
            detail="La fecha límite no puede ser anterior a la fecha inicial",
        )

    if data.completado:
        user_tz = get_user_timezone(db, user.id)
        if data.fecha_inicio > today_local(user_tz):
            raise HTTPException(
                status_code=400,
                detail="No se pueden aprobar movimientos con fecha futura",
            )

    comp = Compromiso(
        usuario_id=user.id,
        titulo=data.titulo,
        monto=data.monto,
        tipo_movimiento=data.tipo_movimiento,
        cuenta_id=data.cuenta_id,
        categoria_id=data.categoria_id,
        frecuencia=data.frecuencia,
        fecha_inicio=data.fecha_inicio,
        fecha_fin=data.fecha_fin,
        activo=data.activo,
    )
    db.add(comp)
    db.commit()
    db.refresh(comp)

    if data.completado:
        ejecutar_compromiso(
            db=db,
            usuario_id=user.id,
            compromiso_id=int(comp.id),  # type: ignore[arg-type]
            fecha_programada=data.fecha_inicio,
        )
        await cache_delete_pattern(f"flujo:list:{user.id}")
        await cache_delete_pattern(f"saldos:*:{user.id}*")

    return comp


@router.get("/compromisos", response_model=list[CompromisoOut])
def listar_compromisos(
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    return (
        db.query(Compromiso)
        .filter(Compromiso.usuario_id == user.id)
        .order_by(Compromiso.fecha_inicio.asc())
        .all()
    )


@router.delete("/compromisos/{compromiso_id}")
def eliminar_compromiso(
    compromiso_id: int,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    comp = (
        db.query(Compromiso)
        .filter(Compromiso.id == compromiso_id, Compromiso.usuario_id == user.id)
        .first()
    )
    if not comp:
        raise HTTPException(status_code=404, detail="Compromiso no encontrado")
    db.delete(comp)
    db.commit()
    return {"detail": "Compromiso eliminado correctamente"}


@router.get("/mes", response_model=CalendarioMesOut)
def calendario_mes(
    year: int = Query(default_factory=lambda: today_local().year, ge=2000, le=2100),
    month: int = Query(default_factory=lambda: today_local().month, ge=1, le=12),
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    return obtener_calendario_mes(db, user.id, year, month)


@router.post("/compromisos/{compromiso_id}/ejecutar", response_model=EjecucionOut)
async def ejecutar_pago(
    compromiso_id: int,
    data: EjecutarCompromisoIn,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    result = ejecutar_compromiso(
        db=db,
        usuario_id=user.id,
        compromiso_id=compromiso_id,
        fecha_programada=data.fecha_programada,
        monto_override=data.monto,
        cuenta_id_override=data.cuenta_id,
        fecha_pago=data.fecha_pago,
    )
    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return result


@router.post("/compromisos/{compromiso_id}/revertir", response_model=ReversionOut)
async def revertir_pago(
    compromiso_id: int,
    data: RevertirCompromisoIn,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    result = revertir_ejecucion_compromiso(
        db=db,
        usuario_id=user.id,
        compromiso_id=compromiso_id,
        fecha_programada=data.fecha_programada,
    )
    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return result
