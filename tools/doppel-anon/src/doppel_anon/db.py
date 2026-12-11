"""Acceso a PostgreSQL: conexiones, introspección del esquema y pg_dump/psql."""

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

#: Parámetros de conexión que se pasan a pg_dump/psql como variables PG*
_ENV = {
    "host": "PGHOST",
    "port": "PGPORT",
    "user": "PGUSER",
    "password": "PGPASSWORD",
    "dbname": "PGDATABASE",
    "sslmode": "PGSSLMODE",
    "sslrootcert": "PGSSLROOTCERT",
    "application_name": "PGAPPNAME",
    "connect_timeout": "PGCONNECT_TIMEOUT",
}


class DbError(Exception):
    """Fallo de conexión, de pg_dump/psql o de un COPY."""


def normalize_dsn(dsn: str) -> str:
    """Acepta también el prefijo de SQLAlchemy (postgresql+psycopg://)."""
    return dsn.replace("postgresql+psycopg://", "postgresql://", 1)


def connect(dsn: str, **kwargs: object) -> psycopg.Connection:
    try:
        return psycopg.connect(normalize_dsn(dsn), application_name="doppel-anon", **kwargs)  # type: ignore[arg-type]
    except psycopg.OperationalError as exc:
        raise DbError(f"no se puede conectar: {exc}".strip()) from exc


def pg_env(dsn: str) -> dict[str, str]:
    """Entorno para pg_dump/psql: la contraseña va en PGPASSWORD, nunca en argv."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    for clave, valor in conninfo_to_dict(normalize_dsn(dsn)).items():
        if clave in _ENV and valor is not None:
            env[_ENV[clave]] = str(valor)
    env.setdefault("PGAPPNAME", "doppel-anon")
    return env


def _binario(nombre: str) -> str:
    ruta = shutil.which(nombre)
    if ruta is None:
        raise DbError(f"no encuentro «{nombre}» en el PATH (hace falta el cliente de PostgreSQL)")
    return ruta


def dump_restore(source: str, target: str, section: str, snapshot: str, schema: str) -> None:
    """pg_dump --section=<section> del origen → psql en el destino.

    La salida de pre-data y post-data es solo DDL (pocos KB), así que se lee
    entera y se ajusta: con --schema explícito, pg_dump emite CREATE SCHEMA,
    que falla si el esquema ya existe en el destino (public siempre existe).
    """
    dump = subprocess.run(
        [
            _binario("pg_dump"),
            f"--section={section}",
            f"--snapshot={snapshot}",
            f"--schema={schema}",
            "--no-owner",
            "--no-privileges",
            "--no-comments",
            "--no-publications",
            "--no-subscriptions",
        ],
        env=pg_env(source),
        capture_output=True,
        text=True,
        check=False,
    )
    if dump.returncode != 0:
        raise DbError(f"pg_dump --section={section} falló: {dump.stderr.strip()}")
    ddl = re.sub(
        rf"^CREATE SCHEMA ({re.escape(schema)}|\"{re.escape(schema)}\");$",
        r"CREATE SCHEMA IF NOT EXISTS \1;",
        dump.stdout,
        flags=re.MULTILINE,
    )
    restore = subprocess.run(
        [_binario("psql"), "-X", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction"],
        env=pg_env(target),
        input=ddl,
        capture_output=True,
        text=True,
        check=False,
    )
    if restore.returncode != 0:
        raise DbError(f"psql ({section}) falló: {restore.stderr.strip()}")


@dataclass
class Column:
    name: str
    type: str
    not_null: bool


@dataclass
class Table:
    name: str
    columns: list[Column]
    primary_key: list[str]
    bytes: int
    rows_estimate: int
    generated: list[str] = field(default_factory=list)

    @property
    def names(self) -> list[str]:
        return [c.name for c in self.columns]

    @property
    def pk(self) -> Column | None:
        """Columna de clave primaria si es simple (la clave de fila del ruido y de verify)."""
        if len(self.primary_key) != 1:
            return None
        return next(c for c in self.columns if c.name == self.primary_key[0])

    def ident(self, schema: str) -> sql.Composed:
        return sql.SQL("{}.{}").format(sql.Identifier(schema), sql.Identifier(self.name))


INTROSPECCION = """
SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
       a.attgenerated <> '', coalesce(a.attnum = ANY(pk.conkey), false),
       pg_table_size(c.oid), greatest(c.reltuples, 0)::bigint
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
LEFT JOIN pg_constraint pk ON pk.conrelid = c.oid AND pk.contype = 'p'
WHERE n.nspname = %s AND c.relkind = 'r'
ORDER BY c.relname, a.attnum
"""


def introspect(conn: psycopg.Connection, schema: str) -> dict[str, Table]:
    """Tablas normales del esquema, con las columnas en el orden de COPY."""
    tablas: dict[str, Table] = {}
    for nombre, col, tipo, not_null, generada, es_pk, tam, filas in conn.execute(
        INTROSPECCION, (schema,)
    ):
        t = tablas.setdefault(nombre, Table(nombre, [], [], tam, filas))
        if generada:
            t.generated.append(col)  # columnas GENERATED: no admiten COPY FROM
            continue
        t.columns.append(Column(col, tipo, not_null))
        if es_pk:
            t.primary_key.append(col)
    return tablas


def is_empty(conn: psycopg.Connection, schema: str) -> bool:
    fila = conn.execute(
        "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')",
        (schema,),
    ).fetchone()
    return fila is not None and fila[0] == 0
