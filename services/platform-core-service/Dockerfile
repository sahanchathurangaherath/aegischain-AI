FROM python:3.12-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /workspace/services/platform-core-service
COPY libs/aegis-py-common /workspace/libs/aegis-py-common
COPY services/platform-core-service/pyproject.toml services/platform-core-service/uv.lock* ./
RUN uv sync --no-dev

FROM python:3.12-slim
RUN useradd --create-home --uid 1000 app
WORKDIR /workspace/services/platform-core-service
COPY --from=builder /workspace/services/platform-core-service/.venv ./.venv
COPY --from=builder /workspace/libs/aegis-py-common /workspace/libs/aegis-py-common
COPY --chown=app:app services/platform-core-service .
RUN mkdir -p /tmp/aegis_jwt_keys && chown app:app /tmp/aegis_jwt_keys
USER app
ENV PATH="/workspace/services/platform-core-service/.venv/bin:$PATH"
EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2"]
