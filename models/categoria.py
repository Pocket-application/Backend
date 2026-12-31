import enum

from sqlalchemy import (
    CheckConstraint,
    Column,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)

from database import Base


class TipoMovimientoEnum(str, enum.Enum):
    Ingreso = "Ingreso"
    Egreso = "Egreso"


class Categoria(Base):
    __tablename__ = "categorias"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(
        String(9),
        ForeignKey("usuarios.id", ondelete="CASCADE"),
        nullable=False,
    )
    nombre = Column(String, nullable=False)
    tipo_movimiento = Column(
        Enum(TipoMovimientoEnum, name="tipo_movimiento_enum", create_type=False),
        nullable=False,
    )
    parent_id = Column(
        Integer,
        ForeignKey("categorias.id", ondelete="SET NULL"),
        nullable=True,
    )
    presupuesto_mensual = Column(Numeric(14, 2), nullable=False, default=0)
    color = Column(String(32), nullable=False, default="#10B981")
    icono = Column(String(40), nullable=False, default="tag")

    __table_args__ = (
        CheckConstraint(
            "tipo_movimiento IN ('Ingreso','Egreso')",
            name="ck_categoria_tipo_movimiento",
        ),
        UniqueConstraint(
            "usuario_id",
            "nombre",
            "tipo_movimiento",
            name="uq_usuario_categoria",
        ),
    )
