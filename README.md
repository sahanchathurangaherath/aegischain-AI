# 🛡️ AegisChain

> **AI-Ready, Multi-Tenant Microservices ERP & Supply Chain Intelligence Platform**

[![Python](https://img.shields.io/badge/Python-3.12+-3776AB.svg)](https://www.python.org/downloads/)
[![Django](https://img.shields.io/badge/Django-5.0+-092E20.svg)](https://www.djangoproject.com/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16%20%2B%20pgvector-336791.svg)](https://www.postgresql.org/)
[![RabbitMQ](https://img.shields.io/badge/RabbitMQ-3.13-FF6600.svg)](https://www.rabbitmq.com/)
[![LightGBM](https://img.shields.io/badge/ML-LightGBM%20%2B%20CQR-brightgreen.svg)](https://lightgbm.readthedocs.io/)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## 🎯 Overview

**AegisChain** is a backend-first, multi-tenant **Microservices ERP + AI/MLOps platform** designed for apparel manufacturing and supply chain execution. It combines strict database schema & row-level tenant isolation with event-driven cross-department handoffs, permission-aware multi-agent AI reasoning, and calibrated quantile ML forecasting.

### Core Capabilities
- **Strict Multi-Tenant Isolation:** Schema-per-service PostgreSQL 16 (`core`, `cms`, `ems`, `ai`), least-privilege runtime (`*_usr`) vs. migration (`*_migrator`) DB roles, fail-closed `FORCE ROW LEVEL SECURITY` via PgBouncer-safe `SET LOCAL`, and column-level grants protecting commercial margins (`unit_fob_usd`).
- **Operational ERP Microservices:**
  - **Platform Core (`core`):** Company → Branch → Department hierarchy, subscription module entitlements, fine-grained RBAC, RS256 JWT + JWKS, and the Shared Order Book.
  - **CMS (`cms`):** Fabric Rolls, Roll Inspections, immutable `RollLedger`, CAD Markers, **RSMS v1** roll/lay optimizer, Cut Orders (optimistic locking), Lay & Panel QC, Recut tracking, and Global Bundle ID + QR/barcode minting.
  - **EMS (`ems`):** Embellishment Vendors, Templates, Developments with MinIO SigV4 presigned artwork uploads, Auto-Plan & Sending Plans, Supplier WIP, Redis-backed idempotent Mobile Scans, GRN reconciliation, and QC inspections.
- **Permission-Aware AI & MCP Gateway:** Multi-agent supervisor (`CuttingRiskAgent`, `RSMSAdvisorAgent`, `EMSVendorRiskAgent`, `AegisSupervisor`) routing read-only ERP queries through `mcp-gateway-service` (Streamable HTTP/SSE + RS256 JWT forwarding + stateful circuit breakers) with graceful `degraded=True` partial-outage survival and Human-in-the-Loop (HITL) draft approvals.
- **Calibrated MLOps & Observability:** LightGBM Quantile + Split Conformalized Quantile Regression (CQR `q10`/`q50`/`q90`) with Champion (`Production`) & Shadow Challenger (`Staging`) scoring, Pandera data contracts, PSI/KS drift checks, MLflow + MinIO S3, Prometheus, Grafana, Loki, and Langfuse.

---

## 🏗️ High-Level Microservices Architecture

```mermaid
flowchart TB
    Client["Swagger Hub / Postman / Clients\nhttp://localhost/docs"] --> Caddy["Caddy 2 API Gateway (:80)\nPreserves/Mints X-Correlation-ID"]

    Caddy --> Core["platform-core-service (:8000)\nSchema: core | User: core_usr"]
    Caddy --> CMS["cms-service (:8000)\nSchema: cms | User: cms_usr"]
    Caddy --> EMS["ems-service (:8000)\nSchema: ems | User: ems_usr"]
    Caddy --> AI["ai-orchestrator (:8001)\nSchema: ai | User: ai_usr"]
    Caddy --> MCP["mcp-gateway (:8004)\nHTTP/SSE + RBAC + Circuit Breaker"]
    Caddy --> ML["ml-inference (:8003)\nLightGBM + CQR Champion/Shadow"]

    Core --> PgB["PgBouncer (:6432)\nTransaction Pooling"]
    CMS --> PgB
    EMS --> PgB
    AI --> PgB
    PgB --> PG[("PostgreSQL 16 + pgvector\nSchemas: core, cms, ems, ai\nFORCE RLS")]

    CMS -- "Outbox -> aegis.events" --> RMQ[("RabbitMQ\ncms.events.q / ems.events.q / ai.events.q / DLQ")]
    EMS -- "Outbox -> aegis.events" --> RMQ
    RMQ --> EMSW["ems-worker\n(cms.bundle.ready_for_ems.v1)"]
    RMQ --> AIW["ai-worker\n(System 1 Reflex Assessments)"]

    EMS --> Redis[("Redis 7\nIdempotency-Key")]
    EMS -. "SigV4 Presigned PUT" .-> MinIO[("MinIO S3\nArtwork & MLflow Artifacts")]

    AI --> MCP
    MCP --> Caddy
    AI --> ML
    AI -. "Optional LLM Synthesis" .-> Ollama["Host Ollama (:11434)"]
```

---

## 🔄 Cross-Department Handoff & AI Synthesis Flow

```mermaid
sequenceDiagram
    participant Sup as Cutting Supervisor (CMS)
    participant CMS as cms-service
    participant MQ as RabbitMQ (aegis.events)
    participant EMSW as ems-worker
    participant EMS as ems-service
    participant AI as ai-orchestrator
    participant MCP as mcp-gateway
    participant ML as ml-inference

    Sup->>CMS: POST /api/v1/cms/bundles/{id}/dispatch-ems/
    CMS->>MQ: Publish cms.bundle.ready_for_ems.v1 (Outbox)
    MQ->>EMSW: Deliver to ems.events.q
    EMSW->>EMS: Create SupplierWIPBundle (AWAITING_INTAKE)

    Sup->>AI: POST /api/v1/ai/ask ("Why is SO-2026-221 at risk?")
    AI->>MCP: GET /tools (forwards caller RS256 JWT + X-Correlation-ID)
    MCP-->>AI: Permitted read-only ERP tools only
    AI->>MCP: Parallel tool calls (Order Book, CMS Lay QC, RSMS, EMS WIP)
    MCP-->>AI: Scoped live data (or degraded=True if a service is down)
    AI->>ML: POST /api/v1/ml/predict/{cms-wastage,ems-turnaround}
    ML-->>AI: Calibrated q10 / q50 / q90 quantiles (+ async Shadow log)
    AI-->>Sup: 360° Grounded Risk Synthesis + Citations + Draft HITL Approval
```

---

## 🔐 Multi-Tenant Security & Isolation Flow

```mermaid
flowchart LR
    Req["HTTP Request + Bearer RS256 JWT"] --> Auth["JWKS Signature + iss/aud Verification"]
    Auth --> Ent["HasModuleEntitlement\n(403 MODULE_NOT_ENTITLED)"]
    Ent --> RBAC["HasBranchDeptPermission\n(Department = RBAC Scope)"]
    RBAC --> RLS["rls_scope() inside transaction.atomic()\nSET LOCAL app.tenant_id"]
    RLS --> PG["PostgreSQL 16 FORCE RLS\n+ security_invoker Views\n+ Column-Level Grants (No unit_fob_usd)"]
```

---

## 📁 Repository Structure

```text
aegischain-AI/
├── libs/
│   └── aegis-py-common/            # Shared RS256 auth, RBAC, RLS, Outbox, structlog, health views
├── services/
│   ├── platform-core-service/      # Schema: core — Auth, Org, Entitlements, RBAC, Order Book
│   ├── cms-service/                # Schema: cms  — Rolls, Ledger, Markers, RSMS v1, QC, Bundles
│   ├── ems-service/                # Schema: ems  — Vendors, Dev, Auto-Plan, Scans, WIP, GRN, QC
│   └── _template-service/          # Scaffold template for new ERP services (`make new-service`)
├── ai-services/
│   ├── mcp-gateway-service/        # Permission-filtered HTTP/SSE ERP tool gateway + circuit breaker
│   ├── ai-orchestrator-service/    # Schema: ai — Multi-agent supervisor, HITL approvals, ai-worker
│   └── ml-inference-service/       # LightGBM + CQR Champion/Shadow serving + /metrics
├── ml-pipelines/
│   ├── data/                       # Synthetic CMS/EMS dataset generators
│   ├── features/                   # Pandera data contracts
│   ├── models/                     # LightGBM quantile + Split-CQR calibration
│   ├── training/                   # Champion/Challenger training + MLflow/MinIO registration
│   ├── eval/                       # PSI + KS feature drift detector
│   └── agent_evals/                # Golden-set + prompt-injection & RBAC red-team suite
├── infra/
│   ├── compose/                    # Modular Docker Compose files (base, erp, ai, mlops, obs)
│   ├── gateway/Caddyfile           # Single :80 gateway + X-Correlation-ID preservation
│   ├── swagger-hub/                # Unified 6-service Swagger UI config
│   ├── postgres/                   # Schema init, column-level views, FORCE RLS SQL, PgBouncer
│   ├── rabbitmq/                   # Exchanges, queues, DLX/DLQ bindings
│   ├── observability/              # Prometheus, Loki, Grafana auto-provisioned datasources
│   └── scripts/check-schemas.sh    # Automated DB schema & column isolation verifier
├── tools/
│   ├── scaffold/new_service.py     # New microservice generator
│   └── checks/verify_phase3_gate.py# 7-point live Pre-Release Readiness Gate
└── docs/
    ├── ARCHITECTURE_AND_DEVELOPER_GUIDE.md  # Full file-by-file logic & developer playbook
    └── microservices/                       # Architecture specs, RBAC guide & transfer checklist
```

---

## 🚀 Quick Start (WSL2 / Linux / macOS Docker Engine)

### Prerequisites
- Docker & Docker Compose v2
- Python 3.12+ & [`uv`](https://docs.astral.sh/uv/)

### 1. Configure Environment & Start Stack
```bash
git clone https://github.com/sahanchathurangaherath/aegischain-AI.git
cd aegischain-AI
cp -n .env.example .env

# Daily development stack (Infra + Core + CMS + EMS + AI + MCP + ML Inference)
# Automatically runs *-migrate init jobs, applies FORCE RLS SQL, and seeds demo RBAC data
make up

# Optional: Full stack including MLflow + Prometheus + Grafana + Loki + Langfuse
make up-all
```

### 2. Local Service Endpoints

| Service | URL | Credentials / Notes |
| :--- | :--- | :--- |
| **Unified Swagger UI (All 6 Services)** | `http://localhost/docs` | Single OpenAPI hub via Caddy `:80` |
| **RabbitMQ Management** | `http://localhost:15672` | `aegis_mq` / `change_me_rabbitmq_pass` |
| **MinIO Console** | `http://localhost:9001` | `aegis_minio` / `change_me_minio_pass` |
| **MLflow UI** *(`--profile mlops`)* | `http://localhost:5000` | Backed by MinIO S3 (`s3://mlflow-artifacts/`) |
| **Prometheus / Grafana / Langfuse** *(`--profile obs`)* | `:9090` / `:3001` / `:3002` | Grafana: `admin` / `admin` |

### 3. Demo Personas (Seeded Automatically — Password: `Test@1234`)
- `admin@acme.local` — Acme Apparel Tenant Admin (entitled: `core, cms, ems, ai`)
- `cutting.sup@acme.local` — Katunayake Cutting Supervisor
- `ems.plan@acme.local` — Katunayake Embellishment Planner
- `sewing.op@acme.local` — Sewing Operator (no Core Org / no AI access)
- `finishing.view@acme.local` — Finishing Viewer (AI restricted to `core_get_order_book` only)
- `cutting.sup@beta.local` — Beta Garments Cutting Supervisor (`core, cms` ONLY — `403` on `ems` & `ai`, `0` Acme rows visible)

---

## 🧪 Running Tests, Security Checks & AI Evals

```bash
# Run all unit tests across shared lib, ERP services, AI/MCP/ML services & ml-pipelines
make test

# Verify PostgreSQL schema isolation & commercial unit_fob_usd column denial
make check-schemas

# Run live 7-point Readiness Gate (Gateway, RLS, Entitlements, RBAC, AI, ML Shadow)
make verify-gate

# Run live Golden-Set & Prompt-Injection Red-Team Evals
make test-evals

# Retrain LightGBM + CQR Champion & Challenger models
make train-ml
```

---

## 📚 Documentation

- **[Architecture, File-Level Logic & Developer Playbook](docs/ARCHITECTURE_AND_DEVELOPER_GUIDE.md)** — Complete breakdown of every folder/file, tech stack, Docker Compose profiles, and step-by-step guide to adding new microservices, events, MCP tools, and ML models.
- **[Microservices Design Pack](docs/microservices/)** — File structure, WSL2 Docker setup, CMS/EMS AI agent design, multi-tenant RBAC guide, implementation plan, and transfer checklist.

---

## 📝 License

Licensed under the MIT License — see [LICENSE](LICENSE) for details.
