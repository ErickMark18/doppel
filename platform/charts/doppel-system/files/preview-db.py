"""BD por PR en preview-pg (tareas 5.4, 5.6 y 5.7).

    python preview-db.py provision   # rol + clon de la golden + Secret en pr-N
    python preview-db.py drop        # DROP DATABASE + DROP ROLE

Lo ejecutan los hooks de la Application pr-N-db (chart platform/charts/preview-db),
que sale siempre de main: el chart de un PR no puede tocar nada de esto.

Idempotente: la contraseña del rol es HMAC(clave, rol), así que repetir el hook
da la misma contraseña sin tener que leer el Secret del preview (el
ServiceAccount solo puede escribirlo, y solo ese, en namespaces pr-*).

Entradas (env): PR, DOPPEL_ADMIN_DSN, PROVISIONER_KEY, CLONE_STRATEGY
(FILE_COPY | WAL_LOG), TEMPLATE_DB, PREVIEW_PG_HOST y PUSHGATEWAY_URL (opcional).
"""

import hashlib
import hmac
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request

import psycopg
from psycopg import sql

SA_DIR = "/var/run/secrets/kubernetes.io/serviceaccount"


def log(msg: str) -> None:
    print(f"preview-db: {msg}", file=sys.stderr, flush=True)


def conectar(dsn: str, espera: float = 60) -> psycopg.Connection:
    """kube-router tarda unos segundos en dejar pasar a un Pod nuevo."""
    limite = time.monotonic() + espera
    while True:
        try:
            return psycopg.connect(dsn, autocommit=True, connect_timeout=3)
        except psycopg.OperationalError:
            if time.monotonic() > limite:
                raise
            time.sleep(2)


def existe(conn: psycopg.Connection, consulta: str, nombre: str) -> bool:
    return conn.execute(consulta, (nombre,)).fetchone() is not None


def escribir_secret(namespace: str, uri: str, espera: float = 900) -> None:
    """Server-side apply del Secret db-credentials en pr-N.

    El namespace lo crea la otra Application (pr-N) y puede no existir todavía:
    se reintenta. Sin GET: el ServiceAccount no puede leer Secrets.
    """
    token = open(f"{SA_DIR}/token").read().strip()
    ctx = ssl.create_default_context(cafile=f"{SA_DIR}/ca.crt")
    api = "https://kubernetes.default.svc"
    url = (
        f"{api}/api/v1/namespaces/{namespace}/secrets/db-credentials"
        "?fieldManager=doppel-preview-db&force=true"
    )
    cuerpo = json.dumps(
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {
                "name": "db-credentials",
                "namespace": namespace,
                "labels": {"app.kubernetes.io/managed-by": "doppel-preview-db"},
            },
            "type": "Opaque",
            "stringData": {"uri": uri},
        }
    ).encode()
    limite = time.monotonic() + espera
    while True:
        req = urllib.request.Request(
            url,
            data=cuerpo,
            method="PATCH",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/apply-patch+yaml",
            },
        )
        try:
            urllib.request.urlopen(req, context=ctx, timeout=10).read()
            return
        except urllib.error.HTTPError as exc:
            # 404: el namespace aún no existe. Lo demás es un error de verdad.
            if exc.code != 404 or time.monotonic() > limite:
                raise
        except urllib.error.URLError:
            if time.monotonic() > limite:
                raise
        time.sleep(5)


def push_metrica(pr: str, tecnica: str, segundos: float, tamano: int) -> None:
    url = os.environ.get("PUSHGATEWAY_URL", "").rstrip("/")
    if not url:
        return
    cuerpo = (
        "# TYPE doppel_preview_clone_seconds gauge\n"
        f'doppel_preview_clone_seconds{{technique="{tecnica}"}} {segundos:.3f}\n'
        "# TYPE doppel_preview_db_size_bytes gauge\n"
        f'doppel_preview_db_size_bytes{{technique="{tecnica}"}} {tamano}\n'
    ).encode()
    req = urllib.request.Request(
        f"{url}/metrics/job/preview-db/pr/{pr}", data=cuerpo, method="PUT"
    )
    try:
        urllib.request.urlopen(req, timeout=10).read()
    except OSError as exc:
        log(f"no se pudo publicar la métrica: {exc}")


