"""Validación de identificadores españoles.

La app marca en la ficha del cliente si su DNI/NIE y sus IBAN son válidos. Sirve
para comprobar que la anonimización (F4, tarea 4.6) genera valores que siguen
pasando la validación de la aplicación.
"""

import re

LETRAS_DNI = "TRWAGMYFPDXBNJZSQVHLCKE"
_DNI = re.compile(r"^(\d{8})([A-Z])$")
_NIE = re.compile(r"^([XYZ])(\d{7})([A-Z])$")
_IBAN_ES = re.compile(r"^ES\d{22}$")
_MOVIL_O_FIJO = re.compile(r"^(?:\+34|0034)?[6789]\d{8}$")


def dni_valido(valor: str | None) -> bool:
    """DNI (8 dígitos + letra) o NIE (X/Y/Z + 7 dígitos + letra) con letra de control."""
    if not valor:
        return False
    v = valor.strip().upper().replace("-", "")
    if m := _DNI.match(v):
        return LETRAS_DNI[int(m.group(1)) % 23] == m.group(2)
    if m := _NIE.match(v):
        numero = "XYZ".index(m.group(1)) * 10_000_000 + int(m.group(2))
        return LETRAS_DNI[numero % 23] == m.group(3)
    return False


def iban_valido(valor: str | None) -> bool:
    """IBAN español con dígitos de control correctos (ISO 13616, mod 97)."""
    if not valor:
        return False
    v = valor.replace(" ", "").upper()
    if not _IBAN_ES.match(v):
        return False
    reordenado = v[4:] + v[:4]
    numerico = "".join(str(int(c, 36)) for c in reordenado)
    return int(numerico) % 97 == 1


def telefono_valido(valor: str | None) -> bool:
    """Teléfono español de 9 dígitos, con o sin prefijo +34, admitiendo espacios."""
    if not valor:
        return False
    return bool(_MOVIL_O_FIJO.match(re.sub(r"[\s.-]", "", valor)))
