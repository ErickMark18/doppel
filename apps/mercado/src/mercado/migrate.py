"""Punto de entrada del Job de migraciones: espera a la BD y aplica Alembic.

En Kubernetes la base de datos puede tardar en estar lista (el operador la está
creando, o el Pod de PostgreSQL arranca a la vez que el Job). En lugar de
fallar y depender de los reintentos del Job, se espera aquí con un límite.
"""

import os
import sys
import time
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from mercado.config import database_url


def esperar_bd(timeout: float) -> None:
    engine = create_engine(database_url())
    limite = time.monotonic() + timeout
    while True:
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return
        except OperationalError as exc:
            if time.monotonic() > limite:
                sys.exit(f"La base de datos no responde tras {timeout:.0f} s: {exc.orig}")
            print("Esperando a la base de datos…", flush=True)
            time.sleep(3)
        finally:
            engine.dispose()


def main() -> None:
    esperar_bd(float(os.environ.get("MERCADO_DB_WAIT_SECONDS", "300")))
    ini = Path(os.environ.get("MERCADO_ALEMBIC_INI", Path.cwd() / "alembic.ini"))
    command.upgrade(Config(str(ini)), "head")
    print("Migraciones aplicadas.", flush=True)


if __name__ == "__main__":
    main()
