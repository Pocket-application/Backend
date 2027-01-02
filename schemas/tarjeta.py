from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TipoOperacionTarjeta = Literal["compra", "avance"]
EstadoCorteTarjeta = Literal["proyectado", "facturado", "parcial", "pagado"]
OrigenCorteTarjeta = Literal["calculado", "manual", "extracto_pdf"]
ModoPagoTarjeta = Literal["minimo", "total", "personalizado"]
TipoTasaTarjeta = Literal[
    "compra_una_cuota",
    "compra_cuotas",
    "compra_internacional",
    "avances",
    "impuestos",
    "mora",
    "otra",
]


class TasaInteresTarjeta(BaseModel):
    tipo: TipoTasaTarjeta = "otra"
    etiqueta: str = Field(min_length=1, max_length=80)
    tasa_mensual: float = Field(ge=0, le=100)
    tasa_ea: float = Field(ge=0, le=1000)


class TarjetaConfigUpdate(BaseModel):
    cupo_credito: Decimal | None = Field(default=None, ge=0)
    dia_corte: int | None = Field(default=None, ge=1, le=31)
    dia_pago: int | None = Field(default=None, ge=1, le=31)
    tasa_mensual_default: Decimal | None = Field(default=None, ge=0, le=100)
    tasa_ea_default: Decimal | None = Field(default=None, ge=0, le=1000)
    cuota_manejo_mensual: Decimal | None = Field(default=None, ge=0)
    comision_avance_default: Decimal | None = Field(default=None, ge=0)
    ultimos_digitos: str | None = Field(default=None, max_length=4)
    tasas_interes: list[TasaInteresTarjeta] | None = None


class PlanCuotasCreate(BaseModel):
    descripcion: str = Field(min_length=1, max_length=240)
    tipo_operacion: TipoOperacionTarjeta = "compra"
    fecha_compra: date
    valor_original: Decimal = Field(gt=0)
    num_cuotas: int = Field(default=1, ge=1, le=120)
    cuota_actual: int = Field(default=0, ge=0, le=120)
    cuota_capital: Decimal | None = Field(default=None, ge=0)
    saldo_pendiente: Decimal | None = Field(default=None, ge=0)
    tasa_mensual: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    tasa_ea: Decimal | None = Field(default=None, ge=0, le=1000)
    numero_autorizacion: str | None = Field(default=None, max_length=32)
    moneda_original: str | None = Field(default=None, max_length=8)
    valor_moneda_original: Decimal | None = Field(default=None, ge=0)
    notas: str | None = None
    flujo_id: int | None = None


class PlanCuotasUpdate(BaseModel):
    descripcion: str | None = Field(default=None, min_length=1, max_length=240)
    tipo_operacion: TipoOperacionTarjeta | None = None
    fecha_compra: date | None = None
    valor_original: Decimal | None = Field(default=None, gt=0)
    num_cuotas: int | None = Field(default=None, ge=1, le=120)
    cuota_actual: int | None = Field(default=None, ge=0, le=120)
    cuota_capital: Decimal | None = Field(default=None, ge=0)
    saldo_pendiente: Decimal | None = Field(default=None, ge=0)
    tasa_mensual: Decimal | None = Field(default=None, ge=0, le=100)
    tasa_ea: Decimal | None = Field(default=None, ge=0, le=1000)
    numero_autorizacion: str | None = Field(default=None, max_length=32)
    moneda_original: str | None = Field(default=None, max_length=8)
    valor_moneda_original: Decimal | None = Field(default=None, ge=0)
    activo: bool | None = None
    notas: str | None = None


class PlanCuotasOut(BaseModel):
    id: int
    cuenta_id: int
    flujo_id: int | None = None
    numero_autorizacion: str | None = None
    descripcion: str
    tipo_operacion: TipoOperacionTarjeta
    fecha_compra: date
    valor_original: float
    num_cuotas: int
    cuota_actual: int
    cuota_capital: float
    saldo_pendiente: float
    tasa_mensual: float
    tasa_ea: float
    moneda_original: str | None = None
    valor_moneda_original: float | None = None
    activo: bool
    notas: str | None = None

    model_config = ConfigDict(from_attributes=True)


class CorteTarjetaUpsert(BaseModel):
    periodo_fin: date
    periodo_inicio: date | None = None
    fecha_limite_pago: date | None = None
    pago_minimo_manual: Decimal | None = Field(default=None, ge=0)
    pago_total_manual: Decimal | None = Field(default=None, ge=0)
    intereses_corrientes: Decimal | None = Field(default=None, ge=0)
    intereses_mora: Decimal | None = Field(default=None, ge=0)
    otros_cargos: Decimal | None = Field(default=None, ge=0)
    saldo_anterior: Decimal | None = Field(default=None, ge=0)
    pagos_abonos: Decimal | None = Field(default=None, ge=0)
    estado: EstadoCorteTarjeta | None = None
    notas: str | None = None
    limpiar_ajustes_manuales: bool = False


