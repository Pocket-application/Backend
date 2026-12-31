from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TipoCuenta = Literal[
    "efectivo",
    "banco",
    "billetera_digital",
    "tarjeta_credito",
    "prestamo",
    "ahorro",
    "inversion",
    "cdt",
    "cripto",
    "pension_cesantias",
    "bolsillo",
    "por_cobrar",
    "vales",
]


class CuentaBase(BaseModel):
    nombre: str = Field(min_length=1, max_length=120)
    tipo: TipoCuenta = "banco"
    cupo_credito: Decimal = Field(default=Decimal("0"), ge=0)
    color: str = "#10B981"
    icono: str = "wallet"
    institucion: str | None = None
    activa: bool = True


class CuentaCreate(CuentaBase):
    icono: str | None = Field(default=None, max_length=40)  # type: ignore[assignment]
    saldo_inicial: Decimal = Decimal("0")


class CuentaUpdate(BaseModel):
    nombre: str | None = Field(default=None, min_length=1, max_length=120)
    tipo: TipoCuenta | None = None
    cupo_credito: Decimal | None = Field(default=None, ge=0)
    color: str | None = None
    icono: str | None = None
    institucion: str | None = None
    activa: bool | None = None


class CuentaReconcileIn(BaseModel):
    saldo_real: Decimal
    descripcion: str | None = "Reajuste de saldo"


class CuentaOut(CuentaBase):
    id: int
    saldo: float = 0.0
    deuda: float = 0.0
    utilizacion_pct: float | None = None

    model_config = ConfigDict(from_attributes=True)


class CuentasResumenOut(BaseModel):
    cuentas: list[CuentaOut]
    activos: float
    pasivos: float
    patrimonio_neto: float
