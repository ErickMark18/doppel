"""Configuración de la app, leída de variables de entorno."""

import os


def database_url() -> str:
    """URL de la base de datos en el formato que espera SQLAlchemy.

    Acepta también el formato `postgresql://…` que publica CloudNativePG en el
    Secret `<cluster>-app` (clave `uri`) y lo adapta al driver psycopg 3.
    """
    url = os.environ.get(
        "DATABASE_URL", "postgresql+psycopg://mercado:mercado@localhost:5432/mercado"
    )
    for prefijo in ("postgresql://", "postgres://"):
        if url.startswith(prefijo):
            return "postgresql+psycopg://" + url.removeprefix(prefijo)
    return url


# Número de filas por página en los listados
PAGE_SIZE = int(os.environ.get("MERCADO_PAGE_SIZE", "25"))
