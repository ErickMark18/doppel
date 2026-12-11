"""Determinismo con HMAC-SHA256 (especificación §7.5).

    semilla = HMAC-SHA256(clave, dominio ‖ 0x00 ‖ valor_normalizado [‖ 0x00 ‖ extra…])

- Mismo valor + mismo dominio + misma clave → mismo resultado, en cualquier
  tabla y en cualquier ejecución. Así se mantienen los joins por claves
  naturales (orders.customer_email = customers.email).
- Sin la clave no se puede recalcular el mapeo: un hash sin clave caería ante
  un ataque de diccionario (hashear todos los emails o DNI posibles).

Esto es SEUDONIMIZACIÓN en el sentido del RGPD, no anonimización plena: quien
tenga la clave y el origen puede rehacer la correspondencia.
"""

import hashlib
import hmac
import os
import random
from collections.abc import Callable, Iterable
from functools import lru_cache

MIN_KEY_BYTES = 16


class HmacKeyError(ValueError):
    """La clave HMAC falta o es demasiado corta."""


class Seeder:
    """Deriva semillas deterministas a partir de una clave secreta."""

    def __init__(self, key: bytes) -> None:
        if len(key) < MIN_KEY_BYTES:
            raise HmacKeyError(f"la clave HMAC debe tener al menos {MIN_KEY_BYTES} bytes")
        self._key = key
        self.digest = lru_cache(maxsize=200_000)(self._digest)

    @classmethod
    def from_env(cls, variable: str) -> Seeder:
        valor = os.environ.get(variable)
        if not valor:
            raise HmacKeyError(f"falta la clave HMAC en la variable de entorno {variable}")
        return cls(valor.encode())

    def _digest(self, domain: str, value: str, *extra: str) -> bytes:
        mensaje = "\x00".join((domain, value, *extra)).encode()
        return hmac.new(self._key, mensaje, hashlib.sha256).digest()

    def integer(self, domain: str, value: str, *extra: str, bits: int = 64) -> int:
        entero = int.from_bytes(self.digest(domain, value, *extra), "big")
        return entero >> (256 - bits)

    def rng(self, domain: str, value: str, *extra: str) -> random.Random:
        """Generador aleatorio sembrado: para elegir de listas, dígitos, etc."""
        return random.Random(self.integer(domain, value, *extra, bits=128))

    def keyed(self, domain: str) -> hmac.HMAC:
        """HMAC ya alimentado con el dominio, para copiarlo (sin caché): lo usa la
        permutación de Feistel, cuyas entradas casi nunca se repiten."""
        return hmac.new(self._key, f"{domain}\x00".encode(), hashlib.sha256)

    def hexdigest(self, domain: str, value: str, *extra: str) -> str:
        return self.digest(domain, value, *extra).hex()


class FeistelPermutation:
    """Permutación con clave de [0, n): cifrado que preserva el formato.

    Una red de Feistel equilibrada sobre 2·h bits es una biyección; con
    «cycle walking» (repetir mientras el resultado se salga de [0, n)) se
    obtiene una biyección de [0, n) en sí mismo. Sirve para seudonimizar DNI
    sin colisiones: dos DNI distintos nunca producen el mismo DNI falso.
    """

    ROUNDS = 8

    def __init__(self, seeder: Seeder, domain: str, n: int) -> None:
        if n < 2:
            raise ValueError("n debe ser al menos 2")
        bits = (n - 1).bit_length()
        bits += bits % 2
        self._half = bits // 2
        self._mask = (1 << self._half) - 1
        self._n = n
        self._base = seeder.keyed(f"feistel:{domain}:{n}")

    def _round(self, ronda: int, x: int) -> int:
        h = self._base.copy()
        h.update(f"{x}\x00{ronda}".encode())
        return int.from_bytes(h.digest()[:8], "big") & self._mask

    def _encrypt(self, x: int) -> int:
        izquierda, derecha = x >> self._half, x & self._mask
        for ronda in range(self.ROUNDS):
            izquierda, derecha = derecha, izquierda ^ self._round(ronda, derecha)
        return (izquierda << self._half) | derecha

    def __call__(self, x: int) -> int:
        if not 0 <= x < self._n:
            raise ValueError(f"{x} fuera de [0, {self._n})")
        x = self._encrypt(x)
        while x >= self._n:
            x = self._encrypt(x)
        return x


def resolve_unique(
    seeder: Seeder,
    domain: str,
    keys: Iterable[str],
    generate: Callable[[str, int], str | None],
) -> dict[str, int]:
    """Resuelve colisiones de una transformación que debe ser única.

    `generate(clave, intento)` es determinista. Si dos claves distintas producen
    el mismo valor falso, la primera en el orden de su HMAC (no en el orden de
    lectura) se lo queda y las demás reintentan con intento = 1, 2… Así el
    resultado no depende del orden de las filas ni del paralelismo.

    Las claves son los valores ORIGINALES tal cual (no normalizados): si dos
    originales que solo difieren en mayúsculas conviven en una columna UNIQUE,
    también tienen que dar valores falsos distintos.

    Devuelve solo las excepciones: {clave: intento} de las que colisionaron.
    """
    candidatos: dict[str | None, list[str]] = {}
    for clave in set(keys):
        candidatos.setdefault(generate(clave, 0), []).append(clave)
    usados = set(candidatos)
    excepciones: dict[str, int] = {}
    for grupo in candidatos.values():
        if len(grupo) < 2:
            continue
        grupo.sort(key=lambda c: seeder.digest(domain, c))
        for clave in grupo[1:]:
            intento = 1
            while (nuevo := generate(clave, intento)) in usados:
                intento += 1
            usados.add(nuevo)
            excepciones[clave] = intento
    return excepciones
