import math
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Security, status
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from core.cache import cache_delete_pattern
from core.timezone import current_local_time, get_user_timezone, today_local
from dependencies import CurrentUser, get_current_user, get_db
from decimal import Decimal
from models.categoria import Categoria
from models.cuenta import Cuenta
from models.flujo import Flujo
from models.tarjeta import TarjetaPlanCuotas
from services.tarjetas_service import tmv_to_ea
from schemas.flujo import (
    FlujoBatchDeleteIn,
    FlujoBatchUpdateIn,
    FlujoCreate,
    FlujoOut,
    FlujoPaginatedOut,
    FlujoUpdate,
)

router = APIRouter(prefix="/flujo", tags=["Flujo"])


def _ensure_not_future_confirmed(estado: str, fecha: date, user_tz: str) -> None:
    if estado == "Confirmado" and fecha > today_local(user_tz):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se pueden aprobar movimientos con fecha futura",
        )


def _apply_flujo_filters(
    query,
    *,
    search: str | None = None,
    fecha_inicio: date | None = None,
    fecha_fin: date | None = None,
    tipo_movimiento: str | None = None,
    cuenta_id: int | None = None,
    categoria_id: int | None = None,
    estado: str | None = None,
    include_transfers: bool = False,
):
    if not include_transfers:
        query = query.filter(Flujo.transferencia_id.is_(None))
    if search:
        query = query.filter(Flujo.descripcion.ilike(f"%{search.strip()}%"))
    if fecha_inicio:
        query = query.filter(Flujo.fecha >= fecha_inicio)
    if fecha_fin:
        query = query.filter(Flujo.fecha <= fecha_fin)
    if tipo_movimiento:
        query = query.filter(Flujo.tipo_movimiento == tipo_movimiento)
    if cuenta_id:
        query = query.filter(Flujo.cuenta_id == cuenta_id)
    if categoria_id:
        query = query.filter(Flujo.categoria_id == categoria_id)
    if estado:
        query = query.filter(Flujo.estado == estado)
    return query


