from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Enum, ForeignKey, Integer, Numeric, String

from database import Base

EstadoTransferenciaEnum = Enum(
    "Pendiente",
    "Confirmado",
    name="estado_transferencia_enum",
    create_type=False,
)


class Transferencia(Base):
    __tablename__ = "transferencias"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(
        String(9),
        ForeignKey("usuarios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    cuenta_origen_id = Column(Integer, nullable=False, index=True)
    cuenta_destino_id = Column(Integer, nullable=False, index=True)
    monto = Column(Numeric(14, 2), nullable=False)
    comision = Column(Numeric(14, 2), nullable=False, default=0)
    descripcion = Column(String, nullable=True)
    estado = Column(EstadoTransferenciaEnum, nullable=False)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
