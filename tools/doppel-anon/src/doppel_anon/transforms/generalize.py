"""generalize.*: reducen la precisión de los cuasi-identificadores (k-anonimato)."""

import re
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from doppel_anon.transforms.base import Transform

_FECHA = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(.*)$")
_HORA = re.compile(r"^([ T])\d{2}:\d{2}:\d{2}(?:\.\d+)?(.*)$")


class DateParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: Literal["month", "year"] = "month"


class GeneralizeDate(Transform):
    """1990-07-23 → 1990-07-01 (month) o 1990-01-01 (year). En marcas de tiempo,
    la hora pasa a 00:00:00 y se conserva la zona horaria."""

    name = "generalize.date"
    Params: ClassVar[type[BaseModel]] = DateParams

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        assert isinstance(self.params, DateParams)
        m = _FECHA.match(value)
        if not m:
            raise ValueError("generalize.date: el valor no es una fecha ISO (AAAA-MM-DD)")
        anio, mes, _, resto = m.groups()
        fecha = f"{anio}-{mes}-01" if self.params.to == "month" else f"{anio}-01-01"
        if h := _HORA.match(resto):
            return f"{fecha}{h.group(1)}00:00:00{h.group(2)}"
        return fecha + resto


class PostalCodeParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: Dígitos que se conservan; el resto pasa a 0 (28013 → 28000 con 3)
    digits: int = Field(default=3, ge=0, le=5)


class GeneralizePostalCode(Transform):
    name = "generalize.postal_code"
    Params: ClassVar[type[BaseModel]] = PostalCodeParams

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        assert isinstance(self.params, PostalCodeParams)
        vistos = 0
        salida = []
        for c in value:
            if c.isdigit():
                salida.append(c if vistos < self.params.digits else "0")
                vistos += 1
            else:
                salida.append(c)
        return "".join(salida)
