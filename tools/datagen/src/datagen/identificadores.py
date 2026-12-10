"""Generadores de identificadores españoles VÁLIDOS (con sus dígitos de control).

Son ficticios pero pasan la validación de la app: así se puede comprobar que,
tras anonimizar, los valores nuevos siguen siendo válidos (F4, tarea 4.6).
"""

import random

LETRAS_DNI = "TRWAGMYFPDXBNJZSQVHLCKE"

# Códigos de entidad de bancos españoles habituales (públicos)
ENTIDADES = ["0049", "0075", "0081", "0128", "0182", "2038", "2080", "2100", "1465", "0487"]


def letra_dni(numero: int) -> str:
    return LETRAS_DNI[numero % 23]


def dni(numero: int) -> str:
    """DNI a partir de un número de 0 a 99.999.999."""
    return f"{numero:08d}{letra_dni(numero)}"


def nie(prefijo: str, numero: int) -> str:
    """NIE: X/Y/Z + 7 dígitos + letra (la X/Y/Z cuenta como 0/1/2 al calcularla)."""
    valor = "XYZ".index(prefijo) * 10_000_000 + numero
    return f"{prefijo}{numero:07d}{letra_dni(valor)}"


def _digitos_control_ccc(entidad_oficina: str, cuenta: str) -> str:
    """Dígitos de control del antiguo CCC español (los que van dentro del IBAN)."""
    pesos = [1, 2, 4, 8, 5, 10, 9, 7, 3, 6]

    def dc(cifras: str) -> int:
        resto = 11 - sum(int(c) * p for c, p in zip(cifras, pesos, strict=True)) % 11
        return {10: 1, 11: 0}.get(resto, resto)

    return f"{dc('00' + entidad_oficina)}{dc(cuenta)}"


def iban_es(rng: random.Random) -> str:
    """IBAN español (24 caracteres) con CCC y dígitos IBAN correctos."""
    entidad = rng.choice(ENTIDADES)
    oficina = f"{rng.randrange(10_000):04d}"
    cuenta = f"{rng.randrange(10**10):010d}"
    bban = entidad + oficina + _digitos_control_ccc(entidad + oficina, cuenta) + cuenta
    # ISO 13616: mover "ES00" al final, letras → números (E=14, S=28), mod 97
    resto = int(bban + "142800") % 97
    return f"ES{98 - resto:02d}{bban}"


def telefono(rng: random.Random) -> str:
    """Teléfono español con formatos variados, como los teclea la gente."""
    primero = rng.choices("6789", weights=[70, 15, 2, 13])[0]
    d = primero + "".join(rng.choices("0123456789", k=8))
    formato = rng.random()
    if formato < 0.60:
        return f"{d[:3]} {d[3:6]} {d[6:]}"
    if formato < 0.85:
        return d
    return f"+34 {d[:3]} {d[3:5]} {d[5:7]} {d[7:]}"


def luhn_valido(numero: str) -> bool:
    total = 0
    for i, c in enumerate(reversed(numero)):
        n = int(c) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def tarjeta(rng: random.Random) -> str:
    """Número de tarjeta de 16 dígitos que cumple Luhn (prefijos de Visa/Mastercard)."""
    base = rng.choice(["4", "51", "52", "53", "54", "55"])
    base += "".join(rng.choices("0123456789", k=15 - len(base)))
    for control in "0123456789":
        if luhn_valido(base + control):
            return base + control
    raise AssertionError("inalcanzable")
