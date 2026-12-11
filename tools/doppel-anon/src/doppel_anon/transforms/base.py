"""Base común de las transformaciones (especificación §7.3).

Las transformaciones trabajan con el texto que da COPY (str) o None (NULL).
Cada una:
- declara sus parámetros como un modelo de Pydantic (se validan al cargar la
  política, antes de tocar datos);
- tiene un *dominio*: el espacio de nombres del HMAC. Dos columnas con el mismo
  dominio transforman igual el mismo valor;
- normaliza el valor antes de sembrar (`key`), para que «612 345 678» y
  «+34612345678» den el mismo resultado; la salida conserva el formato de
  cada entrada.
"""

from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from doppel_anon.determinism import Seeder


class NoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Transform:
    name: ClassVar[str]
    Params: ClassVar[type[BaseModel]] = NoParams
    #: Puede usarse con unique: true (genera valores distintos al reintentar)
    supports_unique: ClassVar[bool] = False
    #: Necesita la clave de fila (p. ej. noise.numeric)
    uses_row_key: ClassVar[bool] = False
    #: Cachear valor → falso (§7.5); no compensa en texto libre ni con clave de fila
    cacheable: ClassVar[bool] = True
    CACHE_SIZE: ClassVar[int] = 600_000
    #: Identificador de alta entropía: su valor falso nunca puede ser un valor
    #: real (el DNI falso de una persona no puede ser el DNI real de otra)
    avoid_originals: ClassVar[bool] = False

    def __init__(self, params: BaseModel, domain: str, seeder: Seeder) -> None:
        self.params = params
        self.domain = domain
        self.seeder = seeder
        self._cache: dict[str, str | None] = {}

    def key(self, value: str) -> str:
        """Forma normalizada del valor con la que se siembra el HMAC."""
        return value

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        """Transforma un valor no nulo. `attempt` > 0 solo al resolver colisiones."""
        raise NotImplementedError

    def __call__(self, value: str | None, row_key: str | None = None) -> str | None:
        if value is None:
            return None
        if not self.cacheable or self.uses_row_key:
            return self.generate(value, 0, row_key)
        try:
            return self._cache[value]
        except KeyError:
            pass
        nuevo = self.generate(value, 0, row_key)
        if len(self._cache) >= self.CACHE_SIZE:
            self._cache.clear()  # más simple y casi igual de eficaz que un LRU aquí
        self._cache[value] = nuevo
        return nuevo

    def _rng_extra(self, attempt: int, row_key: str | None = None) -> tuple[str, ...]:
        extra: tuple[str, ...] = ()
        if row_key is not None:
            extra += (f"row={row_key}",)
        if attempt:
            extra += (f"try={attempt}",)
        return extra


def preservar_mayusculas(original: str, nuevo: str) -> str:
    """Aplica al valor nuevo el estilo de mayúsculas del original."""
    letras = [c for c in original if c.isalpha()]
    if letras and all(c.isupper() for c in letras):
        return nuevo.upper()
    if letras and all(c.islower() for c in letras):
        return nuevo.lower()
    return nuevo


def rellenar_plantilla(plantilla: str, digitos: str) -> str:
    """Sustituye en orden los dígitos de la plantilla por los nuevos.

    rellenar_plantilla("+34 612 34 56 78", "34698112233") → "+34 698 11 22 33"
    """
    it = iter(digitos)
    return "".join(next(it) if c.isdigit() else c for c in plantilla)