@router.post("/", response_model=FlujoOut)
async def crear_movimiento(
    data: FlujoCreate,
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

    categoria = (
        db.query(Categoria)
        .filter(Categoria.id == data.categoria_id, Categoria.usuario_id == user.id)
        .first()
    )
    if not categoria:
        raise HTTPException(status_code=404, detail="Categoría no encontrada")

    user_tz = get_user_timezone(db, user.id)
    estado_val = data.estado.value if hasattr(data.estado, "value") else str(data.estado)
    _ensure_not_future_confirmed(estado_val, data.fecha, user_tz)
    movimiento = Flujo(
        usuario_id=user.id,
        fecha=data.fecha,
        hora=data.hora or current_local_time(user_tz),
        descripcion=data.descripcion,
        categoria_id=data.categoria_id,
        cuenta_id=data.cuenta_id,
        tipo_movimiento=data.tipo_movimiento,
        tipo_egreso=data.tipo_egreso,
        estado=data.estado,
        monto=data.monto,
    )

    db.add(movimiento)
    db.flush()

    if (
        cuenta.tipo == "tarjeta_credito"
        and data.tipo_movimiento == "Egreso"
        and data.monto > 0
        and (data.num_cuotas is not None or cuenta.dia_corte is not None)
    ):
        num_cuotas = data.num_cuotas or 1
        if data.sin_interes or (num_cuotas == 1 and data.tasa_mensual is None):
            tmv = 0.0
        elif data.tasa_mensual is not None:
            tmv = float(data.tasa_mensual)
        else:
            tmv = float(cuenta.tasa_mensual_default or 0)
        monto_dec = Decimal(str(round(data.monto, 2)))
        cuota_cap = (monto_dec / Decimal(num_cuotas)).quantize(Decimal("0.01"))
        db.add(
            TarjetaPlanCuotas(
                usuario_id=user.id,
                cuenta_id=data.cuenta_id,
                flujo_id=movimiento.id,
                descripcion=(data.descripcion or categoria.nombre or "Compra tarjeta").strip(),
                tipo_operacion=data.tipo_operacion_tarjeta,
                fecha_compra=data.fecha,
                valor_original=monto_dec,
                num_cuotas=num_cuotas,
                cuota_actual=0,
                cuota_capital=cuota_cap,
                saldo_pendiente=monto_dec,
                tasa_mensual=Decimal(str(round(tmv, 4))),
                tasa_ea=Decimal(str(tmv_to_ea(tmv))),
                activo=True,
            )
        )

    db.commit()
    db.refresh(movimiento)

    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return movimiento


@router.get("/", response_model=list[FlujoOut])
async def listar_movimientos(
    search: str | None = Query(default=None),
    fecha_inicio: date | None = Query(default=None),
    fecha_fin: date | None = Query(default=None),
    tipo_movimiento: str | None = Query(default=None),
    cuenta_id: int | None = Query(default=None),
    categoria_id: int | None = Query(default=None),
    estado: str | None = Query(default=None),
    include_transfers: bool = Query(default=False),
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    query = _apply_flujo_filters(
        db.query(Flujo).filter(Flujo.usuario_id == user.id),
        search=search,
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        tipo_movimiento=tipo_movimiento,
        cuenta_id=cuenta_id,
        categoria_id=categoria_id,
        estado=estado,
        include_transfers=include_transfers,
    )
    return query.order_by(Flujo.fecha.desc(), Flujo.hora.desc(), Flujo.id.desc()).all()


@router.get("/paginated", response_model=FlujoPaginatedOut)
async def listar_movimientos_paginados(
    search: str | None = Query(default=None),
    fecha_inicio: date | None = Query(default=None),
    fecha_fin: date | None = Query(default=None),
    tipo_movimiento: str | None = Query(default=None),
    cuenta_id: int | None = Query(default=None),
    categoria_id: int | None = Query(default=None),
    estado: str | None = Query(default=None),
    include_transfers: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=10, le=100),
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    if page_size not in (10, 25, 50, 100):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="page_size debe ser 10, 25, 50 o 100",
        )
    base_query = _apply_flujo_filters(
        db.query(Flujo).filter(Flujo.usuario_id == user.id),
        search=search,
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        cuenta_id=cuenta_id,
        categoria_id=categoria_id,
        estado=estado,
        include_transfers=include_transfers,
    )

    ing_sum, egr_sum = (
        base_query.with_entities(
            func.coalesce(
                func.sum(case((Flujo.tipo_movimiento == "Ingreso", Flujo.monto), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(case((Flujo.tipo_movimiento == "Egreso", Flujo.monto), else_=0)),
                0,
            ),
        ).first()
        or (0, 0)
    )
    total_ingresos = round(float(ing_sum or 0), 2)
    total_egresos = round(float(egr_sum or 0), 2)
    balance_neto = round(total_ingresos - total_egresos, 2)

    filtered_query = (
        base_query.filter(Flujo.tipo_movimiento == tipo_movimiento)
        if tipo_movimiento
        else base_query
    )
    total = int(filtered_query.with_entities(func.count(Flujo.id)).scalar() or 0)
    total_pages = max(1, math.ceil(total / page_size))
    safe_page = min(page, total_pages)
    items = (
        filtered_query.order_by(Flujo.fecha.desc(), Flujo.hora.desc(), Flujo.id.desc())
        .offset((safe_page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    return {
        "items": items,
        "total": total,
        "page": safe_page,
        "page_size": page_size,
        "total_pages": total_pages,
        "total_ingresos": total_ingresos,
        "total_egresos": total_egresos,
        "balance_neto": balance_neto,
    }


@router.post("/batch/delete")
async def batch_delete_movimientos(
    data: FlujoBatchDeleteIn,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    deleted = (
        db.query(Flujo)
        .filter(
            Flujo.usuario_id == user.id,
            Flujo.id.in_(data.ids),
            Flujo.transferencia_id.is_(None),
        )
        .delete(synchronize_session=False)
    )
    db.commit()

    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return {"deleted": int(deleted)}


@router.post("/batch/update")
async def batch_update_movimientos(
    data: FlujoBatchUpdateIn,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    updates: dict = {}
    if data.estado is not None:
        estado_val = data.estado.value if hasattr(data.estado, "value") else str(data.estado)
        if estado_val == "Confirmado":
            user_tz = get_user_timezone(db, user.id)
            hoy = today_local(user_tz)
            has_future = (
                db.query(Flujo.id)
                .filter(
                    Flujo.usuario_id == user.id,
                    Flujo.id.in_(data.ids),
                    Flujo.transferencia_id.is_(None),
                    Flujo.fecha > hoy,
                )
                .first()
            )
            if has_future:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No se pueden aprobar movimientos con fecha futura",
                )
        updates[Flujo.estado] = data.estado
    if data.categoria_id is not None:
        cat = (
            db.query(Categoria)
            .filter(Categoria.id == data.categoria_id, Categoria.usuario_id == user.id)
            .first()
        )
        if not cat:
            raise HTTPException(status_code=404, detail="Categoría no encontrada")
        updates[Flujo.categoria_id] = data.categoria_id

    if not updates:
        return {"updated": 0}

    updated = (
        db.query(Flujo)
        .filter(
            Flujo.usuario_id == user.id,
            Flujo.id.in_(data.ids),
            Flujo.transferencia_id.is_(None),
        )
        .update(updates, synchronize_session=False)
    )
    db.commit()

    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return {"updated": int(updated)}


@router.put("/{movimiento_id}", response_model=FlujoOut)
async def actualizar_movimiento(
    movimiento_id: int,
    data: FlujoUpdate,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    movimiento = (
        db.query(Flujo)
        .filter(Flujo.id == movimiento_id, Flujo.usuario_id == user.id)
        .first()
    )
    if not movimiento:
        raise HTTPException(status_code=404, detail="Movimiento no encontrado")

    if movimiento.transferencia_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Los movimientos de una transferencia solo se editan desde Transferencias",
        )

    payload = data.model_dump(exclude_unset=True)
    user_tz = get_user_timezone(db, user.id)
    next_estado = (
        payload["estado"]
        if "estado" in payload and payload["estado"] is not None
        else (movimiento.estado.value if hasattr(movimiento.estado, "value") else str(movimiento.estado))
    )
    next_estado_val = next_estado.value if hasattr(next_estado, "value") else str(next_estado)
    next_fecha = payload["fecha"] if "fecha" in payload and payload["fecha"] is not None else movimiento.fecha
    _ensure_not_future_confirmed(next_estado_val, next_fecha, user_tz)

    for campo, valor in payload.items():
        if campo == "tipo_egreso" and movimiento.tipo_movimiento == "Ingreso":
            continue
        if campo == "hora" and valor is None:
            continue
        setattr(movimiento, campo, valor)

    db.commit()
    db.refresh(movimiento)

    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
    return movimiento


@router.delete("/{movimiento_id}", status_code=status.HTTP_204_NO_CONTENT)
async def eliminar_movimiento(
    movimiento_id: int,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    movimiento = (
        db.query(Flujo)
        .filter(Flujo.id == movimiento_id, Flujo.usuario_id == user.id)
        .first()
    )
    if not movimiento:
        raise HTTPException(status_code=404, detail="Movimiento no encontrado")

    if movimiento.transferencia_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Los movimientos de una transferencia solo se revierten desde Transferencias",
        )

    db.delete(movimiento)
    db.commit()

    await cache_delete_pattern(f"flujo:list:{user.id}")
    await cache_delete_pattern(f"saldos:*:{user.id}*")