def provisionar(conn: psycopg.Connection, pr: str, rol: str, bd: str) -> None:
    clave = os.environ["PROVISIONER_KEY"].encode()
    password = hmac.new(clave, rol.encode(), hashlib.sha256).hexdigest()[:40]
    plantilla = os.environ.get("TEMPLATE_DB", "golden")
    estrategia = os.environ.get("CLONE_STRATEGY", "FILE_COPY").upper()
    if estrategia not in ("FILE_COPY", "WAL_LOG"):
        raise SystemExit(f"CLONE_STRATEGY no válida: {estrategia}")

    # 5.7: un rol por PR, dueño de su BD y de nada más
    if existe(conn, "SELECT FROM pg_roles WHERE rolname = %s", rol):
        conn.execute(
            sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                sql.Identifier(rol), sql.Literal(password)
            )
        )
    else:
        log(f"creando el rol {rol}")
        conn.execute(
            sql.SQL("CREATE ROLE {} WITH LOGIN NOINHERIT CONNECTION LIMIT 20 PASSWORD {}").format(
                sql.Identifier(rol), sql.Literal(password)
            )
        )
    # Sin SET sobre el rol, doppel_admin no puede crear una BD a su nombre (PG ≥ 16)
    conn.execute(
        sql.SQL("GRANT {} TO CURRENT_USER WITH SET TRUE").format(sql.Identifier(rol))
    )

    # 5.4: clon de la plantilla (T2)
    if existe(conn, "SELECT FROM pg_database WHERE datname = %s", bd):
        log(f"{bd} ya existe: no se vuelve a clonar")
    else:
        if not existe(
            conn, "SELECT FROM pg_database WHERE datname = %s AND datistemplate", plantilla
        ):
            raise SystemExit(f"no hay plantilla «{plantilla}»: ¿ha terminado golden-refresh?")
        log(f"clonando {plantilla} → {bd} ({estrategia})")
        inicio = time.monotonic()
        conn.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE {} STRATEGY {} OWNER {}").format(
                sql.Identifier(bd),
                sql.Identifier(plantilla),
                sql.SQL(estrategia),
                sql.Identifier(rol),
            )
        )
        segundos = time.monotonic() - inicio
        conn.execute(
            sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(bd))
        )
        tamano = conn.execute("SELECT pg_database_size(%s)", (bd,)).fetchone()[0]
        log(f"{bd} lista en {segundos:.2f} s ({tamano / 2**20:.0f} MiB)")
        push_metrica(pr, f"template-{estrategia.lower().replace('_', '-')}", segundos, tamano)

    host = os.environ.get("PREVIEW_PG_HOST", "preview-pg-rw.doppel-system.svc")
    uri = f"postgresql://{rol}:{password}@{host}:5432/{bd}"
    escribir_secret(f"pr-{pr}", uri)
    log(f"Secret db-credentials escrito en pr-{pr}")


def eliminar(conn: psycopg.Connection, rol: str, bd: str) -> None:
    conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(bd)))
    conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(rol)))
    log(f"eliminados {bd} y {rol}")


def main() -> None:
    modo = sys.argv[1] if len(sys.argv) > 1 else ""
    pr = os.environ.get("PR", "")
    if not re.fullmatch(r"[1-9][0-9]{0,6}", pr) or modo not in ("provision", "drop"):
        raise SystemExit("uso: PR=<número> preview-db.py provision|drop")
    rol, bd = f"pr_{pr}_app", f"pr_{pr}"
    with conectar(os.environ["DOPPEL_ADMIN_DSN"]) as conn:
        if modo == "provision":
            provisionar(conn, pr, rol, bd)
        else:
            eliminar(conn, rol, bd)


if __name__ == "__main__":
    main()
