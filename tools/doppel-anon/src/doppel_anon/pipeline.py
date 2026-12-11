"""Pipeline de `doppel-anon run` (tareas 4.2, 4.3 y 4.9; especificación §7.4).

1. Valida la política contra el esquema REAL del origen (denegar por defecto).
2. Abre una transacción REPEATABLE READ en el origen y exporta su snapshot:
   pg_dump y todos los workers leen el mismo instante (como `pg_dump -j`).
3. pg_dump --section=pre-data → psql en el destino: tablas sin índices ni FKs.
4. Resuelve las colisiones de las columnas únicas (una pasada por sus valores).
5. Por cada tabla, en paralelo: COPY TO STDOUT → transformar → COPY FROM STDIN.
   Las tablas que solo conservan valores se copian en bloque, sin parsear filas.
6. Secuencias (setval) y pg_dump --section=post-data: índices, PK, UNIQUE y FKs.
   Crear las FKs al final las valida: si la anonimización rompiera la
   integridad referencial, este paso fallaría.
7. ANALYZE.
"""

import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field

import psycopg
from psycopg import sql

from doppel_anon import db
from doppel_anon.determinism import Seeder
from doppel_anon.plan import Anonymizer, PlanError, TablePlan
from doppel_anon.policy import Policy
from doppel_anon.transforms.scrub import find_pii

log = logging.getLogger("doppel_anon")


@dataclass
class TableReport:
    table: str
    rows: int
    bytes: int
    seconds: float
    transformed: bool

    @property
    def rows_per_s(self) -> float:
        return self.rows / self.seconds if self.seconds else 0.0


@dataclass
class RunReport:
    tables: list[TableReport] = field(default_factory=list)
    phases: dict[str, float] = field(default_factory=dict)
    #: Reintentos de la pasada previa por grupo (colisiones + valores reales evitados)
    unique_collisions: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    jobs: int = 1

    def as_dict(self) -> dict[str, object]:
        filas = sum(t.rows for t in self.tables)
        datos = sum(t.bytes for t in self.tables)
        total = sum(self.phases.values())
        copia = self.phases.get("copy", 0.0)
        return {
            "jobs": self.jobs,
            "rows": filas,
            "bytes": datos,
            "seconds_total": round(total, 2),
            "phases": {k: round(v, 2) for k, v in self.phases.items()},
            "copy_rows_per_s": round(filas / copia) if copia else None,
            "copy_mb_per_s": round(datos / 1e6 / copia, 2) if copia else None,
            "total_mb_per_s": round(datos / 1e6 / total, 2) if total else None,
            "unique_collisions": self.unique_collisions,
            "warnings": self.warnings,
            "tables": [
                {**asdict(t), "seconds": round(t.seconds, 2), "rows_per_s": round(t.rows_per_s)}
                for t in self.tables
            ],
        }


