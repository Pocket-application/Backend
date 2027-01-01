from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)

from database import Base


class TarjetaPlanCuotas(Base):
    __tablename__ = "tarjeta_planes_cuotas"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(
        String(9),
        ForeignKey("usuarios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    cuenta_id = Column(
        Integer,
        ForeignKey("cuentas.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    flujo_id = Column(
        Integer,
        ForeignKey("flujo.id", ondelete="SET NULL"),
        nullable=True,
    )
    numero_autorizacion = Column(String(32), nullable=True)
    descripcion = Column(Text, nullable=False)
    tipo_operacion = Column(String(16), nullable=False, default="compra")
    fecha_compra = Column(Date, nullable=False)
    valor_original = Column(Numeric(14, 2), nullable=False)
    num_cuotas = Column(Integer, nullable=False, default=1)
    cuota_actual = Column(Integer, nullable=False, default=0)
    cuota_capital = Column(Numeric(14, 2), nullable=False)
    saldo_pendiente = Column(Numeric(14, 2), nullable=False)
    tasa_mensual = Column(Numeric(8, 4), nullable=False, default=0)
    tasa_ea = Column(Numeric(8, 4), nullable=False, default=0)
    moneda_original = Column(String(8), nullable=True)
    valor_moneda_original = Column(Numeric(14, 2), nullable=True)
    activo = Column(Boolean, nullable=False, default=True)
    notas = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class TarjetaCorte(Base):
    __tablename__ = "tarjeta_cortes"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(
        String(9),
        ForeignKey("usuarios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    cuenta_id = Column(
        Integer,
        ForeignKey("cuentas.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    periodo_inicio = Column(Date, nullable=False)
    periodo_fin = Column(Date, nullable=False)
    fecha_limite_pago = Column(Date, nullable=False)
    pago_minimo_calculado = Column(Numeric(14, 2), nullable=False, default=0)
    pago_total_calculado = Column(Numeric(14, 2), nullable=False, default=0)
    pago_minimo_manual = Column(Numeric(14, 2), nullable=True)
    pago_total_manual = Column(Numeric(14, 2), nullable=True)
    intereses_corrientes = Column(Numeric(14, 2), nullable=True)
    intereses_mora = Column(Numeric(14, 2), nullable=False, default=0)
    otros_cargos = Column(Numeric(14, 2), nullable=True)
    saldo_anterior = Column(Numeric(14, 2), nullable=False, default=0)
    pagos_abonos = Column(Numeric(14, 2), nullable=False, default=0)
    estado = Column(String(20), nullable=False, default="proyectado")
    monto_pagado = Column(Numeric(14, 2), nullable=False, default=0)
    fecha_pago_real = Column(Date, nullable=True)
    origen = Column(String(24), nullable=False, default="manual")
    notas = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        UniqueConstraint("cuenta_id", "periodo_fin", name="uq_tarjeta_corte_periodo"),
    )


class TarjetaPagoVinculado(Base):
    __tablename__ = "tarjeta_pagos_vinculados"

    id = Column(Integer, primary_key=True)
    usuario_id = Column(
        String(9),
        ForeignKey("usuarios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    cuenta_id = Column(
        Integer,
        ForeignKey("cuentas.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    corte_id = Column(
        Integer,
        ForeignKey("tarjeta_cortes.id", ondelete="SET NULL"),
        nullable=True,
    )
    flujo_origen_id = Column(
        Integer,
        ForeignKey("flujo.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    flujo_abono_id = Column(
        Integer,
        ForeignKey("flujo.id", ondelete="SET NULL"),
        nullable=True,
    )
    plan_destino_id = Column(
        Integer,
        ForeignKey("tarjeta_planes_cuotas.id", ondelete="SET NULL"),
        nullable=True,
    )
    fecha = Column(Date, nullable=False)
    monto = Column(Numeric(14, 2), nullable=False)
    monto_a_minimo = Column(Numeric(14, 2), nullable=False, default=0)
    monto_a_capital = Column(Numeric(14, 2), nullable=False, default=0)
    notas = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
