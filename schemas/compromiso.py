from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

FrecuenciaCompromiso = Literal["unico", "semanal", "quincenal", "mensual", "anual"]


class CompromisoCreate(BaseModel):
    titulo: str = Field(min_length=1, max_length=160)
    monto: Decimal = Field(gt=0)
    tipo_movimiento: Literal["Ingreso", "Egreso"] = "Egreso"
    cuenta_id: int
    categoria_id: int
    frecuencia: FrecuenciaCompromiso = "unico"
    fecha_inicio: date
    fecha_fin: date | None = None
    activo: bool = True
    completado: bool = False


class CompromisoOut(BaseModel):
    id: int
    titulo: str
    monto: float
    tipo_movimiento: str
    cuenta_id: int
    categoria_id: int
    frecuencia: str
    fecha_inicio: date
    fecha_fin: date | None = None
    activo: bool

    model_config = ConfigDict(from_attributes=True)


class OcurrenciaOut(BaseModel):
    compromiso_id: int
    titulo: str
    monto: float
    tipo_movimiento: str
    cuenta_id: int
    cuenta_nombre: str
    categoria_id: int
    categoria_nombre: str
    frecuencia: str
    fecha_programada: date
    fecha_fin: date | None = None
    estado: Literal["Pendiente", "Pagado", "Vencido"]
    completado: bool = False
    flujo_id: int | None = None


class MovimientoCalendarioOut(BaseModel):
    id: int
    fecha: date
    hora: str = "12:00"
    descripcion: str
    monto: float
    tipo_movimiento: Literal["Ingreso", "Egreso"]
    cuenta_id: int
    cuenta_nombre: str
    categoria_id: int
    categoria_nombre: str
    estado: Literal["Confirmado", "Pendiente"]
    completado: bool


class VencimientoTarjetaOut(BaseModel):
    cuenta_id: int
    cuenta_nombre: str
    ultimos_digitos: str | None = None
    periodo_fin: date
    fecha_limite_pago: date
    pago_minimo: float
    pago_total: float
    estado: str
    tiene_ajuste_manual: bool = False


class CalendarioMesOut(BaseModel):
    year: int
    month: int
    liquidez_actual: float
    ingresos_programados_pendientes: float
    egresos_programados_pendientes: float
    total_pagado: float
    liquidez_proyectada: float
    ocurrencias: list[OcurrenciaOut]
    movimientos: list[MovimientoCalendarioOut] = []
    vencimientos_tarjetas: list[VencimientoTarjetaOut] = []


class EjecutarCompromisoIn(BaseModel):
    fecha_programada: date
    fecha_pago: date | None = None
    monto: Decimal | None = Field(default=None, gt=0)
    cuenta_id: int | None = None


class EjecucionOut(BaseModel):
    id: int
    compromiso_id: int
    fecha_programada: date
    flujo_id: int | None = None
    estado: str = "Pagado"


class RevertirCompromisoIn(BaseModel):
    fecha_programada: date


class ReversionOut(BaseModel):
    compromiso_id: int
    fecha_programada: date
    completado: bool = False
    estado: str
