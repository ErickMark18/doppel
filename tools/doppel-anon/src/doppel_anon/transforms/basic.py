"""keep, null, constant y hash."""

from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from doppel_anon.transforms.base import Transform


class Keep(Transform):
    """Conserva el valor. Si el nombre de la columna parece PII, exige justificación."""

    name = "keep"
    cacheable = False

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        return value


class Null(Transform):
    """Sustituye por NULL. Falla en columnas NOT NULL (lo comprueba el pipeline)."""

    name = "null"

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        return None


class ConstantParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = "REDACTED"


class Constant(Transform):
    name = "constant"
    Params: ClassVar[type[BaseModel]] = ConstantParams

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        assert isinstance(self.params, ConstantParams)
        return self.params.value


class HashParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    length: int = Field(default=16, ge=8, le=64)


class Hash(Transform):
    """HMAC truncado en hexadecimal. Determinista, pero rompe el formato."""

    name = "hash"
    Params: ClassVar[type[BaseModel]] = HashParams
    supports_unique = True

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        assert isinstance(self.params, HashParams)
        h = self.seeder.hexdigest(self.domain, self.key(value), *self._rng_extra(attempt))
        return h[: self.params.length]
