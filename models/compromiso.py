from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from core.timezone import today_local
from database import Base

TipoMovimientoCompromiso = Enum(
    "Ingreso",
    "Egreso",
    name="tipo_movimiento_enum",
    create_type=False,
)


class Compromiso(Base):
    __tablename__ = "compromisos"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        String(9),
        ForeignKey("usuarios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    titulo = Column(String, nullable=False)
    monto = Column(Numeric(14, 2), nullable=False)
    tipo_movimiento = Column(TipoMovimientoCompromiso, nullable=False, default="Egreso")
    cuenta_id = Column(
        Integer,
        ForeignKey("cuentas.id", ondelete="RESTRICT"),
        nullable=False,
    )
    categoria_id = Column(
        Integer,
        ForeignKey("categorias.id", ondelete="RESTRICT"),
        nullable=False,
    )
    frecuencia = Column(String(20), nullable=False, default="unico")
    fecha_inicio = Column(Date, nullable=False, default=today_local)
    fecha_fin = Column(Date, nullable=True)
    activo = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class CompromisoEjecucion(Base):
    __tablename__ = "compromiso_ejecuciones"

    id = Column(Integer, primary_key=True, index=True)
    compromiso_id = Column(
        Integer,
        ForeignKey("compromisos.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    usuario_id = Column(
        String(9),
        ForeignKey("usuarios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    fecha_programada = Column(Date, nullable=False)
    flujo_id = Column(
        Integer,
        ForeignKey("flujo.id", ondelete="SET NULL"),
        nullable=True,
    )
    pagado_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "compromiso_id", "fecha_programada", name="uq_compromiso_fecha"
        ),
    )
