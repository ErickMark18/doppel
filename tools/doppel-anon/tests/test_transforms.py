import re

import pytest

from doppel_anon import spanish
from doppel_anon.determinism import Seeder
from doppel_anon.transforms import REGISTRY, Transform


def crear(seeder: Seeder, nombre: str, dominio: str = "d", **params: object) -> Transform:
    tipo = REGISTRY[nombre]
    return tipo(tipo.Params.model_validate(params), dominio, seeder)


def test_null_se_respeta(seeder: Seeder) -> None:
    for nombre in REGISTRY:
        if nombre == "scrub.text":
            continue
        params = {"pct": 5} if nombre == "noise.numeric" else {}
        assert crear(seeder, nombre, **params)(None) is None, nombre


def test_basicas(seeder: Seeder) -> None:
    assert crear(seeder, "keep")("x") == "x"
    assert crear(seeder, "null")("x") is None
    assert crear(seeder, "constant")("x") == "REDACTED"
    assert crear(seeder, "constant", value="—")("x") == "—"
    h = crear(seeder, "hash", length=12)("ana@x.es")
    assert re.fullmatch(r"[0-9a-f]{12}", h or "")


def test_determinismo_y_clave(seeder: Seeder, otro_seeder: Seeder) -> None:
    for nombre, v in [
        ("fake.email", "ana@x.es"),
        ("fake.dni", "12345678Z"),
        ("fake.phone_es", "612345678"),
        ("fake.iban_es", "ES9121000418450200051332"),
        ("fake.first_name", "Ana"),
        ("fake.last_name", "García"),
        ("fake.street", "Calle Mayor 1"),
        ("fake.card", "4111111111111111"),
    ]:
        a, b = crear(seeder, nombre), crear(seeder, nombre)
        assert a(v) == b(v), nombre
        assert a(v) != crear(otro_seeder, nombre)(v), nombre
        assert a(v) != v, nombre


def test_email_dominio_reservado_y_normalizado(seeder: Seeder) -> None:
    t = crear(seeder, "fake.email")
    falso = t("Ana.Garcia@Gmail.com") or ""
    assert falso.split("@")[1] in {"example.com", "example.org", "example.net"}
    assert t(" ana.garcia@gmail.com ") == falso
    assert "+" in (t("ana+promo@gmail.com") or "").split("@")[0]


def test_dni_valido_unico_y_tipo(seeder: Seeder) -> None:
    t = crear(seeder, "fake.dni")
    salidas = {t(spanish.dni(n)) for n in range(5000)}
    assert len(salidas) == 5000
    assert all(spanish.parse_dni(s or "") and (s or "")[0].isdigit() for s in salidas)
    nie = t("X1234567L") or ""
    assert nie[0] in "XYZ" and spanish.dni_valido(nie)
    assert spanish.dni_valido(t("no-es-un-dni") or "")
    assert re.fullmatch(r"\d{8}-[A-Z]", t("12345678-Z") or "")


@pytest.mark.parametrize("v", ["612345678", "+34 612 34 56 78", "0034912345678", "612-345-678"])
def test_telefono_conserva_formato(seeder: Seeder, v: str) -> None:
    falso = crear(seeder, "fake.phone_es")(v) or ""
    assert re.sub(r"\d", "0", falso) == re.sub(r"\d", "0", v)
    assert spanish.telefono_nacional(falso) is not None
    assert spanish.telefono_nacional(falso)[0] == spanish.telefono_nacional(v)[0]  # type: ignore[index]


def test_telefono_mismo_numero_distinto_formato(seeder: Seeder) -> None:
    t = crear(seeder, "fake.phone_es")
    assert spanish.telefono_nacional(t("612345678") or "") == spanish.telefono_nacional(
        t("+34 612 34 56 78") or ""
    )


def test_iban_valido_y_con_espacios(seeder: Seeder) -> None:
    t = crear(seeder, "fake.iban_es")
    con = t("ES91 2100 0418 4502 0005 1332") or ""
    assert spanish.iban_valido(con) and con.count(" ") == 5
    assert spanish.compact(con) == t("ES9121000418450200051332")


def test_tarjeta_luhn(seeder: Seeder) -> None:
    falso = crear(seeder, "fake.card")("4111 1111 1111 1111") or ""
    assert falso[0] == "4" and falso.count(" ") == 3
    assert spanish.luhn_valido(falso.replace(" ", ""))


def test_nombres_conservan_forma(seeder: Seeder) -> None:
    nombre = crear(seeder, "fake.first_name")
    assert len((nombre("María José") or "").split()) == 2
    assert (nombre("ANA") or "").isupper()
    apellido = crear(seeder, "fake.last_name")
    largo = apellido("de la Fuente y García") or ""
    assert largo.split()[:2] == ["de", "la"] and largo.split()[3] == "y"


def test_digits(seeder: Seeder) -> None:
    assert re.fullmatch(r"\d{4}", crear(seeder, "fake.digits", n=4)("1234") or "")
    calle = crear(seeder, "fake.street")("Calle Mayor 1") or ""
    assert re.fullmatch(r"\w[\w ]+ \d+(, \dº| Puerta \d)?", calle), calle
    assert re.fullmatch(r"\d\d-\d\d", crear(seeder, "fake.digits")("12-34") or "")


@pytest.mark.parametrize(
    ("to", "v", "esperado"),
    [
        ("month", "1990-07-23", "1990-07-01"),
        ("year", "1990-07-23", "1990-01-01"),
        ("month", "2024-03-15 13:45:12.123+01", "2024-03-01 00:00:00+01"),
    ],
)
def test_generalize_date(seeder: Seeder, to: str, v: str, esperado: str) -> None:
    assert crear(seeder, "generalize.date", to=to)(v) == esperado


def test_generalize_date_invalida(seeder: Seeder) -> None:
    with pytest.raises(ValueError):
        crear(seeder, "generalize.date")("23/07/1990")


def test_postal(seeder: Seeder) -> None:
    assert crear(seeder, "generalize.postal_code", digits=3)("28013") == "28000"
    assert crear(seeder, "generalize.postal_code", digits=2)("08-001") == "08-000"


def test_noise(seeder: Seeder) -> None:
    t = crear(seeder, "noise.numeric", pct=5)
    a = t("100.00", "fila-1")
    assert a == t("100.00", "fila-1") and a != t("100.00", "fila-2")
    assert 95 <= float(a or 0) <= 105 and len((a or "").split(".")[1]) == 2
    assert t("0.00", "f") == "0.00"
    assert float(t("-50", "f") or 0) < 0