def build_plans(
    anon: Anonymizer, tablas: dict[str, db.Table], schema: str
) -> tuple[dict[str, TablePlan], list[str]]:
    """Plan de cada tabla real. Falla si la política y el esquema no encajan."""
    politica = anon.policy
    errores: list[str] = []
    avisos: list[str] = []
    faltan = sorted(set(politica.tables) - set(tablas))
    if faltan:
        errores.append(
            f"la política nombra tablas que no existen en «{schema}»: {', '.join(faltan)}"
        )
    sin_politica = sorted(set(tablas) - set(politica.tables))
    if sin_politica:
        mensaje = f"tablas sin política: {', '.join(sin_politica)}"
        if politica.settings.unknown_columns == "fail":
            errores.append(mensaje + " (se deniega por defecto)")
        else:
            avisos.append(mensaje + " (se copian sin cambios: unknown_columns: warn)")
    planes: dict[str, TablePlan] = {}
    for nombre, tabla in tablas.items():
        if nombre not in politica.tables:
            if politica.settings.unknown_columns == "warn":
                planes[nombre] = TablePlan(
                    nombre, tabla.names, [anon.keep(nombre, c) for c in tabla.names], None
                )
            continue
        if tabla.generated and politica.tables[nombre].mode == "rules":
            reglas = politica.tables[nombre].columns
            for c in tabla.generated:
                if c in reglas:
                    errores.append(
                        f"{nombre}.{c}: es GENERATED, se recalcula en el destino; quita su regla"
                    )
        try:
            pk = tabla.pk.name if tabla.pk else "\x00sin-pk"
            plan = anon.table_plan(nombre, tabla.names, row_key=pk)
        except PlanError as exc:
            errores.append(str(exc))
            continue
        for col, t in zip(tabla.columns, plan.transforms, strict=True):
            if t.name == "null" and col.not_null:
                errores.append(f"{nombre}.{col.name}: «null» en una columna NOT NULL")
            if t.uses_row_key and plan.row_key_index is None:
                errores.append(
                    f"{nombre}.{col.name}: «{t.name}» necesita una clave primaria simple"
                )
        avisos += plan.warnings
        planes[nombre] = plan
    if errores:
        raise PlanError("\n".join(errores))
    return planes, avisos


def _abrir_snapshot(dsn: str, snapshot: str) -> psycopg.Connection:
    conn = db.connect(dsn)
    conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
    conn.read_only = True
    conn.execute(sql.SQL("SET TRANSACTION SNAPSHOT {}").format(sql.Literal(snapshot)))
    return conn


def copy_table(
    source: str, target: str, snapshot: str, schema: str, tabla: db.Table, plan: TablePlan
) -> TableReport:
    cols = sql.SQL(", ").join(sql.Identifier(c) for c in plan.columns)
    salida = sql.SQL("COPY {} ({}) TO STDOUT").format(tabla.ident(schema), cols)
    entrada = sql.SQL("COPY {} ({}) FROM STDIN").format(tabla.ident(schema), cols)
    inicio = time.perf_counter()
    filas = 0
    with _abrir_snapshot(source, snapshot) as src, db.connect(target) as dst:
        dst.execute("SET synchronous_commit = off")
        with src.cursor().copy(salida) as cout, dst.cursor().copy(entrada) as cin:
            if plan.passthrough:
                for bloque in cout:
                    filas += bytes(bloque).count(b"\n")
                    cin.write(bloque)
            else:
                transformar = plan.transform_row
                for fila in cout.rows():
                    try:
                        cin.write_row(transformar(fila))
                    except ValueError as exc:
                        # El mensaje no incluye el valor original: los logs no deben filtrar PII
                        raise db.DbError(f"{tabla.name}, fila {filas + 1}: {exc}") from exc
                    filas += 1
        dst.commit()
    return TableReport(
        tabla.name, filas, tabla.bytes, time.perf_counter() - inicio, not plan.passthrough
    )


def _pasada_previa(
    anon: Anonymizer,
    conn: psycopg.Connection,
    tablas: dict[str, db.Table],
    schema: str,
    report: RunReport,
) -> None:
    """Lee los valores originales de los dominios que lo necesitan (unicidad y
    evitar originales), incluida la PII escrita en las columnas de texto libre."""
    grupos = anon.prepass_groups()
    # Cada columna de texto se recorre UNA vez para todos los tipos de PII
    pii_texto: dict[tuple[str, str], dict[str, set[str]]] = {}
    for tabla, col in sorted({(t, c) for g in grupos for t, c, _ in g.text_columns}):
        if tabla not in tablas:
            continue
        por_tipo = pii_texto.setdefault((tabla, col), {})
        consulta = sql.SQL("SELECT {c} FROM {t} WHERE {c} IS NOT NULL").format(
            c=sql.Identifier(col), t=tablas[tabla].ident(schema)
        )
        with conn.cursor() as cur:
            for (texto,) in cur.execute(consulta):
                for entidad, valor in find_pii(texto):
                    por_tipo.setdefault(entidad, set()).add(valor)
    for grupo in grupos:
        valores: set[str] = set()
        for tabla, col in grupo.columns:
            if tabla not in tablas:
                continue
            consulta = sql.SQL("SELECT DISTINCT {c}::text FROM {t} WHERE {c} IS NOT NULL").format(
                c=sql.Identifier(col), t=tablas[tabla].ident(schema)
            )
            with conn.cursor() as cur:
                valores.update(v for (v,) in cur.execute(consulta))
        for tabla, col, entidad in grupo.text_columns:
            valores.update(pii_texto.get((tabla, col), {}).get(entidad, ()))
        n = anon.resolve_transform(grupo.transform, valores)
        report.unique_collisions[grupo.label] = n
        log.info("pasada previa de %s: %d valores, %d reintentos", grupo.label, len(valores), n)


