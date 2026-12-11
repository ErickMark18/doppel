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
from collections.abc import Callable, Iterable, Set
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
    *,
    unique: bool = True,
    avoid: Set[str] = frozenset(),
    norm: Callable[[str], str] = lambda v: v,
    outputs: dict[str, str | None] | None = None,
) -> dict[str, int]:
    """Resuelve las colisiones de una transformación antes de copiar los datos.

    `generate(original, intento)` es determinista. Se reintenta (intento = 1,
    2…) el valor falso de un original cuando:

    - `unique` y otro original produce el mismo valor falso: el primero en el
      orden de su HMAC (no en el orden de lectura) se lo queda. Así el
      resultado no depende del orden de las filas ni del paralelismo;
    - el valor falso coincide con un valor ORIGINAL (`avoid`): el DNI falso de
      una persona no puede ser el DNI real de otra. Lo detectó verify.

    Las comparaciones se hacen sobre `norm(valor)` (sin espacios, mayúsculas…).
    Las claves son los valores originales tal cual: si dos originales que solo
    difieren en mayúsculas conviven en una columna UNIQUE, también tienen que
    dar valores falsos distintos.

    Devuelve las excepciones {original: intento}. Si se pasa `outputs`, lo
    rellena con el valor falso definitivo de cada original (para la caché).
    """
    candidatos: dict[str | None, list[str]] = {}
    for clave in set(keys):
        falso = generate(clave, 0)
        candidatos.setdefault(None if falso is None else norm(falso), []).append(clave)
        if outputs is not None:
            outputs[clave] = falso
    usados = set(candidatos)
    excepciones: dict[str, int] = {}
    for falso_norm, grupo in candidatos.items():
        if falso_norm is not None and falso_norm in avoid:
            reintentar = grupo
        elif unique and len(grupo) > 1:
            grupo.sort(key=lambda c: seeder.digest(domain, c))
            reintentar = grupo[1:]
        else:
            continue
        for clave in reintentar:
            intento = 1
            while True:
                nuevo = generate(clave, intento)
                n = None if nuevo is None else norm(nuevo)
                if n not in avoid and not (unique and n in usados):
                    break
                intento += 1
            usados.add(n)
            excepciones[clave] = intento
            if outputs is not None:
                outputs[clave] = nuevo
    return excepciones
