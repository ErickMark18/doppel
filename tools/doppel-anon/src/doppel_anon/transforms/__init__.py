"""Catálogo de transformaciones (especificación §7.3)."""

from doppel_anon.transforms.base import Transform
from doppel_anon.transforms.basic import Constant, Hash, Keep, Null
from doppel_anon.transforms.fake import (
    FakeCard,
    FakeDigits,
    FakeDni,
    FakeEmail,
    FakeFirstName,
    FakeIbanEs,
    FakeLastName,
    FakePhoneEs,
    FakeStreet,
)
from doppel_anon.transforms.generalize import GeneralizeDate, GeneralizePostalCode
from doppel_anon.transforms.noise import NoiseNumeric
from doppel_anon.transforms.scrub import ScrubText

REGISTRY: dict[str, type[Transform]] = {
    t.name: t
    for t in (
        Keep,
        Null,
        Constant,
        Hash,
        FakeEmail,
        FakeFirstName,
        FakeLastName,
        FakeDni,
        FakePhoneEs,
        FakeIbanEs,
        FakeCard,
        FakeDigits,
        FakeStreet,
        GeneralizeDate,
        GeneralizePostalCode,
        NoiseNumeric,
        ScrubText,
    )
}

#: Transformación por defecto de cada tipo de PII que busca scrub.text cuando la
#: política no define un dominio con ese nombre
SCRUB_DEFAULTS = {
    "email": "fake.email",
    "phone": "fake.phone_es",
    "dni": "fake.dni",
    "iban": "fake.iban_es",
    "card": "fake.card",
}

__all__ = ["REGISTRY", "SCRUB_DEFAULTS", "Transform"]
