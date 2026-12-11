"""Tests de integración contra un PostgreSQL 18 real (testcontainers).

Necesitan Docker y pg_dump/psql 18 en el PATH; si no están, se omiten.
"""

import random
import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from typer.testing import CliRunner

from doppel_anon import spanish
from doppel_anon.cli import app
from doppel_anon.determinism import Seeder
from doppel_anon.pipeline import run
from doppel_anon.plan import PlanError
from doppel_anon.policy import load_policy
from doppel_anon.verify import verify

pytestmark = pytest.mark.integration

POLITICA = Path(__file__).parents[3] / "doppel.yaml"
CLAVE = b"clave-de-integracion-0123456789"
IMAGEN = "postgres:18.7-trixie"

ESQUEMA = """
CREATE TABLE customers (
  id bigserial PRIMARY KEY, email text NOT NULL UNIQUE, first_name text NOT NULL,
  last_name text NOT NULL, dni text NOT NULL UNIQUE, phone text, birth_date date,
  gender text, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE addresses (
  id bigserial PRIMARY KEY, customer_id bigint NOT NULL REFERENCES customers(id),
  street text NOT NULL, postal_code text NOT NULL, city text NOT NULL, province text NOT NULL);
CREATE INDEX ON addresses (customer_id);
CREATE TABLE products (
  id bigserial PRIMARY KEY, sku text NOT NULL UNIQUE, name text NOT NULL,
  price numeric(12,2) NOT NULL);
CREATE TABLE orders (
  id bigserial PRIMARY KEY, customer_id bigint NOT NULL REFERENCES customers(id),
  customer_email text NOT NULL, total numeric(12,2) NOT NULL, status text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE order_items (
  id bigserial PRIMARY KEY, order_id bigint NOT NULL REFERENCES orders(id),
  product_id bigint NOT NULL REFERENCES products(id), quantity integer NOT NULL,
  unit_price numeric(12,2) NOT NULL);
CREATE TABLE payments (
  id bigserial PRIMARY KEY, order_id bigint NOT NULL UNIQUE REFERENCES orders(id),
  iban text, card_last4 text, amount numeric(12,2) NOT NULL);
CREATE TABLE support_tickets (
  id bigserial PRIMARY KEY, customer_id bigint NOT NULL REFERENCES customers(id),
  subject text NOT NULL, body text NOT NULL, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY);
INSERT INTO alembic_version VALUES ('0001');
"""

NOMBRES = ["Ana", "Luis", "María José", "Pedro", "Lucía", "Jorge"]
APELLIDOS = ["García", "Pérez", "de la Fuente y Martín", "López"]


def _requisitos() -> str | None:
    if shutil.which("docker") is None:
        return "sin Docker"
    if shutil.which("pg_dump") is None or shutil.which("psql") is None:
        return "sin pg_dump/psql"
    version = subprocess.run(["pg_dump", "--version"], capture_output=True, text=True).stdout
    m = re.search(r"(\d+)\.", version)
    if not m or int(m.group(1)) < 18:
        return f"pg_dump < 18 ({version.strip()})"
    return None


@pytest.fixture(scope="module")
def servidor() -> Iterator[str]:
    motivo = _requisitos()
    if motivo:
        pytest.skip(motivo)
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer(IMAGEN, driver=None) as pg:
        yield pg.get_connection_url()


def _nueva_bd(servidor: str, nombre: str) -> str:
    with psycopg.connect(servidor, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(nombre)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nombre)))
    return re.sub(r"/[^/]+$", f"/{nombre}", servidor)


