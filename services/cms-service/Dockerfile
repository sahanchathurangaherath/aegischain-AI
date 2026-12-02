FROM python:3.12-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /workspace/services/cms-service
COPY libs/aegis-py-common /workspace/libs/aegis-py-common
COPY services/cms-service/pyproject.toml services/cms-service/uv.lock* ./
RUN uv sync --no-dev

FROM python:3.12-slim
RUN useradd --create-home --uid 1000 app
WORKDIR /workspace/services/cms-service
COPY --from=builder /workspace/services/cms-service/.venv ./.venv
COPY --from=builder /workspace/libs/aegis-py-common /workspace/libs/aegis-py-common
COPY --chown=app:app services/cms-service .
USER app
ENV PATH="/workspace/services/cms-service/.venv/bin:$PATH"
EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2"]
