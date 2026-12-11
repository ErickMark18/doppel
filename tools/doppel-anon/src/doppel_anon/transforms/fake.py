"""Transformaciones fake.*: valores falsos realistas y con formato válido.

Los nombres salen de las listas es_ES de Faker, pero se eligen con un
random.Random sembrado por HMAC (no con el estado global de Faker): así el
resultado depende solo de (clave, dominio, valor).
"""

import re
import unicodedata
from functools import cache
from typing import ClassVar

from faker import Faker
from pydantic import BaseModel, ConfigDict, Field

from doppel_anon import spanish
from doppel_anon.determinism import FeistelPermutation
from doppel_anon.transforms.base import Transform, preservar_mayusculas, rellenar_plantilla

CONECTORES = {"de", "del", "la", "las", "los", "y", "i", "da", "do"}
DOMINIOS_EJEMPLO = ["example.com", "example.org", "example.net"]  # RFC 2606


@cache
def _listas() -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    proveedor = Faker("es_ES").provider("faker.providers.person")
    return (
        tuple(proveedor.first_names_female),
        tuple(proveedor.first_names_male),
        tuple(dict.fromkeys(proveedor.last_names)),
    )


@cache
def _conjuntos() -> tuple[frozenset[str], frozenset[str]]:
    mujeres, hombres, _ = _listas()
    return frozenset(n.casefold() for n in mujeres), frozenset(n.casefold() for n in hombres)