def _poblar(dsn: str, clientes: int = 300) -> None:
    rng = random.Random(7)
    with psycopg.connect(dsn) as conn:
        conn.execute(ESQUEMA)
        conn.execute(
            "INSERT INTO products (sku, name, price) "
            "SELECT 'SKU-' || g, 'Producto ' || g, g * 1.5 FROM generate_series(1, 20) g"
        )
        for i in range(1, clientes + 1):
            email = f"cliente{i}@correo.es"
            if i == 2:
                email = "Cliente1@Correo.es"  # solo difiere en mayúsculas del cliente 1
            dni = spanish.dni(10_000_000 + i * 7919)
            if i == 3:
                dni = "12345678A"  # letra de control incorrecta
            if i == 4:
                dni = spanish.nie(1_234_567)
            telefono = None if i % 10 == 0 else f"+34 6{rng.randrange(10**8):08d}"
            cid = conn.execute(
                "INSERT INTO customers (email, first_name, last_name, dni, phone, birth_date, "
                "gender) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (
                    email,
                    rng.choice(NOMBRES),
                    rng.choice(APELLIDOS),
                    dni,
                    telefono,
                    f"19{rng.randrange(50, 99)}-0{rng.randrange(1, 9)}-{rng.randrange(10, 28)}",
                    rng.choice("FM"),
                ),
            ).fetchone()[0]  # type: ignore[index]
            conn.execute(
                "INSERT INTO addresses (customer_id, street, postal_code, city, "
                "province) VALUES (%s, %s, %s, 'Madrid', 'Madrid')",
                (cid, f"Calle Mayor {i}", f"280{i % 50:02d}"),
            )
            iban = spanish.iban_es(rng)
            for _ in range(rng.randrange(0, 4)):
                oid = conn.execute(
                    "INSERT INTO orders (customer_id, customer_email, total, status) "
                    "VALUES (%s, %s, %s, 'paid') RETURNING id",
                    (cid, email, f"{rng.uniform(1, 500):.2f}"),
                ).fetchone()[0]  # type: ignore[index]
                conn.execute(
                    "INSERT INTO order_items (order_id, product_id, quantity, unit_price)"
                    " VALUES (%s, %s, 1, 9.99)",
                    (oid, rng.randrange(1, 21)),
                )
                conn.execute(
                    "INSERT INTO payments (order_id, iban, card_last4, amount) "
                    "VALUES (%s, %s, %s, 9.99)",
                    (oid, iban, f"{rng.randrange(10**4):04d}"),
                )
            if i % 3 == 0:
                conn.execute(
                    "INSERT INTO support_tickets (customer_id, subject, body) VALUES (%s, %s, %s)",
                    (
                        cid,
                        f"Duda de {email}",
                        f"Soy {email}, DNI {dni}, tel. {telefono or '612345678'}. "
                        f"Cuenta {' '.join(iban[j : j + 4] for j in range(0, 24, 4))}. "
                        "Pedido 12345678.",
                    ),
                )


@pytest.fixture(scope="module")
def origen(servidor: str) -> str:
    dsn = _nueva_bd(servidor, "origen")
    _poblar(dsn)
    return dsn


def _volcado(dsn: str, consulta: str) -> list[tuple[object, ...]]:
    with psycopg.connect(dsn) as conn:
        return conn.execute(consulta).fetchall()


def test_run_completo_y_verify(servidor: str, origen: str) -> None:
    destino = _nueva_bd(servidor, "golden")
    politica = load_policy(POLITICA)
    informe = run(politica, Seeder(CLAVE), origen, destino, jobs=4)
    assert {t.table for t in informe.tables} == set(politica.tables)
    assert informe.unique_collisions  # se resolvieron los dominios únicos
    v = verify(politica, origen, destino, sample=1000)
    assert v.ok, [c for c in v.checks if not c.ok]
    assert {c.check for c in v.checks} >= {"counts", "fks", "leak", "row", "shape", "text"}

    # Coherencia entre tablas e integridad
    descuadres = _volcado(
        destino,
        "SELECT count(*) FROM orders o JOIN customers c "
        "ON c.id = o.customer_id WHERE o.customer_email <> c.email",
    )
    assert descuadres == [(0,)]
    # Los valores falsos son válidos para la app
    for email, dni, telefono in _volcado(destino, "SELECT email, dni, phone FROM customers"):
        assert str(email).split("@")[1] in {"example.com", "example.org", "example.net"}
        assert spanish.dni_valido(str(dni))
        assert telefono is None or spanish.telefono_nacional(str(telefono))
    ibanes = _volcado(destino, "SELECT iban FROM payments")
    assert ibanes and all(spanish.iban_valido(str(i)) for (i,) in ibanes)
    # Los dos emails que solo difieren en mayúsculas siguen siendo distintos (UNIQUE)
    assert _volcado(destino, "SELECT count(DISTINCT email) FROM customers WHERE id IN (1, 2)") == [
        (2,)
    ]
    # Los totales y el catálogo se conservan
    assert _volcado(origen, "SELECT sum(total) FROM orders") == _volcado(
        destino, "SELECT sum(total) FROM orders"
    )
    # Secuencias ajustadas: la app puede insertar
    with psycopg.connect(destino) as conn:
        nuevo = conn.execute(
            "INSERT INTO products (sku, name, price) VALUES ('X', 'x', 1) RETURNING id"
        ).fetchone()
        assert nuevo == (21,)


