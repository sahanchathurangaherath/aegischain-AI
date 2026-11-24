# 02 — Tech Stack & Hybrid Windows + WSL2 Docker Setup

> **Goal:** Document what `aegischain-AI` currently uses, what needs to change to run a **local microservices stack smoothly on Windows + WSL2 (Ubuntu) Docker**, and what additions are required for the **AI & MLOps layer** — with zero cloud cost during development.

---

## 1. Tech Stack Evolution: Current vs. Target Microservices

| Layer | Currently in `aegischain-AI` | Target for AegisChain Microservices (Local WSL2) | Why the Change? |
|---|---|---|---|
| **Language & Packaging** | Python 3.12 + `uv` (`uv.lock`) | **Keep** Python 3.12 + `uv` (one `pyproject.toml` per service + editable `aegis-py-common`) | Fast, deterministic builds across multiple Dockerfiles. |
| **ERP Backend** | Single Django 5 + DRF + `drf-spectacular` (`erp_core`) | **3+ Independent Django 5 + DRF Services** (`platform-core`, `cms`, `ems`) | Fault isolation; exact 1-to-1 match with ORIGIN. |
| **Authentication** | DRF Token Auth (static `ERP_API_TOKEN`) | **RS256 JWT (`PyJWT` + `cryptography`)** minted by `platform-core-service` + cached JWKS public key | Microservices verify tokens locally without calling `platform-core` on every request; carries `tenant_id`, `branch_id`, `dept_ids`, `roles`, `entitlements`. |
| **Database** | Single PostgreSQL 16 (`pgvector`) with default `public` schema | **Central PostgreSQL 16 (`pgvector`) + Schema-per-Service** (`core`, `cms`, `ems`, `ai`) + **PgBouncer** | Enforces strict service ownership (`search_path`, least-privilege DB users, `FORCE RLS`, `security_invoker` views) while keeping RAM usage low on a local laptop. |
| **Event Bus / Async** | Raw SQL polling of `core_outboxevent` by `ai_worker` | **Transactional Outbox per service + RabbitMQ (Topic Exchange + DLQ) + Celery** | Eliminates cross-schema SQL polling; enables clean CMS ↔ EMS handoffs AND ERP → AI event fan-in. |
| **Cache & Locks** | None | **Redis 7** (logical DBs or 2 lightweight containers: `noeviction` for idempotency/revocation, `allkeys-lru` for RBAC cache) | Fast RBAC/JWKS caching, `Idempotency-Key` deduplication for scans/AI retries, Celery result backend. |
| **Object Storage** | Local disk / none | **MinIO** (S3-compatible container) | Stores CAD markers (CMS), embroidery artworks & QC photos (EMS), SOP PDFs (RAG), and MLflow model artifacts. |
| **API Gateway & Docs** | Direct ports (`:8000`, `:8001`, `:8003`) | **Caddy API Gateway + Unified Swagger UI (`swaggerapi/swagger-ui`)** at `http://localhost/docs` | Single entry point (`/api/v1/<svc>/*`), `X-Correlation-ID` injection, and **one Swagger dropdown** for all services without building a frontend. |
| **AI Orchestrator** | FastAPI (`aegis_ai`) + `aegis_ai/events/worker.py` | **FastAPI (`ai-orchestrator-service`) + Alembic (`ai` schema) + `ai-worker`** | Moves AI tables (`Assessment`, `Deliberation`, `SupplierProfile`, `ApprovalRequest`, `pgvector` embeddings) out of Django into the `ai` schema. |
| **Tool Layer (MCP)** | `mcp/erp_mcp_server.py` (`stdio` only) | **`mcp-gateway-service` (FastMCP over Streamable HTTP/SSE)** | Allows Dockerized `ai-orchestrator` and `ai-worker` to call permission-scoped ERP tools over HTTP with circuit breakers. |
| **Local LLM Runtime** | Configurable `LLMProvider` | **Ollama running natively on Windows GPU**, reached from WSL2 Docker via `host.docker.internal:11434` | Zero API cost, fast GPU inference on Windows host while services stay isolated in WSL2 Linux containers. |
| **ML Inference & MLOps** | FastAPI (`ml/serving`) + LightGBM/Polars/scikit-learn | **Keep `ml-inference-service`**, add **`mapie`** (CQR intervals), **`pandera`** (data contracts), **`or-tools`** (RSMS/Auto-Plan v2), **`mlflow`** + **`evidently`** (under `--profile mlops`) | Production-grade Champion/Challenger model registry, drift monitoring, and constraint optimization. |
| **Observability** | `structlog` + `prometheus_client` | **Keep both**, add **OpenTelemetry + Langfuse + Grafana/Loki** (under `--profile obs`, off by default to save RAM) | End-to-end distributed tracing across ERP → RabbitMQ → AI → ML when debugging. |
| **Quality & Contract Gates** | `ruff`, `mypy`, `pytest`, `respx`, `trivy` | **Add `django-migration-linter`, `oasdiff` (OpenAPI breaking-change check), `detect-secrets`** | Prevents table-locking migrations and accidental API contract breaks between services. |

---

## 2. Running Smoothly in Your Hybrid Windows + WSL2 (Ubuntu) Docker Setup

Running microservices across **Windows (IDE, Postman/Browser, Ollama GPU)** and **WSL2 Ubuntu (Docker Engine / Containers)** has 5 well-known traps. Follow these rules from Day 1 to avoid slowness and networking bugs:

