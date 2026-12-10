import random

import pytest

from doppel_anon import spanish


@pytest.mark.parametrize("v", ["12345678Z", "12345678-z", "X1234567L", "Y0000000Z", "00000000T"])
def test_dni_validos(v: str) -> None:
    assert spanish.dni_valido(v)


@pytest.mark.parametrize("v", ["12345678A", "1234567Z", "X1234567A", "ABCDEFGHI", ""])
def test_dni_invalidos(v: str) -> None:
    assert not spanish.dni_valido(v)


def test_nie_ida_y_vuelta() -> None:
    for i in (0, 9_999_999, 10_000_000, 29_999_999):
        assert spanish.parse_dni(spanish.nie(i)) == ("nie", i)


def test_iban_generado_es_valido() -> None:
    rng = random.Random(1)
    for _ in range(500):
        iban = spanish.iban_es(rng)
        assert len(iban) == 24 and spanish.iban_valido(iban)


def test_iban_conocido() -> None:
    assert spanish.iban_valido("ES91 2100 0418 4502 0005 1332")
    assert not spanish.iban_valido("ES92 2100 0418 4502 0005 1332")


def test_luhn() -> None:
    assert spanish.luhn_valido("4111111111111111")
    assert not spanish.luhn_valido("4111111111111112")
    assert spanish.luhn_valido(spanish.completar_luhn("411111111111111"))


@pytest.mark.parametrize(
    ("v", "esperado"),
    [
        ("612345678", "612345678"),
        ("+34 612 34 56 78", "612345678"),
        ("0034912345678", "912345678"),
        ("512345678", None),
        ("12345", None),
    ],
)
def test_telefono_nacional(v: str, esperado: str | None) -> None:
    assert spanish.telefono_nacional(v) == esperado
