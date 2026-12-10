import pytest

from mercado.validation import dni_valido, iban_valido, telefono_valido


@pytest.mark.parametrize("dni", ["12345678Z", "00000000T", "X1234567L", "y0000000z", "12345678-Z"])
def test_dni_valido(dni: str) -> None:
    assert dni_valido(dni)


@pytest.mark.parametrize("dni", ["12345678A", "1234567Z", "W1234567L", "", None])
def test_dni_invalido(dni: str | None) -> None:
    assert not dni_valido(dni)


@pytest.mark.parametrize("iban", ["ES9121000418450200051332", "ES91 2100 0418 4502 0005 1332"])
def test_iban_valido(iban: str) -> None:
    assert iban_valido(iban)


@pytest.mark.parametrize("iban", ["ES9121000418450200051333", "DE89370400440532013000", None])
def test_iban_invalido(iban: str | None) -> None:
    assert not iban_valido(iban)


@pytest.mark.parametrize("tel", ["612345678", "612 345 678", "+34 612 34 56 78", "912345678"])
def test_telefono_valido(tel: str) -> None:
    assert telefono_valido(tel)


@pytest.mark.parametrize("tel", ["512345678", "61234567", "+33 612345678", None])
def test_telefono_invalido(tel: str | None) -> None:
    assert not telefono_valido(tel)
