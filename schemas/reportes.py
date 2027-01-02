from datetime import date
from typing import Literal

from pydantic import BaseModel


class DashboardKpis(BaseModel):
    patrimonio_neto: float
    ingresos: float
    egresos: float
    balance_neto: float
    tasa_ahorro: float | None = None


class SerieFlujoItem(BaseModel):
    label: str
    ingresos: float
    egresos: float
    neto: float


class CategoriaBreakdownItem(BaseModel):
    categoria_id: int
    categoria: str
    color: str
    monto: float
    porcentaje: float


class ProximoPagoItem(BaseModel):
    compromiso_id: int
    titulo: str
    monto: float
    tipo_movimiento: str
    fecha_programada: str


class MovimientoRecienteItem(BaseModel):
    id: int
    fecha: str
    hora: str = "12:00"
    descripcion: str | None = None
    categoria_id: int
    categoria_nombre: str
    cuenta_nombre: str
    tipo_movimiento: str
    monto: float


class DashboardOut(BaseModel):
    range: str
    fecha_inicio: str | None = None
    fecha_fin: str | None = None
    kpis: DashboardKpis
    flujo_caja: list[SerieFlujoItem]
    desglose_categorias: list[CategoriaBreakdownItem]
    proximos_pagos: list[ProximoPagoItem]
    ultimos_movimientos: list[MovimientoRecienteItem]


class EvolucionPatrimonioItem(BaseModel):
    fecha: str
    patrimonio: float


class RitmoGastoOut(BaseModel):
    gasto_diario_promedio: float
    proyeccion_mensual: float
    dias_transcurridos: int


class ComparativaPeriodoOut(BaseModel):
    ingresos_anterior: float
    egresos_anterior: float
    balance_anterior: float
    variacion_ingresos_pct: float | None = None
    variacion_egresos_pct: float | None = None
    variacion_balance_pct: float | None = None


class FijoVariableItem(BaseModel):
    tipo: Literal["Fijo", "Variable"]
    monto: float
    porcentaje: float
    cantidad: int


class DiaSemanaItem(BaseModel):
    dia_index: int
    monto: float
    cantidad: int


class CuentaFlujoResumenItem(BaseModel):
    cuenta_id: int
    cuenta: str
    color: str
    ingresos: float
    egresos: float
    neto: float


class TopGastoItem(BaseModel):
    id: int
    fecha: str
    descripcion: str
    categoria: str
    color: str
    cuenta: str
    monto: float


class ReportesResumenOut(BaseModel):
    ingresos: float
    egresos: float
    balance_neto: float
    tasa_ahorro: float | None = None
    flujo_caja: list[SerieFlujoItem]
    evolucion_patrimonio: list[EvolucionPatrimonioItem]
    por_categoria: list[CategoriaBreakdownItem]
    ritmo_gasto: RitmoGastoOut
    comparativa_anterior: ComparativaPeriodoOut | None = None
    fijos_vs_variables: list[FijoVariableItem] = []
    por_dia_semana: list[DiaSemanaItem] = []
    por_cuenta: list[CuentaFlujoResumenItem] = []
    top_gastos: list[TopGastoItem] = []


SeccionReporte = Literal[
    "kpis",
    "flujo_caja",
    "evolucion_patrimonio",
    "por_categoria",
    "fijos_vs_variables",
    "por_dia_semana",
    "por_cuenta",
    "top_gastos",
]


class AnalizarSeccionReportesIn(BaseModel):
    seccion: SeccionReporte
    fecha_inicio: date
    fecha_fin: date
    tipo_movimiento: str | None = None
    cuenta_id: int | None = None
    categoria_id: int | None = None
    idioma: Literal["es", "en"] = "es"
    forzar_regeneracion: bool = False


class AnalizarSeccionReportesOut(BaseModel):
    seccion: SeccionReporte
    titulo: str
    explicacion: str
    puntos_clave: list[str]
    recomendaciones: list[str]
    origen: Literal["antigravity_bridge", "gemini", "reglas"]
    en_cache: bool = False