def test_determinismo_y_clave(servidor: str, origen: str) -> None:
    politica = load_policy(POLITICA)
    consulta = "SELECT id, email, dni, phone, first_name FROM customers ORDER BY id"
    a, b, c = (_nueva_bd(servidor, n) for n in ("det_a", "det_b", "det_c"))
    run(politica, Seeder(CLAVE), origen, a, jobs=4)
    run(politica, Seeder(CLAVE), origen, b, jobs=1)
    run(politica, Seeder(b"otra-clave-de-integracion-987"), origen, c, jobs=2)
    assert _volcado(a, consulta) == _volcado(b, consulta)
    assert _volcado(a, consulta) != _volcado(c, consulta)
    assert _volcado(a, "SELECT body FROM support_tickets ORDER BY id") == _volcado(
        b, "SELECT body FROM support_tickets ORDER BY id"
    )


def test_verify_detecta_fugas(servidor: str, origen: str) -> None:
    destino = _nueva_bd(servidor, "fuga")
    politica = load_policy(POLITICA)
    run(politica, Seeder(CLAVE), origen, destino, jobs=2)
    with psycopg.connect(destino) as conn:
        conn.execute("UPDATE customers SET dni = '12345678A' WHERE id = 3")
        conn.execute(
            "UPDATE support_tickets SET body = body || ' cliente9@correo.es' "
            "WHERE id = (SELECT min(id) FROM support_tickets)"
        )
    v = verify(politica, origen, destino, sample=5000)
    fallidos = {(c.check, c.target) for c in v.checks if not c.ok}
    assert ("leak", "customers.dni") in fallidos
    assert ("text", "support_tickets.body") in fallidos
    resultado = CliRunner().invoke(
        app,
        [
            "verify",
            "-p",
            str(POLITICA),
            "--source",
            origen,
            "--target",
            destino,
            "--sample",
            "5000",
        ],
    )
    assert resultado.exit_code == 3


def test_denegar_por_defecto_y_destino_no_vacio(servidor: str, origen: str) -> None:
    politica = load_policy(POLITICA)
    otro = _nueva_bd(servidor, "con_columna_nueva")
    _poblar(otro, clientes=5)
    with psycopg.connect(otro) as conn:
        conn.execute("ALTER TABLE customers ADD COLUMN pasaporte text")
    with pytest.raises(PlanError, match="pasaporte"):
        run(politica, Seeder(CLAVE), otro, _nueva_bd(servidor, "x1"))

    r = CliRunner().invoke(
        app,
        ["run", "-p", str(POLITICA), "--source", otro, "--target", _nueva_bd(servidor, "x2")],
        env={"DOPPEL_HMAC_KEY": "k" * 32},
    )
    assert r.exit_code == 2

    r = CliRunner().invoke(
        app,
        ["run", "-p", str(POLITICA), "--source", origen, "--target", origen],
        env={"DOPPEL_HMAC_KEY": "k" * 32},
    )
    assert r.exit_code == 1 and "no está vacío" in r.output


def test_cli_run_con_informe(servidor: str, origen: str, tmp_path: Path) -> None:
    informe = tmp_path / "informe.json"
    r = CliRunner().invoke(
        app,
        [
            "run",
            "-p",
            str(POLITICA),
            "--source",
            origen,
            "--target",
            _nueva_bd(servidor, "cli"),
            "-j",
            "2",
            "--report",
            str(informe),
        ],
        env={"DOPPEL_HMAC_KEY": "k" * 32},
    )
    assert r.exit_code == 0, r.output
    import json

    datos = json.loads(informe.read_text())
    assert datos["verify"]["ok"] and datos["run"]["rows"] > 0
