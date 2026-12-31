import calendar
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Security
from sqlalchemy import func
from sqlalchemy.orm import Session

from core.cache import cache_delete_pattern
from core.timezone import today_local
from dependencies import CurrentUser, get_current_user, get_db
from models.categoria import Categoria, TipoMovimientoEnum
from models.flujo import Flujo
from schemas.categoria import CategoriaCreate, CategoriaOut, CategoriaUpdate
from services.icon_defaults import infer_category_icon

router = APIRouter(prefix="/categorias", tags=["Categorias"])


def _serialize_categoria(
    cat: Categoria, gastado: float = 0.0, movimientos_count: int = 0
) -> dict:
    budget = float(cat.presupuesto_mensual or 0)
    pct = round((gastado / budget) * 100, 1) if budget > 0 else None
    tipo_val = (
        cat.tipo_movimiento.value
        if isinstance(cat.tipo_movimiento, TipoMovimientoEnum)
        else str(cat.tipo_movimiento)
    )
    return {
        "id": int(cat.id),  # type: ignore[arg-type]
        "nombre": str(cat.nombre),
        "tipo_movimiento": tipo_val,
        "parent_id": cat.parent_id,
        "presupuesto_mensual": budget,
        "color": str(cat.color or "#10B981"),
        "icono": str(cat.icono or "tag"),
        "gastado_periodo": round(gastado, 2),
        "porcentaje_presupuesto": pct,
        "movimientos_count": movimientos_count,
    }


@router.post("/", response_model=CategoriaOut)
def crear_categoria(
    data: CategoriaCreate,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    tipo_enum = TipoMovimientoEnum(data.tipo_movimiento)

    if (
        db.query(Categoria)
        .filter(
            Categoria.usuario_id == user.id,
            Categoria.nombre == data.nombre,
            Categoria.tipo_movimiento == tipo_enum,
        )
        .first()
    ):
        raise HTTPException(status_code=400, detail="La categoría ya existe")

    if data.parent_id is not None:
        parent = (
            db.query(Categoria)
            .filter(Categoria.id == data.parent_id, Categoria.usuario_id == user.id)
            .first()
        )
        if not parent:
            raise HTTPException(status_code=404, detail="Categoría padre no encontrada")
        if parent.tipo_movimiento != tipo_enum:
            raise HTTPException(
                status_code=400,
                detail="La subcategoría debe tener el mismo tipo que su categoría padre",
            )

    resolved_icon = (data.icono or "").strip() or infer_category_icon(
        data.nombre, data.tipo_movimiento
    )
    categoria = Categoria(
        usuario_id=user.id,
        nombre=data.nombre,
        tipo_movimiento=tipo_enum,
        parent_id=data.parent_id,
        presupuesto_mensual=data.presupuesto_mensual,
        color=data.color,
        icono=resolved_icon,
    )
    db.add(categoria)
    db.commit()
    db.refresh(categoria)
    return _serialize_categoria(categoria)


@router.get("/", response_model=list[CategoriaOut])
def listar_categorias(
    year: int | None = Query(default=None, ge=2000, le=2100),
    month: int | None = Query(default=None, ge=1, le=12),
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    today = today_local()
    y = year or today.year
    m = month or today.month
    last_day = calendar.monthrange(y, m)[1]
    start_date = date(y, m, 1)
    end_date = date(y, m, last_day)

    categorias = (
        db.query(Categoria)
        .filter(Categoria.usuario_id == user.id)
        .order_by(Categoria.nombre)
        .all()
    )

    period_rows = (
        db.query(Flujo.categoria_id, func.coalesce(func.sum(Flujo.monto), 0))
        .filter(
            Flujo.usuario_id == user.id,
            Flujo.estado == "Confirmado",
            Flujo.transferencia_id.is_(None),
            Flujo.fecha >= start_date,
            Flujo.fecha <= end_date,
        )
        .group_by(Flujo.categoria_id)
        .all()
    )
    period_map = {int(cid): float(total) for cid, total in period_rows}

    count_rows = (
        db.query(Flujo.categoria_id, func.count(Flujo.id))
        .filter(Flujo.usuario_id == user.id, Flujo.transferencia_id.is_(None))
        .group_by(Flujo.categoria_id)
        .all()
    )
    count_map = {int(cid): int(cnt) for cid, cnt in count_rows}

    return [
        _serialize_categoria(
            c,
            gastado=period_map.get(int(c.id), 0.0),  # type: ignore[arg-type]
            movimientos_count=count_map.get(int(c.id), 0),  # type: ignore[arg-type]
        )
        for c in categorias
    ]


@router.put("/{categoria_id}", response_model=CategoriaOut)
def actualizar_categoria(
    categoria_id: int,
    data: CategoriaUpdate,
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    categoria = (
        db.query(Categoria)
        .filter(Categoria.id == categoria_id, Categoria.usuario_id == user.id)
        .first()
    )
    if not categoria:
        raise HTTPException(status_code=404, detail="Categoría no encontrada")

    updates = data.model_dump(exclude_unset=True)
    if "tipo_movimiento" in updates and updates["tipo_movimiento"] is not None:
        updates["tipo_movimiento"] = TipoMovimientoEnum(updates["tipo_movimiento"])

    if "parent_id" in updates and updates["parent_id"] == categoria_id:
        raise HTTPException(
            status_code=400, detail="Una categoría no puede ser padre de sí misma"
        )

    for field, value in updates.items():
        setattr(categoria, field, value)

    db.commit()
    db.refresh(categoria)
    return _serialize_categoria(categoria)


@router.delete("/{categoria_id}")
async def eliminar_categoria(
    categoria_id: int,
    reassign_to_id: int | None = Query(default=None),
    user: CurrentUser = Security(get_current_user),
    db: Session = Depends(get_db),
):
    categoria = (
        db.query(Categoria)
        .filter(Categoria.id == categoria_id, Categoria.usuario_id == user.id)
        .first()
    )
    if not categoria:
        raise HTTPException(status_code=404, detail="Categoría no encontrada")

    mov_count = (
        db.query(func.count(Flujo.id))
        .filter(Flujo.usuario_id == user.id, Flujo.categoria_id == categoria.id)
        .scalar()
        or 0
    )

    if mov_count > 0:
        if reassign_to_id is None:
            raise HTTPException(
                status_code=409,
                detail="La categoría está en uso. Debes reasignar sus movimientos antes de eliminarla.",
            )
        if reassign_to_id == categoria_id:
            raise HTTPException(
                status_code=400,
                detail="La categoría destino debe ser diferente a la eliminada.",
            )
        target = (
            db.query(Categoria)
            .filter(Categoria.id == reassign_to_id, Categoria.usuario_id == user.id)
            .first()
        )
        if not target:
            raise HTTPException(
                status_code=404, detail="Categoría destino no encontrada"
            )
        if target.tipo_movimiento != categoria.tipo_movimiento:
            raise HTTPException(
                status_code=400,
                detail="La categoría destino debe ser del mismo tipo de movimiento.",
            )

        db.query(Flujo).filter(
            Flujo.usuario_id == user.id, Flujo.categoria_id == categoria.id
        ).update({Flujo.categoria_id: target.id}, synchronize_session=False)

    db.query(Categoria).filter(
        Categoria.usuario_id == user.id, Categoria.parent_id == categoria.id
    ).update({Categoria.parent_id: None}, synchronize_session=False)

    db.delete(categoria)
    db.commit()

    await cache_delete_pattern(f"flujo:list:{user.id}")
    return {"detail": "Categoría eliminada correctamente"}
