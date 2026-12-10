import random

from datagen import identificadores as ids


def _iban_ok(iban: str) -> bool:
    reordenado = iban[4:] + iban[:4]
    return int("".join(str(int(c, 36)) for c in reordenado)) % 97 == 1


def test_dni_y_nie_conocidos() -> None:
    assert ids.dni(12345678) == "12345678Z"
    assert ids.nie("X", 1234567) == "X1234567L"
    assert ids.nie("Y", 0) == "Y0000000Z"


def test_iban_valido_y_ccc() -> None:
    rng = random.Random(1)
    for _ in range(2_000):
        iban = ids.iban_es(rng)
        assert len(iban) == 24 and iban.startswith("ES") and _iban_ok(iban)


def test_iban_ccc_de_ejemplo_publico() -> None:
    # Ejemplo clásico: entidad 2100, oficina 0418, DC 45, cuenta 0200051332
    assert ids._digitos_control_ccc("21000418", "0200051332") == "45"


def test_tarjeta_luhn() -> None:
    rng = random.Random(2)
    for _ in range(1_000):
        t = ids.tarjeta(rng)
        assert len(t) == 16 and ids.luhn_valido(t)


def test_telefono_nueve_digitos() -> None:
    rng = random.Random(3)
    for _ in range(1_000):
        digitos = "".join(c for c in ids.telefono(rng) if c.isdigit())
        digitos = digitos.removeprefix("34") if len(digitos) == 11 else digitos
        assert len(digitos) == 9 and digitos[0] in "6789"
