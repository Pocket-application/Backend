from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.sql import func

from database import Base


class UsuarioPreferencia(Base):
    __tablename__ = "usuario_preferencias"

    usuario_id = Column(
        String(9),
        ForeignKey("usuarios.id", ondelete="CASCADE"),
        primary_key=True,
    )
    moneda = Column(String(8), nullable=False, default="COP")
    formato_numerico = Column(String(16), nullable=False, default="es-CO")
    dia_corte = Column(Integer, nullable=False, default=1)
    idioma = Column(String(8), nullable=False, default="es")
    zona_horaria = Column(String(64), nullable=False, default="America/Bogota")
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint("dia_corte BETWEEN 1 AND 31", name="ck_pref_dia_corte"),
    )
