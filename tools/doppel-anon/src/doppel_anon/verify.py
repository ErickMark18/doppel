"""Verificador de fugas `doppel-anon verify` (tarea 4.8, especificación §7.6).

No necesita la clave HMAC: compara el origen con el destino. Cada
transformación se comprueba de la forma que tiene sentido para ella:

- leak:   valores de alta entropía (email, DNI, IBAN, teléfono, tarjeta, hash):
          NINGÚN valor original de la muestra puede aparecer en TODA la columna
          destino, en ninguna fila.
- row:    valores de baja entropía (nombres, calles, dígitos): un nombre falso
          puede coincidir con el de otra persona real, así que se compara fila a
          fila por la clave primaria. Se tolera una pequeña fracción de
          coincidencias por azar (--max-unchanged, por defecto 2 %).
- shape:  generalize.*: el destino tiene la forma generalizada (día 01, ceros).
- text:   scrub.text: (a) la PII que se detecta en el texto original de una fila
          no aparece en el texto destino de esa fila; (b) ningún valor original de
          las columnas de los dominios (emails, teléfonos, DNI, IBAN de clientes)
          aparece en ninguna fila de la columna destino, aunque esté escrito con
          otro formato (mayúsculas, espacios, prefijo +34).
- counts: mismo número de filas en cada tabla.
- fks:    las claves ajenas del origen existen en el destino y están validadas.
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, field
from typing import Literal

import psycopg
from psycopg import sql

from doppel_anon import db, spanish
from doppel_anon.policy import Policy
from doppel_anon.transforms.scrub import ENTIDADES, PATRON, ScrubParams, find_pii

LEAK = {"hash", "fake.email", "fake.dni", "fake.phone_es", "fake.iban_es", "fake.card"}
ROW = {"fake.first_name", "fake.last_name", "fake.street", "fake.digits", "constant", "null"}
SHAPE = {"generalize.date", "generalize.postal_code"}
LOTE = 1000

Tipo = Literal["leak", "row", "shape", "text", "counts", "fks"]


@dataclass
class Check:
    check: Tipo
    target: str
    ok: bool
    checked: int
    failures: int
    detail: str = ""


@dataclass
class VerifyReport:
    checks: list[Check] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.checks)

    def as_dict(self) -> dict[str, object]:
        return {"ok": self.ok, "checks": [asdict(c) for c in self.checks], "skipped": self.skipped}


def _lotes(valores: Sequence[str]) -> Iterator[Sequence[str]]:
    for i in range(0, len(valores), LOTE):
        yield valores[i : i + LOTE]


def _muestra(
    conn: psycopg.Connection, tabla: db.Table, col: str, n: int, schema: str, con_pk: bool
) -> list[tuple[str, str]]:
    """Muestra aleatoria de (pk, valor) no nulos de una columna, como texto."""
    pk = tabla.pk
    consulta = sql.SQL(
        "SELECT {pk}::text, {c}::text FROM {t} WHERE {c} IS NOT NULL ORDER BY random() LIMIT %s"
    ).format(
        pk=sql.Identifier(pk.name) if (con_pk and pk) else sql.SQL("NULL"),
        c=sql.Identifier(col),
        t=tabla.ident(schema),
    )
    return [(str(a), str(b)) for a, b in conn.execute(consulta, (n,))]


def _por_pk(
    conn: psycopg.Connection, tabla: db.Table, col: str, pks: Sequence[str], schema: str
) -> dict[str, str | None]:
    pk = tabla.pk
    assert pk is not None
    salida: dict[str, str | None] = {}
    for lote in _lotes(pks):
        consulta = sql.SQL(
            "SELECT {pk}::text, {c}::text FROM {t} WHERE {pk} = ANY(%s::{tipo}[])"
        ).format(
            pk=sql.Identifier(pk.name),
            c=sql.Identifier(col),
            t=tabla.ident(schema),
            tipo=sql.SQL(pk.type),
        )
        salida.update(conn.execute(consulta, (list(lote),)).fetchall())
    return salida


def _check_leak(
    src: psycopg.Connection, dst: psycopg.Connection, tabla: db.Table, col: str, n: int, schema: str
) -> Check:
    originales = sorted({v for _, v in _muestra(src, tabla, col, n, schema, con_pk=False)})
    fugas = 0
    for lote in _lotes(originales):
        consulta = sql.SQL("SELECT count(DISTINCT {c}) FROM {t} WHERE {c}::text = ANY(%s)").format(
            c=sql.Identifier(col), t=tabla.ident(schema)
        )
        fila = dst.execute(consulta, (list(lote),)).fetchone()
        fugas += fila[0] if fila else 0
    return Check(
        "leak",
        f"{tabla.name}.{col}",
        fugas == 0,
        len(originales),
        fugas,
        "valores originales presentes en la columna destino",
    )


def _check_row(
    src: psycopg.Connection,
    dst: psycopg.Connection,
    tabla: db.Table,
    col: str,
    transform: str,
    n: int,
    schema: str,
    max_unchanged: float,
) -> Check:
    muestra = _muestra(src, tabla, col, n, schema, con_pk=True)
    destino = _por_pk(dst, tabla, col, [pk for pk, _ in muestra], schema)
    if transform == "null":
        fallos = sum(destino.get(pk) is not None for pk, _ in muestra)
        return Check(
            "row",
            f"{tabla.name}.{col}",
            fallos == 0,
            len(muestra),
            fallos,
            "filas que no quedaron a NULL",
        )
    iguales = sum(destino.get(pk) == v for pk, v in muestra)
    limite = 0 if transform == "constant" else max_unchanged
    fraccion = iguales / len(muestra) if muestra else 0.0
    ok = fraccion <= limite if transform != "constant" else True
    return Check(
        "row",
        f"{tabla.name}.{col}",
        ok,
        len(muestra),
        iguales,
        f"filas con el mismo valor que en el origen ({fraccion:.2%}; máximo {limite:.0%})",
    )


def _check_shape(
    dst: psycopg.Connection,
    tabla: db.Table,
    col: str,
    transform: str,
    params: dict[str, object],
    n: int,
    schema: str,
) -> Check:
    valores = [v for _, v in _muestra(dst, tabla, col, n, schema, con_pk=False)]
    if transform == "generalize.date":
        patron = r"\d{4}-01-01" if params.get("to") == "year" else r"\d{4}-\d{2}-01"
        malos = sum(
            not re.match(patron, v)
            or re.search(r"\d{2}:\d{2}:\d{2}", v) is not None
            and "00:00:00" not in v
            for v in valores
        )
    else:
        conservar = int(str(params.get("digits", 3)))
        malos = sum(set(re.sub(r"\D", "", v)[conservar:]) - {"0"} != set() for v in valores)
    return Check(
        "shape", f"{tabla.name}.{col}", malos == 0, len(valores), malos, "valores sin generalizar"
    )


def _check_text(
    src: psycopg.Connection,
    dst: psycopg.Connection,
    policy: Policy,
    tablas: dict[str, db.Table],
    tabla: db.Table,
    col: str,
    params: ScrubParams,
    n: int,
    schema: str,
) -> list[Check]:
    checks: list[Check] = []
    # (a) PII detectada en el texto original de cada fila
    muestra = _muestra(src, tabla, col, n, schema, con_pk=True)
    destino = _por_pk(dst, tabla, col, [pk for pk, _ in muestra], schema)
    encontrados = fugas = 0
    for pk, texto in muestra:
        for entidad, valor in find_pii(texto):
            if entidad not in params.entities:
                continue
            encontrados += 1
            fugas += valor in (destino.get(pk) or "")
    checks.append(
        Check(
            "text",
            f"{tabla.name}.{col}",
            fugas == 0,
            encontrados,
            fugas,
            "PII del texto original que sigue en el texto destino de la misma fila",
        )
    )
    # (b) valores originales de las columnas de los dominios dentro del texto.
    # Se recorre el texto destino UNA vez: se extraen los candidatos con el
    # patrón de scrub.text (sin exigir dígito de control), se normalizan y se
    # buscan en un conjunto. Con LIKE ANY costaba O(valores × filas).
    dominios = {params.domain_for(e) for e in ENTIDADES if e in params.entities}
    originales: set[str] = set()
    for nombre_t, t in policy.tables.items():
        if nombre_t not in tablas:
            continue
        for c, regla in t.rules().items():
            if regla.domain in dominios:
                originales.update(
                    _normalizar(v)
                    for _, v in _muestra(src, tablas[nombre_t], c, n, schema, con_pk=False)
                )
    if originales:
        filas = fugas = 0
        consulta = sql.SQL("SELECT {c} FROM {t} WHERE {c} IS NOT NULL").format(
            t=tabla.ident(schema), c=sql.Identifier(col)
        )
        with dst.cursor(name="doppel_verify_text") as cur:
            cur.itersize = 5000
            for (texto,) in cur.execute(consulta):
                filas += 1
                fugas += any(_normalizar(m.group()) in originales for m in PATRON.finditer(texto))
        checks.append(
            Check(
                "text",
                f"{tabla.name}.{col}",
                fugas == 0,
                filas,
                fugas,
                f"filas con alguno de {len(originales)} valores originales de los "
                f"dominios {', '.join(sorted(dominios))}",
            )
        )
    return checks


def _normalizar(valor: str) -> str:
    """Forma canónica para comparar PII escrita con formatos distintos."""
    if "@" in valor:
        return valor.strip().casefold()
    return spanish.telefono_nacional(valor) or spanish.compact(valor)


def _check_counts(
    src: psycopg.Connection, dst: psycopg.Connection, tablas: dict[str, db.Table], schema: str
) -> list[Check]:
    checks = []
    for nombre, tabla in sorted(tablas.items()):
        consulta = sql.SQL("SELECT count(*) FROM {}").format(tabla.ident(schema))
        a = src.execute(consulta).fetchone()
        try:
            b = dst.execute(consulta).fetchone()
        except psycopg.errors.UndefinedTable:
            dst.rollback()
            b = None
        n_src = a[0] if a else 0
        n_dst = b[0] if b else -1
        checks.append(
            Check(
                "counts",
                nombre,
                n_src == n_dst,
                n_src,
                abs(n_src - n_dst),
                f"origen {n_src}, destino {n_dst}",
            )
        )
    return checks


FKS = """
SELECT conrelid::regclass::text, conname, convalidated
FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace
WHERE c.contype = 'f' AND n.nspname = %s
"""


def _check_fks(src: psycopg.Connection, dst: psycopg.Connection, schema: str) -> Check:
    origen = {(t, n) for t, n, _ in src.execute(FKS, (schema,))}
    destino = {(t, n): v for t, n, v in dst.execute(FKS, (schema,))}
    faltan = origen - set(destino)
    sin_validar = [k for k, v in destino.items() if not v]
    detalle = []
    if faltan:
        detalle.append("faltan: " + ", ".join(f"{t}.{n}" for t, n in sorted(faltan)))
    if sin_validar:
        detalle.append("sin validar: " + ", ".join(f"{t}.{n}" for t, n in sorted(sin_validar)))
    return Check(
        "fks",
        schema,
        not faltan and not sin_validar,
        len(origen),
        len(faltan) + len(sin_validar),
        "; ".join(detalle) or "todas presentes y validadas",
    )


def verify(
    policy: Policy,
    source: str,
    target: str,
    *,
    sample: int = 10_000,
    schema: str = "public",
    max_unchanged: float = 0.02,
) -> VerifyReport:
    report = VerifyReport()
    with db.connect(source) as src, db.connect(target) as dst:
        src.read_only = True
        dst.read_only = True
        tablas = db.introspect(src, schema)
        report.checks += _check_counts(src, dst, tablas, schema)
        report.checks.append(_check_fks(src, dst, schema))
        for nombre, t in policy.tables.items():
            tabla = tablas.get(nombre)
            if tabla is None or t.mode == "keep_all":
                continue
            for col, regla in t.rules().items():
                if regla.domain is not None:
                    dominio = policy.domains[regla.domain]
                    transform, params = dominio.transform, dominio.params
                else:
                    assert regla.transform is not None
                    transform, params = regla.transform, regla.params
                if transform in LEAK:
                    report.checks.append(_check_leak(src, dst, tabla, col, sample, schema))
                elif transform in ROW:
                    if tabla.pk is None:
                        report.skipped.append(f"{nombre}.{col}: sin clave primaria simple")
                        continue
                    report.checks.append(
                        _check_row(src, dst, tabla, col, transform, sample, schema, max_unchanged)
                    )
                elif transform in SHAPE:
                    report.checks.append(
                        _check_shape(dst, tabla, col, transform, params, sample, schema)
                    )
                elif transform == "scrub.text":
                    if tabla.pk is None:
                        report.skipped.append(f"{nombre}.{col}: sin clave primaria simple")
                        continue
                    report.checks += _check_text(
                        src,
                        dst,
                        policy,
                        tablas,
                        tabla,
                        col,
                        ScrubParams.model_validate(params),
                        sample,
                        schema,
                    )
                elif transform != "keep":
                    report.skipped.append(f"{nombre}.{col}: «{transform}» no se verifica")
    return report
