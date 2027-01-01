from datetime import date, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _parse_optional_time(v):
    if v is None or v == "":
        return None
    if isinstance(v, time):
        return time(v.hour, v.minute)
    if isinstance(v, str):
        parts = v.strip().split(":")
        if len(parts) >= 2:
            return time(int(parts[0]), int(parts[1]))
    return v


class FlujoBase(BaseModel):
    fecha: date
    descripcion: str | None = None
    categoria_id: int
    cuenta_id: int
    tipo_movimiento: Literal["Ingreso", "Egreso"]
    tipo_egreso: Literal["Fijo", "Variable"] | None = None
    estado: Literal["Pendiente", "Confirmado"] = "Confirmado"
    monto: float = Field(ge=0)

    @field_validator("tipo_egreso", mode="before")
    @classmethod
    def normalizar_vacio(cls, v):
        if v == "":
            return None
        return v

    @field_validator("tipo_egreso")
    @classmethod
    def validar_tipo_egreso(cls, v, info):
        tipo_mov = info.data.get("tipo_movimiento")
        if tipo_mov == "Egreso" and v is None:
            raise ValueError("tipo_egreso es obligatorio cuando tipo_movimiento es Egreso")
        if tipo_mov == "Ingreso" and v is not None:
            raise ValueError("tipo_egreso debe ser null cuando tipo_movimiento es Ingreso")
        return v


class FlujoCreate(FlujoBase):
    hora: time | None = None
    num_cuotas: int | None = Field(default=None, ge=1, le=120)
    tasa_mensual: float | None = Field(default=None, ge=0, le=100)
    sin_interes: bool = False
    tipo_operacion_tarjeta: Literal["compra", "avance"] = "compra"

    @field_validator("hora", mode="before")
    @classmethod
    def normalizar_hora(cls, v):
        return _parse_optional_time(v)


class FlujoUpdate(BaseModel):
    fecha: date | None = None
    hora: time | None = None
    descripcion: str | None = None
    categoria_id: int | None = None
    cuenta_id: int | None = None
    estado: Literal["Pendiente", "Confirmado"] | None = None
    monto: float | None = Field(default=None, ge=0)
    tipo_egreso: Literal["Fijo", "Variable"] | None = None

    @field_validator("hora", mode="before")
    @classmethod
    def normalizar_hora(cls, v):
        return _parse_optional_time(v)

    @field_validator("tipo_egreso", mode="before")
    @classmethod
    def normalizar_vacio(cls, v):
        if v == "":
            return None
        return v


class FlujoBatchDeleteIn(BaseModel):
    ids: list[int] = Field(min_length=1)


class FlujoBatchUpdateIn(BaseModel):
    ids: list[int] = Field(min_length=1)
    estado: Literal["Pendiente", "Confirmado"] | None = None
    categoria_id: int | None = None


class FlujoOut(FlujoBase):
    id: int
    hora: str = "12:00"
    transferencia_id: int | None = None

    @field_validator("hora", mode="before")
    @classmethod
    def formatear_hora(cls, v):
        if v is None:
            return "12:00"
        if isinstance(v, time):
            return v.strftime("%H:%M")
        raw = str(v).strip()
        parts = raw.split(":")
        if len(parts) >= 2:
            return f"{int(parts[0]):02d}:{int(parts[1]):02d}"
        return "12:00"

    model_config = ConfigDict(from_attributes=True)


class FlujoPaginatedOut(BaseModel):
    items: list[FlujoOut]
    total: int
    page: int
    page_size: int
    total_pages: int
    total_ingresos: float
    total_egresos: float
    balance_neto: float
