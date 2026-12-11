from pathlib import Path

import pytest
from typer.testing import CliRunner

from doppel_anon.cli import app
from doppel_anon.determinism import Seeder
from doppel_anon.plan import Anonymizer, PlanError
from doppel_anon.policy import Policy, PolicyError, json_schema, load_policy

RAIZ = Path(__file__).parents[3]
DOPPEL_YAML = RAIZ / "doppel.yaml"
ESQUEMA_MERCADO = {
    "customers": [
        "id",
        "email",
        "first_name",
        "last_name",
        "dni",
        "phone",
        "birth_date",
        "gender",
        "created_at",
    ],
    "addresses": ["id", "customer_id", "street", "postal_code", "city", "province"],
    "orders": ["id", "customer_id", "customer_email", "total", "status", "created_at"],
    "payments": ["id", "order_id", "iban", "card_last4", "amount"],
    "support_tickets": ["id", "customer_id", "subject", "body", "created_at"],
    "products": ["id", "sku", "name", "price"],
    "order_items": ["id", "order_id", "product_id", "quantity", "unit_price"],
    "alembic_version": ["version_num"],
}


def _errores(tmp_path: Path, texto: str) -> list[str]:
    f = tmp_path / "p.yaml"
    f.write_text(texto)
    with pytest.raises(PolicyError) as exc:
        load_policy(f)
    return exc.value.errores


def test_politica_del_repo_es_valida(seeder: Seeder) -> None:
    p = load_policy(DOPPEL_YAML)
    assert p.kept_pii_like() == []
    anon = Anonymizer(p, seeder)
    for tabla, columnas in ESQUEMA_MERCADO.items():
        anon.table_plan(tabla, columnas)
    assert ("customers", "email") in anon.unique_targets()


def test_coherencia_entre_tablas(seeder: Seeder) -> None:
    anon = Anonymizer(load_policy(DOPPEL_YAML), seeder)
    cliente = anon.table_plan("customers", ESQUEMA_MERCADO["customers"])
    pedido = anon.table_plan("orders", ESQUEMA_MERCADO["orders"])
    c = cliente.transform_row(
        [
            "7",
            "ana@x.es",
            "Ana",
            "Pérez",
            "12345678Z",
            "612345678",
            "1990-07-23",
            "F",
            "2024-01-01 10:00:00+00",
        ]
    )
    o = pedido.transform_row(["1", "7", "ana@x.es", "10.00", "paid", "2024-01-02 10:00:00+00"])
    assert c[1] == o[2] and c[1] != "ana@x.es"
    assert c[6] == "1990-07-01" and c[0] == "7"


@pytest.mark.parametrize(
    ("yaml_", "fragmento"),
    [
        ("version: 2\ntables: {}", "version"),
        ("version: 1\ntables: {t: {columns: {a: fake.inventada}}}", "inventada"),
        ("version: 1\ntables: {t: {columns: {a: {domain: nada}}}}", "no definido"),
        ("version: 1\ntables: {t: {columns: {a: {transform: keep, domain: x}}}}", "uno de los dos"),
        (
            "version: 1\ntables: {t: {columns: {a: {transform: generalize.date, params: {to: d}}}}}",  # noqa: E501
            "to",
        ),
        ("version: 1\ntables: {t: {columns: {a: {transform: noise.numeric}}}}", "pct"),
        (
            "version: 1\ntables: {t: {columns: {a: {transform: fake.street, unique: true}}}}",
            "unique",
        ),
        ("version: 1\ntables: {t: {colums: {a: keep}}}", "colums"),
        ("version: 1\ntables: {t: {mode: keep_all, columns: {a: keep}}}", "keep_all"),
        (
            "version: 1\ndomains: {d: {transform: noise.numeric, params: {pct: 1}}}\ntables: {}",
            "fila",
        ),
        (
            "version: 1\ntables: {t: {columns: {a: keep}}}\nexceptions: [{column: t.b, reason: "
            "'justificación larga'}]",
            "keep",
        ),
    ],
)
def test_errores_de_politica(tmp_path: Path, yaml_: str, fragmento: str) -> None:
    assert any(fragmento in e for e in _errores(tmp_path, yaml_)), _errores(tmp_path, yaml_)


