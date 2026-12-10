"""CLI de doppel-anon (especificación §7.1).

Códigos de salida: 0 correcto · 1 error de ejecución · 2 política inválida ·
3 el lint o el verify detectan un problema.
"""

import json
import sys
from pathlib import Path
from typing import Annotated

import typer

from doppel_anon.determinism import HmacKeyError, Seeder
from doppel_anon.plan import Anonymizer
from doppel_anon.policy import PolicyError, json_schema, load_policy

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Motor de anonimización determinista de Doppel.",
)

PolicyOpt = Annotated[Path, typer.Option("--policy", "-p", help="Fichero doppel.yaml")]


def _cargar(path: Path):  # type: ignore[no-untyped-def]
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


if __name__ == "__main__":
    app()
