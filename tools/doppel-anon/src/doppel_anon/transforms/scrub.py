"""scrub.text: detecta y sustituye PII dentro de texto libre (tarea 4.7).

Detecta emails, teléfonos españoles, DNI/NIE, IBAN españoles y tarjetas. Los
candidatos que tienen dígito de control (DNI/NIE, IBAN, tarjeta) solo se
sustituyen si lo cumplen: «el pedido 12345678 tardó» no se toca, porque
12345678 sin letra no es un DNI.

Cada tipo de dato se reemplaza con la transformación de su DOMINIO (por
defecto, los dominios «email», «phone», «dni», «iban» y «card» de la política):
el teléfono de un cliente escrito en un ticket se convierte en el mismo
teléfono falso que en customers.phone, y el texto sigue siendo coherente.

Limitaciones (documentadas para la memoria): no detecta nombres de personas ni
direcciones postales en el texto; para eso haría falta NER. El detector por
contenido de F6 sirve de red de seguridad.
"""

import re
from collections.abc import Callable, Mapping
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from doppel_anon import spanish
from doppel_anon.transforms.base import Transform

Entidad = Literal["email", "phone", "dni", "iban", "card"]
ENTIDADES: tuple[Entidad, ...] = ("email", "phone", "dni", "iban", "card")

# Una sola expresión con alternativas: se recorre el texto una vez y, en cada
# posición, gana la primera alternativa (IBAN antes que tarjeta, tarjeta antes
# que teléfono). Así un valor ya sustituido nunca se vuelve a procesar.
PATRON = re.compile(
    r"(?P<iban>\bES\d{2}(?:[ ]?\d{4}){5}\b)"
    r"|(?P<email>\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b)"
    r"|(?P<card>(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-]))"
    r"|(?P<dni>\b(?:\d{8}|[XYZxyz]\d{7})-?[A-Za-z]\b)"
    r"|(?P<phone>(?<![\d+])(?:\+34[ ]?|0034[ ]?)?[6789](?:[ .-]?\d){8}(?!\d))",
    re.IGNORECASE,
)

VALIDADORES: dict[str, Callable[[str], bool]] = {
    "iban": spanish.iban_valido,
    "email": lambda v: True,
    "card": lambda v: spanish.luhn_valido(re.sub(r"\D", "", v)),
    "dni": spanish.dni_valido,
    "phone": lambda v: spanish.telefono_nacional(v) is not None,
}


class ScrubParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: Tipos de PII que se buscan
    entities: list[Entidad] = Field(default_factory=lambda: list(ENTIDADES))
    #: Dominio con el que se reemplaza cada tipo (por defecto, su mismo nombre)
    domains: dict[Entidad, str] = Field(default_factory=dict)

    def domain_for(self, entidad: Entidad) -> str:
        return self.domains.get(entidad, entidad)


class ScrubText(Transform):
    name = "scrub.text"
    Params: ClassVar[type[BaseModel]] = ScrubParams

    #: Transformación que se usa para cada tipo; la inyecta el plan (plan.py)
    replacers: Mapping[str, Transform]

    def generate(self, value: str, attempt: int = 0, row_key: str | None = None) -> str | None:
        assert isinstance(self.params, ScrubParams)
        activas = set(self.params.entities)

        def sustituir(m: re.Match[str]) -> str:
            entidad = m.lastgroup
            texto = m.group()
            if entidad is None or entidad not in activas or not VALIDADORES[entidad](texto):
                return texto
            reemplazo = self.replacers[entidad](texto)
            return texto if reemplazo is None else reemplazo

        return PATRON.sub(sustituir, value)


def find_pii(texto: str) -> list[tuple[str, str]]:
    """[(tipo, valor)] de la PII que scrub.text sustituiría (para tests y verify)."""
    encontrados = []
    for m in PATRON.finditer(texto):
        if m.lastgroup and VALIDADORES[m.lastgroup](m.group()):
            encontrados.append((m.lastgroup, m.group()))
    return encontrados
