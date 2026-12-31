from sqlalchemy import Boolean, Column, ForeignKey, Integer, Numeric, String, UniqueConstraint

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

    __table_args__ = (
        UniqueConstraint("usuario_id", "nombre", name="uq_usuario_cuenta"),
    )
