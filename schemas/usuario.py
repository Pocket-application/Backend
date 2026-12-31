from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from core.timezone import is_valid_timezone


class UsuarioCreate(BaseModel):
    nombre: str
    apellido: str
    correo: EmailStr
    password: str = Field(min_length=8)
    telefono: str | None = Field(
        default=None,
        pattern=r"^\d{10}$",
        description="Número de teléfono de 10 dígitos",
    )


class UsuarioOut(BaseModel):
    nombre: str
    apellido: str
    correo: EmailStr
    telefono: str | None = None

    model_config = ConfigDict(from_attributes=True)


class UsuarioUpdateNombre(BaseModel):
    nombre: str
    apellido: str


class UsuarioUpdateCorreo(BaseModel):
    correo: EmailStr


class UsuarioUpdateTelefono(BaseModel):
    telefono: str


class UsuarioUpdatePassword(BaseModel):
    password_actual: str
    password_nueva: str = Field(min_length=8)


class PreferenciasOut(BaseModel):
    moneda: Literal["COP", "USD", "EUR"] = "COP"
    formato_numerico: Literal["es-CO", "en-US"] = "es-CO"
    dia_corte: int = Field(default=1, ge=1, le=31)
    idioma: Literal["es", "en"] = "es"
    zona_horaria: str = "America/Bogota"
    zona_horaria_guardada: bool = False

    model_config = ConfigDict(from_attributes=True)


class PreferenciasUpdate(BaseModel):
    moneda: Literal["COP", "USD", "EUR"] | None = None
    formato_numerico: Literal["es-CO", "en-US"] | None = None
    dia_corte: int | None = Field(default=None, ge=1, le=31)
    idioma: Literal["es", "en"] | None = None
    zona_horaria: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("zona_horaria")
    @classmethod
    def validar_zona_horaria(cls, v: str | None):
        if v is None:
            return v
        cleaned = v.strip()
        if not is_valid_timezone(cleaned):
            raise ValueError("Zona horaria IANA inválida")
        return cleaned