### Rule 1: Keep the Repo & Docker Volumes Inside the WSL2 Linux Filesystem (CRITICAL)
- **Trap:** Storing code in `C:\Users\sahan\Desktop\...` and bind-mounting `/mnt/c/...` into WSL2 Linux containers goes through the 9P filesystem bridge — making Django `runserver`/`pytest`/`uv sync` **5× to 10× slower** and breaking file-watcher auto-reload.
- **Solution:**
  - **Best:** Clone/keep your active dev workspace inside WSL2 (`~/projects/aegischain-AI`) and open it from Windows using **VS Code / Antigravity Remote-WSL**.
  - **If keeping files on `C:\`:** Never bind-mount `C:\` for PostgreSQL, Redis, RabbitMQ, or `.venv` directories! Always use **Docker named volumes** (`pg_data:/var/lib/postgresql/data`) and build images with `COPY` rather than live-mounting `.venv`.

### Rule 2: Cap WSL2 Memory & Use Docker Compose Profiles
Running 12+ containers at once can exhaust laptop RAM.
1. Create `C:\Users\sahan\.wslconfig` on Windows:
   ```ini
   [wsl2]
   memory=8GB
   processors=4
   swap=4GB
   ```
2. Split Compose into **profiles** so you only run what you are actively coding:
   - `make up-core` → Postgres, PgBouncer, Redis, RabbitMQ, Caddy, Swagger Hub, `platform-core`, `cms`, `ems` (~1.8 GB RAM).
   - `make up-ai` → adds `ai-orchestrator`, `ai-worker`, `mcp-gateway`, `ml-inference` (~1.2 GB RAM).
   - `make up-mlops` → adds `mlflow`, `minio` (only when training/registering models).
   - `make up-obs` → adds `prometheus`, `grafana`, `langfuse` (only when profiling traces).

### Rule 3: Connecting WSL2 Docker Containers to Windows-Hosted Tools (e.g., Ollama / Postman)
- **Windows Browser / Postman → WSL2 Docker:** Works directly via `http://localhost/...` (WSL2 forwards localhost ports automatically):
  - Unified Swagger UI: `http://localhost/docs`
  - API Gateway: `http://localhost/api/v1/{core,cms,ems,ai,ml}/`
  - RabbitMQ Management UI: `http://localhost:15672`
  - PgBouncer (for DBeaver/DataGrip on Windows): `localhost:6432`
- **WSL2 Docker Container → Ollama on Windows GPU:**
  1. On Windows, set user environment variable `OLLAMA_HOST=0.0.0.0:11434` and restart Ollama.
  2. In `docker-compose.ai.yml`, add to `ai-orchestrator` and `ai-worker`:
     ```yaml
     extra_hosts:
       - "host.docker.internal:host-gateway"
     environment:
       LLM_BASE_URL: "http://host.docker.internal:11434"
     ```

### Rule 4: Line Endings (`LF` vs `CRLF`) on Windows + WSL2
- Shell scripts (`entrypoint.sh`, `seed-rbac.sh`) edited on Windows with `CRLF` fail inside Linux containers with `exec: /bin/sh^M: no such file or directory`.
- Add a `.gitattributes` file at the repo root:
  ```gitattributes
  *.sh text eol=lf
  *.py text eol=lf
  *.sql text eol=lf
  *.yml text eol=lf
  Dockerfile* text eol=lf
  ```

### Rule 5: PgBouncer + Django Settings (Mandatory for Schema-per-Service)
In every Django service's `config/settings/base.py`:
```python
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["DB_NAME"],       # aegis_db
        "USER": os.environ["DB_USER"],       # core_usr / cms_usr / ems_usr
        "PASSWORD": os.environ["DB_PASSWORD"],
        "HOST": os.environ.get("DB_HOST", "pgbouncer"),
        "PORT": os.environ.get("DB_PORT", "6432"),
        "CONN_MAX_AGE": 0,                   # Required with PgBouncer transaction pooling
        "DISABLE_SERVER_SIDE_CURSORS": True, # Prevents cursor errors in transaction mode
        "OPTIONS": {
            "options": f"-c search_path={os.environ['DB_SCHEMA']},core -c statement_timeout=10000"
        },
    }
}
```
> [!TIP]
> For running `manage.py migrate`, point `MIGRATION_DB_HOST=postgres` (port `5432`, bypassing PgBouncer) using `<svc>_migrator` credentials so DDL locks and `SET search_path` work cleanly.

---

## 3. Unified Swagger Hub Configuration (Zero-Frontend API Control Center)

Place `infra/swagger-hub/swagger-config.json` and serve it via Caddy at `http://localhost/docs`:

```json
{
  "urls": [
    { "name": "1. Platform Core (Auth, Org, RBAC, Order Book)", "url": "/api/v1/core/schema/" },
    { "name": "2. CMS — Cutting, RSMS & Lay/Panel QC",          "url": "/api/v1/cms/schema/" },
    { "name": "3. EMS — Embellishment, Auto-Plan & WIP",        "url": "/api/v1/ems/schema/" },
    { "name": "4. AI Orchestrator (Agents, Chat, Approvals)",   "url": "/api/v1/ai/openapi.json" },
    { "name": "5. ML Inference (Forecast & Risk Scoring)",      "url": "/api/v1/ml/openapi.json" }
  ]
}
```

With this single config, you open **one URL (`http://localhost/docs`)** in your Windows browser, switch between all 5 microservices from the top-right dropdown, paste a Bearer JWT token into **Authorize**, and test every endpoint end-to-end.