def test_denegar_por_defecto(seeder: Seeder) -> None:
    p = Policy.model_validate({"version": 1, "tables": {"t": {"columns": {"a": "keep"}}}})
    with pytest.raises(PlanError, match="sin regla"):
        Anonymizer(p, seeder).table_plan("t", ["a", "nueva"])
    with pytest.raises(PlanError, match="no existen"):
        Anonymizer(p, seeder).table_plan("t", [])
    with pytest.raises(PlanError, match="no está"):
        Anonymizer(p, seeder).table_plan("otra", ["a"])
    p.settings.unknown_columns = "warn"
    plan = Anonymizer(p, seeder).table_plan("t", ["a", "nueva"])
    assert plan.warnings and plan.transform_row(["1", "2"]) == ["1", "2"]


def test_pii_sin_justificar() -> None:
    p = Policy.model_validate({"version": 1, "tables": {"t": {"columns": {"email": "keep"}}}})
    assert p.kept_pii_like() == ["t.email"]


def test_unicidad_resuelve_colisiones(seeder: Seeder) -> None:
    p = Policy.model_validate(
        {
            "version": 1,
            "tables": {
                "t": {
                    "columns": {
                        "c": {"transform": "fake.digits", "params": {"n": 2}, "unique": True}
                    }
                }
            },
        }
    )
    anon = Anonymizer(p, seeder)
    originales = [f"{i:03d}" for i in range(80)]
    assert anon.resolve_unique("t", "c", originales) > 0
    plan = anon.table_plan("t", ["c"])
    assert len({plan.transform_row([o])[0] for o in originales}) == 80


def test_json_schema() -> None:
    esquema = json_schema()
    assert "tables" in esquema["properties"]
    assert "fake.email" in str(esquema)


def test_cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    r = CliRunner()
    assert r.invoke(app, ["validate", "-p", str(DOPPEL_YAML)]).exit_code == 0
    assert "customers.email" in r.invoke(app, ["explain", "-p", str(DOPPEL_YAML)]).output
    malo = tmp_path / "m.yaml"
    malo.write_text("version: 1\ntables: {t: {columns: {a: x}}}")
    assert r.invoke(app, ["validate", "-p", str(malo)]).exit_code == 2
    pii = tmp_path / "pii.yaml"
    pii.write_text("version: 1\ntables: {t: {columns: {email: keep}}}")
    assert r.invoke(app, ["validate", "-p", str(pii)]).exit_code == 3
    monkeypatch.setenv("DOPPEL_HMAC_KEY", "k" * 32)
    salida = r.invoke(app, ["sample", "-p", str(DOPPEL_YAML), "customers", "dni", "12345678Z"])
    assert salida.exit_code == 0 and "→" in salida.output


def test_el_falso_nunca_es_un_valor_real(seeder: Seeder) -> None:
    """El DNI falso de una persona no puede ser el DNI real de otra."""
    politica = load_policy(DOPPEL_YAML)
    falso = Anonymizer(politica, seeder).domain("dni")("12345678Z")
    assert falso is not None
    # Ahora la «producción» contiene también, como DNI real de otra persona, ese falso
    anon = Anonymizer(politica, seeder)
    assert anon.resolve_unique("customers", "dni", ["12345678Z", falso]) >= 1
    nuevo = anon.domain("dni")("12345678Z")
    assert nuevo not in {"12345678Z", falso}
    # Un valor que no estaba en la pasada previa (p. ej. escrito en un ticket) tampoco
    otro = Anonymizer(politica, seeder).domain("dni")("87654321X")
    anon2 = Anonymizer(politica, seeder)
    anon2.resolve_unique("customers", "dni", [otro or ""])
    assert anon2.domain("dni")("87654321X") != otro


def test_prepass_incluye_texto_libre(seeder: Seeder) -> None:
    grupos = Anonymizer(load_policy(DOPPEL_YAML), seeder).prepass_groups()
    telefono = next(g for g in grupos if ("customers", "phone") in g.columns)
    assert ("support_tickets", "body", "phone") in telefono.text_columns
    assert not telefono.transform.unique and telefono.transform.interna.avoid_originals
