from doppel_anon import spanish
from doppel_anon.determinism import Seeder
from doppel_anon.plan import Anonymizer
from doppel_anon.policy import Policy
from doppel_anon.transforms.scrub import find_pii

POLITICA = {
    "version": 1,
    "domains": {"email": {"transform": "fake.email"}, "phone": {"transform": "fake.phone_es"}},
    "tables": {
        "customers": {"columns": {"email": {"domain": "email"}, "phone": {"domain": "phone"}}},
        "tickets": {"columns": {"body": "scrub.text"}},
    },
}


def _anon(seeder: Seeder) -> Anonymizer:
    return Anonymizer(Policy.model_validate(POLITICA), seeder)


def test_sustituye_toda_la_pii(seeder: Seeder) -> None:
    anon = _anon(seeder)
    plan = anon.table_plan("tickets", ["body"])
    texto = (
        "Soy ana.garcia@gmail.com, mi móvil es +34 612 34 56 78 y mi DNI 12345678Z. "
        "Cobrad en ES91 2100 0418 4502 0005 1332 o con la tarjeta 4111 1111 1111 1111."
    )
    salida = plan.transform_row([texto])[0] or ""
    for original in (
        "ana.garcia@gmail.com",
        "612 34 56 78",
        "12345678Z",
        "ES91 2100 0418 4502 0005 1332",
        "4111 1111 1111 1111",
    ):
        assert original not in salida
    assert {t for t, _ in find_pii(salida)} == {"email", "phone", "dni", "iban", "card"}
    assert salida.startswith("Soy ") and "mi móvil es +34 " in salida


def test_coherente_con_los_dominios(seeder: Seeder) -> None:
    anon = _anon(seeder)
    cliente = anon.table_plan("customers", ["email", "phone"]).transform_row(
        ["ana@x.es", "612345678"]
    )
    ticket = (
        anon.table_plan("tickets", ["body"]).transform_row(["Escribid a ana@x.es o al 612345678"])[
            0
        ]
        or ""
    )
    assert cliente[0] in ticket and cliente[1] in ticket


def test_no_toca_falsos_positivos(seeder: Seeder) -> None:
    plan = _anon(seeder).table_plan("tickets", ["body"])
    for texto in (
        "El pedido 12345678 tardó 3 días",
        "Tarjeta 4111 1111 1111 1112",
        "Importe 512345678 €",
        "Ref. 1234567890123",
    ):
        assert plan.transform_row([texto]) == [texto]


def test_identificadores_mal_tecleados_tambien_se_sustituyen(seeder: Seeder) -> None:
    anon = _anon(seeder)
    salida = (
        anon.table_plan("tickets", ["body"]).transform_row(
            ["DNI 12345678A, cuenta ES00 0000 0000 0000 0000 0000"]
        )[0]
        or ""
    )
    assert "12345678A" not in salida and "ES00 0000" not in salida
    dni = salida.split()[1].rstrip(",")
    assert spanish.dni_valido(dni)
    # Coherente con la columna: el mismo DNI inválido da el mismo DNI falso
    assert anon.domain("dni")("12345678A") == dni


def test_nie_y_valores_validos(seeder: Seeder) -> None:
    salida = _anon(seeder).table_plan("tickets", ["body"]).transform_row(["NIE X1234567L"])[0] or ""
    nuevo = salida.split()[1]
    assert nuevo != "X1234567L" and nuevo[0] in "XYZ" and spanish.dni_valido(nuevo)


def test_idempotente_en_formato(seeder: Seeder) -> None:
    plan = _anon(seeder).table_plan("tickets", ["body"])
    assert plan.transform_row(["sin datos personales"]) == ["sin datos personales"]