class CorteTarjetaOut(BaseModel):
    id: int
    cuenta_id: int
    periodo_inicio: date
    periodo_fin: date
    fecha_limite_pago: date
    pago_minimo_calculado: float
    pago_total_calculado: float
    pago_minimo_manual: float | None = None
    pago_total_manual: float | None = None
    pago_minimo_efectivo: float
    pago_total_efectivo: float
    intereses_corrientes: float | None = None
    intereses_mora: float
    otros_cargos: float | None = None
    saldo_anterior: float
    pagos_abonos: float
    estado: EstadoCorteTarjeta
    monto_pagado: float
    fecha_pago_real: date | None = None
    origen: OrigenCorteTarjeta
    tiene_ajuste_manual: bool = False
    notas: str | None = None


class ProyeccionCicloOut(BaseModel):
    indice: int
    corte_id: int | None = None
    periodo_inicio: date
    periodo_fin: date
    fecha_limite_pago: date
    capital_cuotas: float
    intereses_corrientes: float
    intereses_mora: float = 0.0
    otros_cargos: float
    cuota_manejo: float
    comisiones_avances: float
    pago_minimo_calculado: float
    pago_total_calculado: float
    pago_minimo_efectivo: float
    pago_total_efectivo: float
    saldo_inicial: float
    saldo_final: float
    estado: EstadoCorteTarjeta
    tiene_ajuste_manual: bool = False
    origen: OrigenCorteTarjeta = "calculado"
    cuotas_finalizan: list[str] = []
    notas: str | None = None


class TarjetaResumenOut(BaseModel):
    cuenta_id: int
    nombre: str
    institucion: str | None = None
    ultimos_digitos: str | None = None
    color: str
    icono: str
    cupo_credito: float
    deuda_contable: float
    deuda_planes: float
    disponible: float
    utilizacion_pct: float | None = None
    dia_corte: int | None = None
    dia_pago: int | None = None
    tasa_mensual_default: float
    tasa_ea_default: float
    cuota_manejo_mensual: float
    comision_avance_default: float
    planes_activos: int
    proximo_periodo_fin: date | None = None
    proxima_fecha_pago: date | None = None
    pago_minimo_estimado: float = 0.0
    pago_total_estimado: float = 0.0
    tiene_ajuste_manual: bool = False
    tasas_interes: list[TasaInteresTarjeta] = []


class FlujoCandidatoTarjetaOut(BaseModel):
    id: int
    fecha: date
    descripcion: str
    monto: float
    cuenta_id: int
    cuenta_nombre: str
    categoria_nombre: str
    coincidencia_sugerida: bool = False


class VincularFlujoTarjetaIn(BaseModel):
    flujo_id: int
    periodo_fin: date | None = None
    plan_destino_id: int | None = None
    convertir_a_transferencia: bool = False
    notas: str | None = None


class PagoVinculadoOut(BaseModel):
    id: int
    cuenta_id: int
    corte_id: int | None = None
    flujo_origen_id: int
    flujo_abono_id: int | None = None
    plan_destino_id: int | None = None
    fecha: date
    monto: float
    monto_a_minimo: float
    monto_a_capital: float
    descripcion_origen: str = ""
    cuenta_origen_nombre: str = ""
    notas: str | None = None


class TarjetaDetalleOut(BaseModel):
    tarjeta: TarjetaResumenOut
    planes: list[PlanCuotasOut]
    cortes: list[CorteTarjetaOut]
    proyeccion: list[ProyeccionCicloOut]
    fecha_libre_deuda: date | None = None
    intereses_totales_proyectados: float = 0.0
    pagos_vinculados: list[PagoVinculadoOut] = []


class SimulacionIn(BaseModel):
    abono_extra_mensual: Decimal = Field(default=Decimal("0"), ge=0)
    pago_fijo_mensual: Decimal | None = Field(default=None, gt=0)
    max_meses: int = Field(default=60, ge=1, le=120)


class SimulacionCicloOut(BaseModel):
    indice: int
    periodo_fin: date
    fecha_limite_pago: date
    pago_base: float
    saldo_base: float
    pago_simulado: float
    saldo_simulado: float
    intereses_base: float
    intereses_simulado: float


class SimulacionOut(BaseModel):
    meses_base: int
    meses_simulado: int
    meses_ahorrados: int
    intereses_base: float
    intereses_simulado: float
    ahorro_intereses: float
    fecha_libre_base: date | None = None
    fecha_libre_simulada: date | None = None
    ciclos: list[SimulacionCicloOut]


class RegistrarPagoTarjetaIn(BaseModel):
    modo: ModoPagoTarjeta = "minimo"
    monto: Decimal | None = Field(default=None, gt=0)
    fecha: date
    periodo_fin: date | None = None
    cuenta_origen_id: int | None = None
    plan_destino_id: int | None = None
    descripcion: str | None = Field(default=None, max_length=240)


class RegistrarPagoTarjetaOut(BaseModel):
    monto_pagado: float
    fecha: date
    modo: ModoPagoTarjeta
    transferencia_id: int | None = None
    deuda_planes_restante: float
    corte_estado: EstadoCorteTarjeta
    planes_cerrados: int