def _copiar_secuencias(src: psycopg.Connection, target: str, schema: str) -> int:
    secuencias = src.execute(
        "SELECT sequencename, last_value FROM pg_sequences "
        "WHERE schemaname = %s AND last_value IS NOT NULL",
        (schema,),
    ).fetchall()
    with db.connect(target, autocommit=True) as dst:
        for nombre, valor in secuencias:
            dst.execute(
                "SELECT setval(%s::regclass, %s, true)",
                (sql.Identifier(schema, nombre).as_string(dst), valor),
            )
    return len(secuencias)


def run(
    policy: Policy,
    seeder: Seeder,
    source: str,
    target: str,
    *,
    jobs: int = 4,
    schema: str = "public",
    only: list[str] | None = None,
    progress: Callable[[TableReport], None] | None = None,
) -> RunReport:
    report = RunReport(jobs=jobs)
    anon = Anonymizer(policy, seeder)

    def fase(nombre: str, inicio: float) -> None:
        report.phases[nombre] = time.perf_counter() - inicio
        log.info("fase %s: %.1f s", nombre, report.phases[nombre])

    with db.connect(target) as dst:
        if not db.is_empty(dst, schema):
            raise db.DbError(f"el esquema «{schema}» del destino no está vacío")

    t0 = time.perf_counter()
    with db.connect(source) as src:
        src.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        src.read_only = True
        fila = src.execute("SELECT pg_export_snapshot()").fetchone()
        assert fila is not None
        snapshot: str = fila[0]
        tablas = db.introspect(src, schema)
        planes, report.warnings = build_plans(anon, tablas, schema)
        if only:
            desconocidas = set(only) - set(planes)
            if desconocidas:
                raise PlanError(f"--tables: no existen {', '.join(sorted(desconocidas))}")
        fase("plan", t0)

        t0 = time.perf_counter()
        db.dump_restore(source, target, "pre-data", snapshot, schema)
        fase("pre_data", t0)

        t0 = time.perf_counter()
        _pasada_previa(anon, src, tablas, schema, report)
        fase("prepass", t0)

        t0 = time.perf_counter()
        nombres = sorted(only or planes, key=lambda n: tablas[n].bytes, reverse=True)
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            futuros = {
                pool.submit(copy_table, source, target, snapshot, schema, tablas[n], planes[n]): n
                for n in nombres
            }
            for futuro in as_completed(futuros):
                r = futuro.result()
                report.tables.append(r)
                log.info(
                    "%-20s %10d filas %8.1f s %10.0f filas/s%s",
                    r.table,
                    r.rows,
                    r.seconds,
                    r.rows_per_s,
                    "" if r.transformed else "  (copia directa)",
                )
                if progress:
                    progress(r)
        fase("copy", t0)

        t0 = time.perf_counter()
        n = _copiar_secuencias(src, target, schema)
        db.dump_restore(source, target, "post-data", snapshot, schema)
        log.info("%d secuencias ajustadas; índices y restricciones creados", n)
        fase("post_data", t0)

    t0 = time.perf_counter()
    with db.connect(target, autocommit=True) as dst:
        dst.execute("ANALYZE")
    fase("analyze", t0)
    return report
