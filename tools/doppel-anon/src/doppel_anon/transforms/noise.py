"""noise.numeric: ruido acotado y determinista sobre importes y cantidades."""

from decimal import Decimal, InvalidOperation
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from doppel_anon.transforms.base import Transform


class NoiseParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: Variación máxima en %, en ambos sentidos
    pct: float = Field(gt=0, le=100)


class NoiseNumeric(Transform):
    """Multiplica por (1 ± u·pct/100), u ∈ [-1, 1] determinista por valor y fila.
    Conserva el signo, el número de decimales y el 0."""

    name = "noise.numeric"
    Params: ClassVar[type[BaseModel]] = NoiseParams
    uses_row_key = True

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        assert isinstance(self.params, NoiseParams)
        try:
            numero = Decimal(value)
        except InvalidOperation as exc:
            raise ValueError(f"noise.numeric: «{value}» no es un número") from exc
        if numero == 0:
            return value
        rng = self.seeder.rng(self.domain, value, *self._rng_extra(attempt, row_key))
        factor = Decimal(1 + rng.uniform(-1, 1) * self.params.pct / 100)
        exponente = numero.as_tuple().exponent
        cuanto = Decimal(1).scaleb(exponente if isinstance(exponente, int) else 0)
        return str((numero * factor).quantize(cuanto))
