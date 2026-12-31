from sqlalchemy.orm import Session

from constants.categorias_default import (
    CATEGORIAS_EGRESO_DEFAULT,
    CATEGORIAS_INGRESO_DEFAULT,
)
from models.categoria import Categoria, TipoMovimientoEnum
from services.icon_defaults import default_category_color, infer_category_icon


def crear_categorias_default(usuario_id: str, db: Session):
    categorias = []

    for idx, nombre in enumerate(CATEGORIAS_INGRESO_DEFAULT):
        categorias.append(
            Categoria(
                usuario_id=usuario_id,
                nombre=nombre,
                tipo_movimiento=TipoMovimientoEnum.Ingreso,
                icono=infer_category_icon(nombre, "Ingreso"),
                color=default_category_color(idx),
            )
        )

    for idx, nombre in enumerate(CATEGORIAS_EGRESO_DEFAULT):
        categorias.append(
            Categoria(
                usuario_id=usuario_id,
                nombre=nombre,
                tipo_movimiento=TipoMovimientoEnum.Egreso,
                icono=infer_category_icon(nombre, "Egreso"),
                color=default_category_color(idx),
            )
        )

    db.add_all(categorias)