class ExtractoPreviewItem(BaseModel):
    numero_autorizacion: str | None = None
    fecha_compra: date
    descripcion: str
    tipo_operacion: TipoOperacionTarjeta = "compra"
    valor_original: float
    cuota_actual: int
    num_cuotas: int
    cuota_capital: float
    tasa_mensual: float
    tasa_ea: float
    saldo_pendiente: float
    moneda_original: str | None = None
    valor_moneda_original: float | None = None
    incluir: bool = True
    es_cargo_resumen: bool = False


class ExtractoPreviewOut(BaseModel):
    entidad: str = "Bancolombia"
    ultimos_digitos: str | None = None
    moneda_principal: str = "COP"
    cupo_total: float | None = None
    deuda_corte: float | None = None
    disponible: float | None = None
    periodo_inicio: date | None = None
    periodo_fin: date | None = None
    fecha_limite_pago: date | None = None
    pago_total: float | None = None
    pago_minimo: float | None = None
    saldo_anterior: float = 0.0
    compras_mes: float = 0.0
    intereses_corrientes: float = 0.0
    intereses_mora: float = 0.0
    avances: float = 0.0
    otros_cargos: float = 0.0
    pagos_abonos: float = 0.0
    cuota_manejo_detectada: float = 0.0
    tasa_mensual_default: float = 0.0
    tasa_ea_default: float = 0.0
    tasas_interes: list[TasaInteresTarjeta] = []
    movimientos: list[ExtractoPreviewItem] = []
    advertencias: list[str] = []


class ExtractoConfirmIn(BaseModel):
    entidad: str | None = Field(default=None, max_length=80)
    ultimos_digitos: str | None = Field(default=None, max_length=4)
    cupo_total: Decimal | None = Field(default=None, ge=0)
    periodo_inicio: date | None = None
    periodo_fin: date
    fecha_limite_pago: date
    pago_total: Decimal = Field(ge=0)
    pago_minimo: Decimal = Field(ge=0)
    saldo_anterior: Decimal = Field(default=Decimal("0"), ge=0)
    intereses_corrientes: Decimal = Field(default=Decimal("0"), ge=0)
    intereses_mora: Decimal = Field(default=Decimal("0"), ge=0)
    otros_cargos: Decimal = Field(default=Decimal("0"), ge=0)
    pagos_abonos: Decimal = Field(default=Decimal("0"), ge=0)
    cuota_manejo_mensual: Decimal | None = Field(default=None, ge=0)
    tasa_mensual_default: Decimal | None = Field(default=None, ge=0, le=100)
    tasa_ea_default: Decimal | None = Field(default=None, ge=0, le=1000)
    tasas_interes: list[TasaInteresTarjeta] = []
    actualizar_config_tarjeta: bool = True
    reconciliar_saldos: bool = True
    usar_montos_extracto_como_manual: bool = False
    crear_flujos_faltantes: bool = False
    movimientos: list[ExtractoPreviewItem] = []
    notas: str | None = None


class ExtractoConfirmOut(BaseModel):
    corte_id: int
    planes_creados: int
    planes_actualizados: int
    planes_cerrados: int
    flujos_creados: int = 0
    config_actualizada: bool


class SugerirInteresIn(BaseModel):
    descripcion: str = Field(min_length=1, max_length=240)
    num_cuotas: int = Field(default=1, ge=1, le=120)
    tipo_operacion: TipoOperacionTarjeta = "compra"
    monto: Decimal | None = Field(default=None, gt=0)
    idioma: Literal["es", "en"] = "es"


class SugerirInteresOut(BaseModel):
    tasa_mensual_sugerida: float
    tasa_ea_sugerida: float
    sin_interes: bool
    cuotas_sugeridas: int | None = None
    categoria_tasa: str
    plataforma_detectada: str | None = None
    es_plataforma_online: bool = False
    confianza: Literal["alta", "media", "baja"]
    explicacion: str
    advertencia: str | None = None
    origen: Literal["antigravity_bridge", "gemini", "reglas"]


class RegistrarCompraTarjetaIn(BaseModel):
    descripcion: str = Field(min_length=1, max_length=240)
    monto: Decimal = Field(gt=0)
    fecha: date
    num_cuotas: int = Field(default=1, ge=1, le=120)
    tipo_operacion: TipoOperacionTarjeta = "compra"
    tasa_mensual: Decimal | None = Field(default=None, ge=0, le=100)
    tasa_ea: Decimal | None = Field(default=None, ge=0, le=1000)
    sin_interes: bool = False
    categoria_id: int | None = None
    tipo_egreso: Literal["Fijo", "Variable"] = "Variable"
    registrar_en_flujo: bool = True
    moneda_original: str | None = Field(default=None, max_length=8)
    valor_moneda_original: Decimal | None = Field(default=None, ge=0)
    notas: str | None = Field(default=None, max_length=500)


class RegistrarCompraTarjetaOut(BaseModel):
    flujo_id: int | None = None
    plan: PlanCuotasOut
    cuota_mensual_estimada: float
    interes_primer_mes_estimado: float
