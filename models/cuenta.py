from sqlalchemy import Boolean, Column, ForeignKey, Integer, Numeric, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB

from database import Base


class Cuenta(Base):
    __tablename__ = "cuentas"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(
        String(9),
        ForeignKey("usuarios.id", ondelete="CASCADE"),
        nullable=False,
    )
    nombre = Column(String, nullable=False)
    tipo = Column(String(32), nullable=False, default="banco")
    cupo_credito = Column(Numeric(14, 2), nullable=False, default=0)
    color = Column(String(32), nullable=False, default="#10B981")
    icono = Column(String(40), nullable=False, default="wallet")
    institucion = Column(String, nullable=True)
    activa = Column(Boolean, nullable=False, default=True)
    dia_corte = Column(Integer, nullable=True)
    dia_pago = Column(Integer, nullable=True)
    tasa_mensual_default = Column(Numeric(8, 4), nullable=False, default=0)
    tasa_ea_default = Column(Numeric(8, 4), nullable=False, default=0)
    cuota_manejo_mensual = Column(Numeric(14, 2), nullable=False, default=0)
    comision_avance_default = Column(Numeric(14, 2), nullable=False, default=0)
    ultimos_digitos = Column(String(4), nullable=True)
    tasas_interes_detalle = Column(
        JSONB,
        nullable=False,
        server_default=text("'[]'::jsonb"),
        default=list,
    )

    __table_args__ = (
        UniqueConstraint("usuario_id", "nombre", name="uq_usuario_cuenta"),
    )
