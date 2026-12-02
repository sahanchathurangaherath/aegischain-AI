FROM python:3.12-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
COPY libs/aegis-py-common /libs/aegis-py-common
COPY services/__SERVICE_DIR__/pyproject.toml services/__SERVICE_DIR__/uv.lock* ./
RUN uv sync --no-dev

FROM python:3.12-slim
RUN useradd --create-home --uid 1000 app
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /libs/aegis-py-common /libs/aegis-py-common
COPY --chown=app:app services/__SERVICE_DIR__ .
USER app
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2"]
