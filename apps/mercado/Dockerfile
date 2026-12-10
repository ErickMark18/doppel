# syntax=docker/dockerfile:1
# Imagen de mercado en dos etapas: build (uv + dependencias) y runtime (solo el venv).

FROM ghcr.io/astral-sh/uv:0.11.24 AS uv

FROM python:3.14.11-slim-trixie AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Primero solo las dependencias: esta capa se reutiliza mientras no cambie uv.lock
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

FROM python:3.14.11-slim-trixie AS runtime
RUN useradd --system --uid 10001 --no-create-home mercado
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini ./
COPY alembic ./alembic
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
ARG MERCADO_VERSION=dev
ENV MERCADO_VERSION=${MERCADO_VERSION}
USER 10001
EXPOSE 8000
# Migraciones: python -m mercado.migrate
CMD ["uvicorn", "mercado.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
