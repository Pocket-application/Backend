from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CategoriaBase(BaseModel):
    nombre: str = Field(min_length=1, max_length=120)
    tipo_movimiento: Literal["Ingreso", "Egreso"]
    parent_id: int | None = None
    presupuesto_mensual: Decimal = Field(default=Decimal("0"), ge=0)
    color: str = "#10B981"
    icono: str = "tag"


class CategoriaCreate(CategoriaBase):
    icono: str | None = Field(default=None, max_length=40)  # type: ignore[assignment]


class CategoriaUpdate(BaseModel):
    nombre: str | None = Field(default=None, min_length=1, max_length=120)
    tipo_movimiento: Literal["Ingreso", "Egreso"] | None = None
    parent_id: int | None = None
    presupuesto_mensual: Decimal | None = Field(default=None, ge=0)
    color: str | None = None
    icono: str | None = None


class CategoriaOut(CategoriaBase):
    id: int
    presupuesto_mensual: float = 0.0  # type: ignore[assignment]
    gastado_periodo: float = 0.0
    porcentaje_presupuesto: float | None = None
    movimientos_count: int = 0

    model_config = ConfigDict(from_attributes=True)
