"""CLI de doppel-anon (especificación §7.1).

Códigos de salida: 0 correcto · 1 error de ejecución · 2 política inválida ·
3 el lint o el verify detectan un problema.
"""

import json
import logging
import os
import sys
from pathlib import Path
from typing import Annotated

import typer

from doppel_anon.db import DbError
from doppel_anon.determinism import HmacKeyError, Seeder
from doppel_anon.plan import Anonymizer, PlanError
from doppel_anon.policy import Policy, PolicyError, json_schema, load_policy

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Motor de anonimización determinista de Doppel.",
)

PolicyOpt = Annotated[Path, typer.Option("--policy", "-p", help="Fichero doppel.yaml")]
SourceOpt = Annotated[
    str,
    typer.Option(
        "--source", envvar="DOPPEL_SOURCE_DSN", help="DSN del origen (o DOPPEL_SOURCE_DSN)"
    ),
]
TargetOpt = Annotated[
    str,
    typer.Option(
        "--target", envvar="DOPPEL_TARGET_DSN", help="DSN del destino (o DOPPEL_TARGET_DSN)"
    ),
]
SchemaOpt = Annotated[str, typer.Option("--schema", help="Esquema de PostgreSQL")]
ReportOpt = Annotated[Path | None, typer.Option("--report", help="Informe JSON")]


def _logging() -> None:
    logging.basicConfig(
        level=os.environ.get("DOPPEL_LOG_LEVEL", "INFO"),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )


def _escribir(informe: dict[str, object], destino: Path | None) -> None:
    texto = json.dumps(informe, indent=2, ensure_ascii=False) + "\n"
    if destino:
        destino.write_text(texto, encoding="utf-8")
    else:
        sys.stdout.write(texto)


def _verificar(
    p: Policy, source: str, target: str, sample: int, schema: str, max_unchanged: float
) -> dict[str, object]:
    from doppel_anon.verify import verify as verificar

    informe = verificar(
        p, source, target, sample=sample, schema=schema, max_unchanged=max_unchanged
    )
    for c in informe.checks:
        marca = "✔" if c.ok else "✘"
        typer.echo(
            f"{marca} {c.check:<6} {c.target:<28} {c.failures}/{c.checked}  {c.detail}", err=True
        )
    for s in informe.skipped:
        typer.echo(f"· omitido: {s}", err=True)
    return informe.as_dict()


def _cargar(path: Path) -> Policy:
    try:
        return load_policy(path)
    except PolicyError as exc:
        typer.echo(f"✘ política inválida: {path}", err=True)
        for e in exc.errores:
            typer.echo(f"  - {e}", err=True)
        raise typer.Exit(2) from exc


@app.command()
def validate(policy: PolicyOpt = Path("doppel.yaml")) -> None:
    """Valida la política (sin conectarse a ninguna base de datos)."""
    p = _cargar(policy)
    sin_justificar = p.kept_pii_like()
    for col in sin_justificar:
        typer.echo(f"⚠ {col}: se conserva y su nombre parece PII; justifícalo en `exceptions`")
    columnas = sum(len(t.columns) for t in p.tables.values())
    typer.echo(f"✔ {policy}: {len(p.tables)} tablas, {columnas} reglas, {len(p.domains)} dominios")
    if sin_justificar:
        raise typer.Exit(3)


@app.command()
def schema(output: Annotated[Path | None, typer.Option("--output", "-o")] = None) -> None:
    """Escribe el JSON Schema de doppel.yaml (para el autocompletado del editor)."""
    texto = json.dumps(json_schema(), indent=2, ensure_ascii=False) + "\n"
    if output:
        output.write_text(texto, encoding="utf-8")
    else:
        sys.stdout.write(texto)


@app.command()
def explain(policy: PolicyOpt = Path("doppel.yaml")) -> None:
    """Tabla legible de las reglas de la política."""
    p = _cargar(policy)
    filas = []
    for tabla, t in p.tables.items():
        if t.mode == "keep_all":
            filas.append((f"{tabla}.*", "keep_all", ""))
            continue
        for col, r in t.rules().items():
            if r.domain:
                d = p.domains[r.domain]
                filas.append(
                    (
                        f"{tabla}.{col}",
                        d.transform,
                        f"dominio {r.domain}" + (" · único" if d.unique else ""),
                    )
                )
            else:
                extra = ", ".join(f"{k}={v}" for k, v in r.params.items())
                filas.append((f"{tabla}.{col}", r.transform or "", extra))
    ancho = max(len(f[0]) for f in filas)
    ancho_t = max(len(f[1]) for f in filas)
    for col, tr, extra in filas:
        typer.echo(f"{col:<{ancho}}  {tr:<{ancho_t}}  {extra}".rstrip())


