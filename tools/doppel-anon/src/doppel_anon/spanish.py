"""Identificadores españoles: validación y generación con dígitos de control.

Los valores falsos tienen que pasar la misma validación que los reales (tarea
4.6): si no, la app rechazaría los datos anonimizados y las pruebas en los
previews no servirían.
"""

import random
import re

LETRAS_DNI = "TRWAGMYFPDXBNJZSQVHLCKE"
ENTIDADES = ["0049", "0075", "0081", "0128", "0182", "2038", "2080", "2100", "1465", "0487"]

_DNI = re.compile(r"^(\d{8})([A-Z])$")
_NIE = re.compile(r"^([XYZ])(\d{7})([A-Z])$")


def compact(valor: str) -> str:
    """Quita espacios, guiones y puntos y pasa a mayúsculas."""
    return re.sub(r"[\s.\-]", "", valor).upper()


def letra_dni(numero: int) -> str:
    return LETRAS_DNI[numero % 23]


def dni(numero: int) -> str:
    return f"{numero:08d}{letra_dni(numero)}"


def nie(indice: int) -> str:
    """NIE a partir de un índice en [0, 3·10⁷): X/Y/Z + 7 dígitos + letra."""
    prefijo, numero = "XYZ"[indice // 10_000_000], indice % 10_000_000
    return f"{prefijo}{numero:07d}{letra_dni(indice)}"


def parse_dni(valor: str) -> tuple[str, int] | None:
    """('dni', número) o ('nie', índice) si el valor es un DNI/NIE válido."""
    v = compact(valor)
    if m := _DNI.match(v):
        n = int(m.group(1))
        return ("dni", n) if letra_dni(n) == m.group(2) else None
    if m := _NIE.match(v):
        indice = "XYZ".index(m.group(1)) * 10_000_000 + int(m.group(2))
        return ("nie", indice) if letra_dni(indice) == m.group(3) else None
    return None


def dni_valido(valor: str) -> bool:
    return parse_dni(valor) is not None


def _dc_ccc(cifras: str) -> int:
    pesos = [1, 2, 4, 8, 5, 10, 9, 7, 3, 6]
    resto = 11 - sum(int(c) * p for c, p in zip(cifras, pesos, strict=True)) % 11
    return {10: 1, 11: 0}.get(resto, resto)


def iban_es(rng: random.Random) -> str:
    """IBAN español de 24 caracteres con CCC y dígitos IBAN correctos."""
    entidad_oficina = rng.choice(ENTIDADES) + f"{rng.randrange(10_000):04d}"
    cuenta = f"{rng.randrange(10**10):010d}"
    bban = f"{entidad_oficina}{_dc_ccc('00' + entidad_oficina)}{_dc_ccc(cuenta)}{cuenta}"
    return f"ES{98 - int(bban + '142800') % 97:02d}{bban}"


def iban_valido(valor: str) -> bool:
    v = compact(valor)
    if not re.fullmatch(r"ES\d{22}", v):
        return False
    return int("".join(str(int(c, 36)) for c in v[4:] + v[:4])) % 97 == 1


def luhn_valido(digitos: str) -> bool:
    if not digitos.isdigit():
        return False
    total = 0
    for i, c in enumerate(reversed(digitos)):
        n = int(c) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def completar_luhn(base: str) -> str:
    """Añade el dígito de control de Luhn."""
    for control in "0123456789":
        if luhn_valido(base + control):
            return base + control
    raise AssertionError("inalcanzable")


def telefono_nacional(valor: str) -> str | None:
    """Los 9 dígitos nacionales de un teléfono español, o None si no lo es."""
    digitos = re.sub(r"\D", "", valor)
    if len(digitos) == 11 and digitos.startswith("34"):
        digitos = digitos[2:]
    elif len(digitos) == 13 and digitos.startswith("0034"):
        digitos = digitos[4:]
    if len(digitos) == 9 and digitos[0] in "6789":
        return digitos
    return None
