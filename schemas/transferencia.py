from datetime import datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class TransferenciaBase(BaseModel):
    created_at: datetime | None = None
    cuenta_origen_id: int
    cuenta_destino_id: int
    monto: Decimal = Field(gt=0)
    comision: Decimal = Field(default=Decimal("0"), ge=0)
    descripcion: Optional[str] = None


class TransferenciaCreate(TransferenciaBase):
    pass


class TransferenciaUpdate(BaseModel):
    cuenta_origen_id: Optional[int] = None
    cuenta_destino_id: Optional[int] = None
    monto: Optional[Decimal] = Field(default=None, gt=0)
    comision: Optional[Decimal] = Field(default=None, ge=0)
    descripcion: Optional[str] = None


class TransferenciaOut(TransferenciaBase):
    id: int
    cuenta_origen_id: int
    cuenta_destino_id: int
    monto: float  # type: ignore[assignment]
    comision: float = 0.0  # type: ignore[assignment]
    estado: str

    model_config = ConfigDict(from_attributes=True)