@app.command()
def sample(
    table: Annotated[str, typer.Argument(help="Tabla")],
    column: Annotated[str, typer.Argument(help="Columna")],
    values: Annotated[list[str], typer.Argument(help="Valores de ejemplo")],
    policy: PolicyOpt = Path("doppel.yaml"),
) -> None:
    """Muestra qué haría la política con unos valores de ejemplo (para depurar)."""
    p = _cargar(policy)
    try:
        seeder = Seeder.from_env(p.settings.hmac_key_env)
    except HmacKeyError as exc:
        typer.echo(f"✘ {exc}", err=True)
        raise typer.Exit(1) from exc
    t = p.tables.get(table)
    if t is None or (t.mode == "rules" and column not in t.columns):
        typer.echo(f"✘ {table}.{column} no está en la política", err=True)
        raise typer.Exit(1)
    anon = Anonymizer(p, seeder)
    if t.mode == "keep_all":
        transform = anon.table_plan(table, [column]).transforms[0]
    else:
        transform = anon.column(table, column, t.rules()[column])
    for v in values:
        typer.echo(f"{v}  →  {transform(v, 'muestra')}")


@app.command()
def run(
    policy: PolicyOpt = Path("doppel.yaml"),
    source: SourceOpt = "",
    target: TargetOpt = "",
    jobs: Annotated[int, typer.Option("--jobs", "-j", min=1, max=32)] = 4,
    tables: Annotated[str | None, typer.Option("--tables", help="t1,t2 (solo depuración)")] = None,
    schema: SchemaOpt = "public",
    do_verify: Annotated[bool, typer.Option("--verify/--no-verify")] = True,
    sample: Annotated[int, typer.Option("--sample", min=1)] = 10_000,
    report: ReportOpt = None,
) -> None:
    """Copia el origen en el destino (vacío) aplicando la política."""
    from doppel_anon.pipeline import run as ejecutar

    _logging()
    p = _cargar(policy)
    if not source or not target:
        typer.echo("✘ faltan --source y --target", err=True)
        raise typer.Exit(1)
    try:
        seeder = Seeder.from_env(p.settings.hmac_key_env)
        resultado = ejecutar(
            p,
            seeder,
            source,
            target,
            jobs=jobs,
            schema=schema,
            only=tables.split(",") if tables else None,
        )
    except (HmacKeyError, DbError) as exc:
        typer.echo(f"✘ {exc}", err=True)
        raise typer.Exit(1) from exc
    except PlanError as exc:
        typer.echo("✘ la política no encaja con el esquema del origen:", err=True)
        for linea in str(exc).splitlines():
            typer.echo(f"  - {linea}", err=True)
        raise typer.Exit(2) from exc
    informe: dict[str, object] = {"run": resultado.as_dict()}
    codigo = 0
    if do_verify:
        informe["verify"] = v = _verificar(p, source, target, sample, schema, 0.02)
        codigo = 0 if v["ok"] else 3
    _escribir(informe, report)
    raise typer.Exit(codigo)


@app.command()
def verify(
    policy: PolicyOpt = Path("doppel.yaml"),
    source: SourceOpt = "",
    target: TargetOpt = "",
    sample: Annotated[int, typer.Option("--sample", min=1)] = 10_000,
    max_unchanged: Annotated[float, typer.Option("--max-unchanged", min=0, max=1)] = 0.02,
    schema: SchemaOpt = "public",
    report: ReportOpt = None,
) -> None:
    """Comprueba que no hay fugas del origen en el destino (código 3 si las hay)."""
    _logging()
    p = _cargar(policy)
    if not source or not target:
        typer.echo("✘ faltan --source y --target", err=True)
        raise typer.Exit(1)
    try:
        informe = _verificar(p, source, target, sample, schema, max_unchanged)
    except DbError as exc:
        typer.echo(f"✘ {exc}", err=True)
        raise typer.Exit(1) from exc
    _escribir(informe, report)
    raise typer.Exit(0 if informe["ok"] else 3)


if __name__ == "__main__":
    app()
