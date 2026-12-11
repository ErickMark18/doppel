# syntax=docker/dockerfile:1
# Imagen de doppel-anon: motor de anonimización (necesita pg_dump y psql 18).
# Lleva dentro la política del mismo commit en /policy/doppel.yaml (ADR-017).
# Se construye con un contexto adicional «policy» que contiene doppel.yaml:
#   docker build --build-context policy=../.. tools/doppel-anon

FROM ghcr.io/astral-sh/uv:0.11.24 AS uv

FROM python:3.14.11-slim-trixie AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

FROM python:3.14.11-slim-trixie AS runtime
# Debian trixie trae el cliente 17, que no puede volcar un servidor 18: se
# instala el 18 desde el repositorio oficial de PostgreSQL (PGDG).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
       https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt trixie-pgdg main" \
       > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-18 \
    && apt-get purge -y curl && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --system --uid 10001 --no-create-home doppel
COPY --from=build /app/.venv /app/.venv
COPY --from=policy doppel.yaml /policy/doppel.yaml
ENV PATH="/app/.venv/bin:/usr/lib/postgresql/18/bin:$PATH" PYTHONUNBUFFERED=1
USER 10001
ENTRYPOINT ["doppel-anon"]