def _sin_tildes(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()


def _slug(texto: str) -> str:
    return "".join(c for c in _sin_tildes(texto).lower() if c.isalnum())


class _Nombre(Transform):
    def key(self, value: str) -> str:
        return " ".join(value.split()).casefold()


class FakeFirstName(_Nombre):
    """Conserva el número de palabras («María José» → «Lucía Elena») y el género
    cuando el nombre original está en las listas."""

    name = "fake.first_name"

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        mujeres, hombres, _ = _listas()
        rng = self.seeder.rng(self.domain, self.key(value), *self._rng_extra(attempt))
        palabras = value.split() or [value]
        primero = palabras[0].casefold()
        set_mujeres, set_hombres = _conjuntos()
        if primero in set_hombres:
            lista = hombres
        elif primero in set_mujeres:
            lista = mujeres
        else:
            lista = rng.choice((mujeres, hombres))
        nuevo = " ".join(rng.choice(lista).split()[0] for _ in palabras)
        return preservar_mayusculas(value, nuevo)


class FakeLastName(_Nombre):
    """Sustituye cada apellido y conserva los conectores («de», «y»…): un apellido
    compuesto de 100 caracteres sigue siendo largo."""

    name = "fake.last_name"

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        _, _, apellidos = _listas()
        rng = self.seeder.rng(self.domain, self.key(value), *self._rng_extra(attempt))
        palabras = value.split() or [value]
        nuevo = " ".join(
            p if p.casefold() in CONECTORES else rng.choice(apellidos) for p in palabras
        )
        return preservar_mayusculas(value, nuevo)


class FakeEmail(Transform):
    """nombre.apellido[NN][+tag]@example.{com,org,net}: nunca un dominio real."""

    name = "fake.email"
    supports_unique = True
    avoid_originals = True

    def key(self, value: str) -> str:
        return value.strip().casefold()

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        mujeres, hombres, apellidos = _listas()
        rng = self.seeder.rng(self.domain, self.key(value), *self._rng_extra(attempt))
        nombre = _slug(rng.choice(rng.choice((mujeres, hombres))).split()[0])
        apellido = _slug(rng.choice(apellidos))
        patron = rng.choice(
            [
                f"{nombre}.{apellido}",
                f"{nombre}{apellido}",
                f"{nombre[0]}{apellido}",
                f"{nombre}_{apellido}",
            ]
        )
        local = f"{patron}{rng.randrange(1, 10_000)}"
        if "+" in value.split("@")[0]:
            local += f"+{rng.randrange(16**4):04x}"
        return f"{local}@{rng.choice(DOMINIOS_EJEMPLO)}"


class FakeDni(Transform):
    """DNI/NIE válido. Para valores válidos usa una permutación de Feistel con
    clave: dos DNI distintos nunca dan el mismo DNI falso (unicidad garantizada
    sin coordinar nada) y un DNI sigue siendo DNI y un NIE sigue siendo NIE."""

    name = "fake.dni"
    supports_unique = True
    avoid_originals = True

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self._perm_dni = FeistelPermutation(self.seeder, f"{self.domain}:dni", 100_000_000)
        self._perm_nie = FeistelPermutation(self.seeder, f"{self.domain}:nie", 30_000_000)

    def key(self, value: str) -> str:
        return spanish.compact(value)

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        parsed = spanish.parse_dni(value)
        if parsed is None or attempt:
            # Valor inválido (o reintento): DNI válido pseudoaleatorio
            n = self.seeder.integer(self.domain, self.key(value), *self._rng_extra(attempt))
            nuevo = spanish.dni(n % 100_000_000)
        elif parsed[0] == "dni":
            nuevo = spanish.dni(self._perm_dni(parsed[1]))
        else:
            nuevo = spanish.nie(self._perm_nie(parsed[1]))
        if "-" in value:  # conserva el guion antes de la letra
            nuevo = f"{nuevo[:-1]}-{nuevo[-1]}"
        return nuevo


class FakePhoneEs(Transform):
    """Teléfono español: conserva el formato (espacios, prefijo +34) y el tipo
    (móvil 6/7 o fijo 8/9); cambia los otros 8 dígitos."""

    name = "fake.phone_es"
    supports_unique = True
    avoid_originals = True

    def key(self, value: str) -> str:
        return spanish.telefono_nacional(value) or re.sub(r"\D", "", value)

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        rng = self.seeder.rng(self.domain, self.key(value), *self._rng_extra(attempt))
        digitos = re.sub(r"\D", "", value)
        nacional = spanish.telefono_nacional(value)
        if nacional is None:
            return rellenar_plantilla(value, "".join(rng.choices("0123456789", k=len(digitos))))
        nuevo = nacional[0] + "".join(rng.choices("0123456789", k=8))
        return rellenar_plantilla(value, digitos[: len(digitos) - 9] + nuevo)


class FakeIbanEs(Transform):
    """IBAN español válido (CCC y dígitos IBAN); conserva los espacios."""

    name = "fake.iban_es"
    supports_unique = True
    avoid_originals = True

    def key(self, value: str) -> str:
        return spanish.compact(value)

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        nuevo = spanish.iban_es(
            self.seeder.rng(self.domain, self.key(value), *self._rng_extra(attempt))
        )
        hueco = [c for c in value if not c.isspace()]
        if len(hueco) != len(nuevo):
            return nuevo
        it = iter(nuevo)
        return "".join(c if c.isspace() else next(it) for c in value)


class FakeCard(Transform):
    """Número de tarjeta que cumple Luhn; conserva longitud, separadores y el
    primer dígito (la marca: 4 = Visa, 5 = Mastercard…)."""

    name = "fake.card"
    supports_unique = True
    avoid_originals = True

    def key(self, value: str) -> str:
        return re.sub(r"\D", "", value)

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        digitos = self.key(value)
        if len(digitos) < 2:
            return value
        rng = self.seeder.rng(self.domain, digitos, *self._rng_extra(attempt))
        base = digitos[0] + "".join(rng.choices("0123456789", k=len(digitos) - 2))
        return rellenar_plantilla(value, spanish.completar_luhn(base))


class DigitsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: Número de dígitos; por defecto, los mismos que el original
    n: int | None = Field(default=None, ge=1, le=64)


class FakeDigits(Transform):
    name = "fake.digits"
    Params: ClassVar[type[BaseModel]] = DigitsParams
    supports_unique = True

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        assert isinstance(self.params, DigitsParams)
        rng = self.seeder.rng(self.domain, self.key(value), *self._rng_extra(attempt))
        originales = re.sub(r"\D", "", value)
        if self.params.n is None and originales:
            return rellenar_plantilla(value, "".join(rng.choices("0123456789", k=len(originales))))
        return "".join(rng.choices("0123456789", k=self.params.n or len(value)))


class FakeStreet(Transform):
    """Dirección postal falsa con las listas es_ES de Faker («Calle de Lucía
    Navarro 12»). Generador propio: volver a sembrar Faker en cada fila era 10
    veces más lento."""

    name = "fake.street"

    def key(self, value: str) -> str:
        return " ".join(value.split()).casefold()

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        mujeres, hombres, apellidos = _listas()
        rng = self.seeder.rng(self.domain, self.key(value), *self._rng_extra(attempt))
        prefijo = rng.choice(_prefijos_calle())
        nombre = rng.choice(rng.choice((mujeres, hombres))).split()[0]
        de = "de " if rng.random() < 0.5 else ""
        numero = rng.choice((rng.randrange(1, 10), rng.randrange(1, 100), rng.randrange(1, 400)))
        extra = rng.choice(
            ("", "", "", f", {rng.randrange(1, 9)}º", f" Puerta {rng.randrange(1, 9)}")
        )
        return f"{prefijo} {de}{nombre} {rng.choice(apellidos)} {numero}{extra}"


@cache
def _prefijos_calle() -> tuple[str, ...]:
    return tuple(Faker("es_ES").provider("faker.providers.address").street_prefixes)
