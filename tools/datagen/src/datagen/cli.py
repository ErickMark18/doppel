"""CLI de datagen: genera y carga la «producción» simulada con COPY.

Ejemplos:
    datagen --dsn postgresql://… --scale 1            # ~1 GB
    datagen --dsn postgresql://… --scale 0.01 --reset # prueba rápida
    datagen --dsn postgresql://… --scale 1 --if-empty --wait-schema 600   # Job de Kubernetes
"""

import argparse
import json
import os
import sys
import time

import psycopg
from psycopg import sql

from datagen.generador import COLUMNAS, Generador

# Clientes por GB aproximado de base de datos (datos + índices). Calibrado en
# prod-sim con PostgreSQL 18.7: 215.000 clientes → 0,852 GB. Las muestras
# pequeñas no sirven para calibrar: el tamaño fijo de la BD vacía pesa más.
CLIENTES_POR_GB = 252_000
TABLAS = list(COLUMNAS)


def _normalizar_dsn(dsn: str) -> str:
    """Acepta también el formato de SQLAlchemy (postgresql+psycopg://)."""
    return dsn.replace("postgresql+psycopg://", "postgresql://", 1)


def esperar_esquema(conn_info: str, timeout: float) -> None:
    """Espera a que las migraciones de mercado hayan creado las tablas."""
    limite = time.monotonic() + timeout
    while True:
        try:
            with psycopg.connect(conn_info, connect_timeout=5) as conn:
                faltan = [
                    t
                    for t in TABLAS
                    if conn.execute("SELECT to_regclass(%s)", (t,)).fetchone()[0] is None
                ]
                if not faltan:
                    return
                motivo = f"faltan tablas: {', '.join(faltan)}"
        except psycopg.OperationalError as exc:
            motivo = f"sin conexión ({str(exc).strip().splitlines()[0]})"
        if time.monotonic() > limite:
            sys.exit(f"El esquema no está listo tras {timeout:.0f} s: {motivo}")
        print(f"Esperando al esquema de mercado: {motivo}", flush=True)
        time.sleep(5)


def _copy(cur: psycopg.Cursor, tabla: str, filas: list[tuple]) -> None:
    if not filas:
        return
    columnas = sql.SQL(", ").join(sql.Identifier(c) for c in COLUMNAS[tabla])
    with cur.copy(
        sql.SQL("COPY {} ({}) FROM STDIN").format(sql.Identifier(tabla), columnas)
    ) as copy:
        for fila in filas:
            copy.write_row(fila)


def cargar(conn: psycopg.Connection, gen: Generador, tamano_lote: int) -> dict[str, int]:
    contadores = dict.fromkeys(TABLAS, 0)
    inicio = time.monotonic()
    with conn.cursor() as cur:
        _copy(cur, "products", gen.productos)
        contadores["products"] = len(gen.productos)
        for lote in gen.lotes(tamano_lote):
            for tabla in TABLAS[1:]:
                filas = getattr(lote, tabla)
                _copy(cur, tabla, filas)
                contadores[tabla] += len(filas)
            hechos = contadores["customers"]
            ritmo = hechos / (time.monotonic() - inicio)
            print(
                f"  {hechos:>10,} / {gen.num_clientes:,} clientes "
                f"({100 * hechos / gen.num_clientes:5.1f} %, {ritmo:,.0f} clientes/s)",
                flush=True,
            )
        print("Ajustando secuencias y estadísticas…", flush=True)
        for tabla in TABLAS:
            cur.execute(
                sql.SQL(
                    "SELECT setval(pg_get_serial_sequence({t}, 'id'), "
                    "GREATEST((SELECT max(id) FROM {i}), 1))"
                ).format(t=sql.Literal(tabla), i=sql.Identifier(tabla))
            )
    return contadores


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(
        prog="datagen", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument(
        "--dsn",
        default=os.environ.get("DATABASE_URL"),
        help="cadena de conexión (por defecto, la variable DATABASE_URL)",
    )
    p.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="tamaño aproximado en GB: 1, 10, 50… (admite decimales)",
    )
    p.add_argument("--seed", type=int, default=42, help="semilla (misma semilla → mismos datos)")
    p.add_argument("--batch", type=int, default=2_000, help="clientes por lote de COPY")
    modo = p.add_mutually_exclusive_group()
    modo.add_argument(
        "--reset", action="store_true", help="vacía las tablas antes de cargar (TRUNCATE)"
    )
    modo.add_argument(
        "--if-empty", action="store_true", help="si ya hay datos, no hace nada y termina con éxito"
    )
    p.add_argument(
        "--wait-schema",
        type=float,
        default=0,
        metavar="SEGUNDOS",
        help="espera hasta N segundos a que existan las tablas",
    )
    args = p.parse_args(argv)
    if not args.dsn:
        p.error("falta --dsn o la variable DATABASE_URL")
    dsn = _normalizar_dsn(args.dsn)

    if args.wait_schema:
        esperar_esquema(dsn, args.wait_schema)

    num_clientes = max(1, round(args.scale * CLIENTES_POR_GB))
    with psycopg.connect(dsn) as conn:
        hay_datos = conn.execute("SELECT EXISTS (SELECT 1 FROM customers)").fetchone()[0]
        if hay_datos:
            if args.if_empty:
                print("La base de datos ya tiene datos: no se genera nada (--if-empty).")
                return
            if not args.reset:
                sys.exit(
                    "La base de datos ya tiene datos. Usa --reset para vaciarla o "
                    "--if-empty para no hacer nada."
                )
            print("Vaciando tablas (--reset)…", flush=True)
            conn.execute(
                sql.SQL("TRUNCATE {} RESTART IDENTITY CASCADE").format(
                    sql.SQL(", ").join(sql.Identifier(t) for t in TABLAS)
                )
            )

        print(
            f"Generando {num_clientes:,} clientes (escala {args.scale}, semilla {args.seed})…",
            flush=True,
        )
        inicio = time.monotonic()
        contadores = cargar(conn, Generador(args.seed, num_clientes), args.batch)
        conn.commit()
        duracion = time.monotonic() - inicio

        conn.autocommit = True
        conn.execute("ANALYZE")
        tamano = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]

    resumen = {
        "scale": args.scale,
        "seed": args.seed,
        "filas": contadores,
        "tamano_bd_bytes": tamano,
        "tamano_bd_gb": round(tamano / 1024**3, 3),
        "segundos": round(duracion, 1),
    }
    print(json.dumps(resumen, ensure_ascii=False))


if __name__ == "__main__":
    main()
