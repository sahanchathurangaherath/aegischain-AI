# AegisChain — AI-Ready Microservices & MLOps Architecture Blueprint

> **Purpose:** Answers how to migrate **AegisChain** from a Django monolith (`erp_core`) to the exact **Microservices + Central PostgreSQL (Schema-per-Service)** architecture designed for **ORIGIN** (rebranded as **AegisChain**), clarifies whether the **AI Layer (`aegis_ai`, `mcp`)** and **MLOps (`ml`)** should also become microservices, details every **challenge & concrete solution**, and provides a **backend-first (Swagger/OpenAPI-managed)** monorepo layout and phased migration plan.
>
> **Companion Reference:** Mirrors ORIGIN v2.2 (`docs-microservices/`) + ADR 0001, adapted for **AegisChain** without a heavy frontend.
> **Date:** 2026-11-24

---

## 1. Executive Answers to Your Questions

### Q1. Should I adopt ORIGIN's Microservices ERP Core in AegisChain (renamed to AegisChain, backend-only)?
**Yes — this is a high-leverage move for both projects.**
- You get **one shared architectural muscle memory**: building `platform-core-service`, schema-per-service PostgreSQL (`aegis_db`), `aegis-py-common`, PgBouncer, RLS views, and RabbitMQ/Outbox in AegisChain directly trains you for ORIGIN.
- Because you are **skipping the heavy Next.js frontend** in AegisChain and managing everything through **Swagger UI / OpenAPI 3 (`drf-spectacular` + FastAPI `/docs`)**, you eliminate ~50% of UI boilerplate and can focus 100% on **distributed backend engineering, AI agents, and MLOps**.
- You can even plug ORIGIN's `cms-service` (Cutting) and `ems-service` (Embellishment) into AegisChain later as additional domain services using the exact same template (`_template-service`).

### Q2. Do I ALSO need to convert the AI Layer and MLOps parts into microservices?
**Short answer: Split by *runtime profile and lifecycle*, NOT by individual agent or ML script.**

| Component in Current `aegischain-AI` | Convert to Microservice? | Target Service / Pattern | Why? |
|---|---|---|---|
| **ERP Core (`erp_core`: `core`, `inventory`, `procurement`, `sales`, `documents`)** | **Yes** (Domain Microservices) | `platform-core-service`, `inventory-service`, `procurement-service`, `sales-service` *(+ optional `cms-service`, `ems-service` for ORIGIN practice)* | Fault isolation, independent deploys, matches ORIGIN's schema-per-service model. |
| **AI Agent Layer (`aegis_ai`: System 1, System 2, Inventory/Forecast/SupplierRisk Agents, Supervisor, Guardrails, Prompt Registry)** | **Keep as ONE AI Microservice** (+ its worker replica) | `ai-orchestrator-service` (FastAPI API + `ai-worker` process from the same image) | **Do NOT split each agent into its own microservice.** Agents share a blackboard/context window and run tight reasoning loops; network-splitting agents adds latency, serialization bugs, and debugging pain for zero gain. |
| **MCP Server (`mcp/erp_mcp_server.py`)** | **Yes — Lightweight Tool Gateway Service** | `mcp-gateway-service` (FastMCP over Streamable HTTP/SSE) | Acts as the single permission-aware tool facade over all ERP microservices so AI agents never hardcode service URLs or touch ERP DBs directly. |
| **ML Model Serving (`ml/serving/app.py`)** | **Yes — Separate Microservice** *(already on port 8003)* | `ml-inference-service` (FastAPI + LightGBM/CQR + Shadow Challenger) | Heavy numerical dependencies (`polars`, `lightgbm`, `mapie`), CPU-bound inference, and Champion/Challenger deployments have a completely different scaling and release cycle than Django or LLM orchestration. |
| **MLOps Training, Backtesting, Drift, Outcome Joins & Evals (`ml/models`, `ml/eval`, `aegis_ai/tests/evals`)** | **NO — Keep as Batch Jobs / Pipelines** | Scheduled jobs (Celery Beat / Cron / GitHub Actions / Docker job containers) | Training, weekly Evidently drift checks, nightly outcome joins, and golden-set evals are **finite batch workloads**, not always-on HTTP APIs. |
| **MLOps & Observability Stack (MLflow, MinIO, Langfuse, Prometheus, Grafana)** | **NO — Platform Infra Services** | Off-the-shelf containers under Docker Compose profiles (`--profile mlops`, `--profile obs`) | Infrastructure tools, not custom microservices you write or maintain. |

> [!IMPORTANT]
> **Golden Rule of AI Microservices:**
> Separate **Transactional ERP Services** (Django), **Agentic Orchestration** (FastAPI + Worker), **ML Inference** (FastAPI), and **Tool Access** (MCP Gateway). **Never** make one microservice per agent (`inventory-agent-svc`, `forecast-agent-svc`) — that creates a slow, brittle distributed monolith.

---

## 2. Target System Architecture (AegisChain v3 — Backend-First)

AegisChain adopts ORIGIN's **Central HA PostgreSQL (`aegis_db`) with Schema-per-Service** (ADR 0001), adding a dedicated **`ai` schema** owned exclusively by `ai-orchestrator-service` (so `Assessment`, `Deliberation`, `SupplierProfile`, `ApprovalRequest`, and `pgvector` embeddings move **out** of Django's `erp_core`).

```mermaid
flowchart TB
    subgraph Clients["API Clients & Developers (No Heavy Frontend)"]
        DEV["Developers / QA / Ops<br/>Unified Swagger UI & Scalar Portal"]
        EXT["External Systems / QR Scanners<br/>REST API & Webhooks"]
    end

    subgraph Edge["Edge & Unified API Gateway"]
        GW["Caddy API Gateway<br/>TLS · Routing · Rate Limit · X-Correlation-ID<br/>/docs -> Unified Swagger Aggregator"]
    end

    subgraph ERP["AegisChain ERP Microservices (Django 5 + DRF + drf-spectacular)"]
        CORE["platform-core-service<br/>schema: core<br/>Auth (core.users) · Tenants · Branches<br/>Depts · Entitlements · RBAC · Master/Order Book"]
        INV["inventory-service<br/>schema: inventory<br/>Products · Warehouses · Balances<br/>QR Scan Movements · Ledgers"]
        PROC["procurement-service<br/>schema: procurement<br/>Suppliers · Purchase Orders · Shipments"]
        SALES["sales-service<br/>schema: sales<br/>Sales Orders · Demand History"]
        OPT["Optional ORIGIN Practice Services<br/>cms-service (schema: cms)<br/>ems-service (schema: ems)"]
    end

    subgraph AI["AI & ML Microservices (FastAPI / FastMCP)"]
        AI_API["ai-orchestrator-service<br/>schema: ai<br/>System 1 Reflex · System 2 Deliberate<br/>Agents · Guardrails · Prompt Registry"]
        AI_WRK["ai-worker (same image)<br/>Consumes ERP Events · Runs Reflex/Deliberation<br/>Updates Episodic & Entity Memory"]
        MCP["mcp-gateway-service<br/>FastMCP (HTTP/SSE)<br/>Permission-Aware Tool Facade"]
        ML_SRV["ml-inference-service<br/>LightGBM + CQR Quantiles<br/>Champion / Challenger Shadow Scoring"]
    end

    subgraph Async["Messaging, Cache & Storage"]
        MQ(("RabbitMQ<br/>Topic Exchanges + DLQ<br/>ERP <-> ERP & ERP -> AI Events"))
        RD[("Redis 7<br/>Sessions / RBAC Cache<br/>Idempotency Keys · Locks")]
        S3[("MinIO / S3<br/>SOP Docs · ML Artifacts · Exports")]
    end

    subgraph DB["Single Central Database (PostgreSQL 16 + pgvector + PgBouncer)"]
        PGB["PgBouncer<br/>Per-Service Pool Limits & Timeouts"]
        subgraph AEGISDB["aegis_db (Schema-per-Service)"]
            SC_CORE[("core<br/>RW: core_usr<br/>RO views: all services")]
            SC_DOM[("inventory / procurement / sales<br/>(+ cms / ems)<br/>RW: own service user ONLY")]
            SC_AI[("ai (+ pgvector)<br/>RW: ai_usr ONLY<br/>assessments · deliberations<br/>supplier_profiles · embeddings")]
        end
    end

    subgraph Batch["Batch MLOps & Observability (Compose Profiles)"]
        MLOPS["Batch Jobs (Cron / CI)<br/>Training · Backtest · Drift (Evidently)<br/>Nightly Outcome Join · AI Evals"]
        INFRA["MLflow · Langfuse · Prometheus · Grafana"]
    end

    DEV & EXT --> GW
    GW -->|"/api/v1/core/*"| CORE
    GW -->|"/api/v1/inventory/*"| INV
    GW -->|"/api/v1/procurement/*"| PROC
    GW -->|"/api/v1/sales/*"| SALES
    GW -.->|"/api/v1/{cms,ems}/*"| OPT
    GW -->|"/api/v1/ai/*"| AI_API
    GW -->|"/api/v1/ml/*"| ML_SRV

    CORE & INV & PROC & SALES & OPT --> PGB
    AI_API & AI_WRK --> PGB
    PGB --> SC_CORE & SC_DOM & SC_AI

    CORE & INV & PROC & SALES & AI_API --> RD
    INV & PROC & SALES & OPT -->|"Outbox -> Publish"| MQ
    MQ -->|"Consume Domain Events"| AI_WRK
    AI_API & AI_WRK -->|"Tool Calls (with Tenant+User JWT)"| MCP
    MCP -->|"HTTP via Gateway / Internal"| GW
    AI_API & AI_WRK -->|"Forecast / Quantiles"| ML_SRV
    MLOPS -->|"Read Replica / Views"| PGB
    MLOPS --> S3 & INFRA
    ML_SRV --> S3
```

---

## 3. What Makes an ERP Microservice "AI-Ready"?

Converting `erp_core` into microservices is not just splitting Django apps into folders. To make every AegisChain (and ORIGIN) microservice **AI-ready from Day 1**, every service must implement **6 non-negotiable contracts**:

1. **Transactional Outbox + Versioned Domain Events:**
   - Every state change (`inventory.stock.scanned.v1`, `procurement.shipment.delayed.v1`, `cms.bundle.ready_for_ems.v1`) writes an event row into `<schema>.outbox_events` inside the **same `@transaction.atomic` block** as the business write, including `tenant_id`, `branch_id`, `correlation_id`, and `event_id`.
   - A lightweight relay publishes to RabbitMQ so `ai-worker` reacts automatically without polling 6 different database schemas directly.
2. **Versioned, RLS-Safe Read Views (or Read Endpoints) for AI & ML:**
   - Shared `core` views (e.g., `core.v_users_auth_v1`, `core.v_order_book_cms_v1`) and analytics views for ML features **must** be created `WITH (security_invoker = true, security_barrier = true)` and `FORCE ROW LEVEL SECURITY` on underlying tables so neither services nor AI agents can leak cross-tenant data.
3. **Contract-First OpenAPI 3 (`drf-spectacular`):**
   - Every endpoint has explicit request/response serializers, error schemas (`403`, `409`, `422`), and descriptions. This powers **both** your Swagger UI management workflow **and** automatic MCP tool schema generation.
4. **Zero-Trust Auth & Context Propagation (`aegis-py-common`):**
   - Every service verifies the short-lived RS256 JWT (cached JWKS public key) and enforces `Company (Tenant) -> Branch -> Department (RBAC Scope) -> Module Entitlement -> Permission` + `SET LOCAL app.tenant_id`.
   - AI tool calls pass the **requesting user's scoped token** (or a tenant-scoped service token with explicit `on_behalf_of` claims), never a superuser token.
5. **Idempotency & Optimistic Locking on All Writes:**
   - Every POST/action endpoint requires `Idempotency-Key` (essential for both shop-floor offline scans and AI agent retries) and uses `version` columns (`409 Conflict`) + `select_for_update()` with sorted IDs.
6. **Two-Phase Human-in-the-Loop (HITL) Write Boundary:**
   - AI agents get **read-only** ERP tools by default. Write actions (e.g., "Expedite PO", "Create Transfer", "Approve Cut Order") create a draft `ApprovalRequest` in `ai-orchestrator-service`; only an authenticated human clicking/calling `/approve` in Swagger/API executes the final ERP write with full audit logging.

---

## 4. Mapping Your Current `aegischain-AI` Codebase to Microservices

Here is the exact migration map from what you already built in `c:\Users\sahan\Desktop\project\aegischain-AI`:

| Current Location in `aegischain-AI` | Target Microservice / Location | Schema in `aegis_db` | Key Changes Needed |
|---|---|---|---|
| `erp_core/core/` (Auth, Users, Audit, Base Models) | `services/platform-core-service/` + `libs/aegis-py-common/` | `core` | Add `Company -> Branch -> Department -> Entitlement -> RBAC` and `OrderBook` views (matching ORIGIN). Move base mixins (`UUIDModel`, `TimeStampedModel`) into `aegis-py-common`. |
| `erp_core/core/models.py` (`Assessment`, `Deliberation`, `SupplierProfile`, `ApprovalRequest`) | **`ai-services/ai-orchestrator-service/`** | **`ai`** | **Decouple AI tables from Django!** Move AI memory/deliberation/approval models to `ai` schema (managed via Alembic/SQLAlchemy or raw SQL migrations owned by `ai-orchestrator-service`). |
| `erp_core/inventory/` | `services/inventory-service/` | `inventory` | Own `Product`, `Warehouse`, `InventoryBalance`, `StockMovement`, `inventory.outbox_events`. Expose `/api/v1/inventory/*` + Swagger. |
| `erp_core/procurement/` | `services/procurement-service/` | `procurement` | Own `Supplier`, `PurchaseOrder`, `Shipment`, `procurement.outbox_events`. Reference `product_id`/`warehouse_id` by UUID (no cross-schema FK). |
| `erp_core/sales/` | `services/sales-service/` | `sales` | Own `SalesOrder`, `SalesOrderLine`, `sales.outbox_events`. Expose demand history view/endpoint for `ml-inference-service`. |
| `erp_core/documents/` | `ai-services/ai-orchestrator-service/` (RAG / SOP store) | `ai` | SOP documents & `pgvector` embeddings belong in the `ai` schema, with files stored in MinIO/S3. |
| `aegis_ai/` (API + `events/worker.py`) | `ai-services/ai-orchestrator-service/` | `ai` | Replace direct SQL polling of `core_outboxevent` with RabbitMQ consumer; replace single `ERPClient` with `mcp-gateway-service` / gateway-routed client. |
| `mcp/erp_mcp_server.py` | `ai-services/mcp-gateway-service/` | *(stateless)* | Upgrade from local `stdio` to Streamable HTTP/SSE; route tool calls to `/api/v1/{inventory,procurement,sales,core}/*` with JWT forwarding. |
| `ml/serving/` | `ai-services/ml-inference-service/` | *(stateless)* | Keep as standalone FastAPI microservice; load Production & Staging models from MLflow/MinIO instead of in-memory globals. |
| `ml/data/`, `ml/features/`, `ml/models/`, `ml/eval/` | `ml-pipelines/` (Batch Jobs) | *(reads replica)* | Run as scheduled/CI jobs, not HTTP microservices. |
| *(New — Optional Practice)* | `services/cms-service/` & `services/ems-service/` | `cms`, `ems` | Scaffold using `make new-service` to practice ORIGIN's Cutting & Embellishment modules directly inside AegisChain! |

---

## 5. Challenges & Concrete Solutions

Below are the **8 biggest real-world challenges** you will hit when combining a Microservices ERP Core + AI Agents + MLOps — including **specific traps already present in your current codebase** — and exactly how to solve each one.

| # | Challenge | Why It Happens (and Where It Exists Today) | Concrete Solution |
|---|---|---|---|
| **1** | **AI Worker Directly Polling & Writing ERP Tables** | Right now, `aegis_ai/events/outbox_consumer.py` runs raw SQL against `core_outboxevent` and inserts into `core_assessment` inside Django's schema. With microservices, there is no single `core_outboxevent` table, and cross-schema writes break isolation. | Move `Assessment`, `Deliberation`, `SupplierProfile`, and `ApprovalRequest` into the **`ai` schema** (owned by `ai-orchestrator-service` / `ai_usr`). Have each ERP service relay its own `<schema>.outbox_events` to **RabbitMQ**, and have `ai-worker` consume from RabbitMQ with idempotency on `event_id`. |
| **2** | **Single Static `ERP_API_URL` & God-Mode Token in `ERPClient`** | `aegis_ai/services/erp_client.py` calls one `http://erp:8000/api` URL with one static `ERP_API_TOKEN`. In a multi-tenant microservices ERP, this breaks routing and creates a severe cross-tenant data leak risk. | Route all ERP calls through the **Caddy API Gateway** (`/api/v1/<service>/*`) via **`mcp-gateway-service`**. Propagate the user's scoped JWT (containing `tenant_id`, `branch_id`, `roles`, `entitlements`) + `X-Correlation-ID` on every tool call. |
| **3** | **PostgreSQL View RLS Bypass (Critical Security Hole)** | From ORIGIN's architecture review: PostgreSQL views run as the view owner by default, which **silently bypasses Row-Level Security** and exposes Company A's rows to Company B. | Create every shared view (`core.v_*`) `WITH (security_invoker = true, security_barrier = true)`, enable `FORCE ROW LEVEL SECURITY` on all tenant tables, use `SET LOCAL app.tenant_id` inside `transaction.atomic()`, and add an automated cross-tenant CI test. |
| **4** | **Cross-Service Foreign Keys Break When Splitting `erp_core`** | Today, `PurchaseOrderLine` (procurement) and `SalesOrderLine` (sales) likely hold Django `ForeignKey` links to `Product` (inventory). Separate schemas/services **cannot** use cross-schema ForeignKeys. | Store external references as plain **`UUIDField` + snapshot fields** (e.g., `product_id`, `product_code_snapshot`). Validate existence via lightweight API call or cached read model, and reconcile via domain events. |
| **5** | **Partial Service Outages During Multi-Agent Runs** | If `procurement-service` is down during a deploy while `Supervisor` runs `InventoryAgent`, `ForecastAgent`, and `SupplierRiskAgent` in parallel, an unhandled HTTP error crashes the entire assessment. | Enforce **per-tool timeouts** (e.g., 2–3s), **circuit breakers** in `mcp-gateway-service`, and **graceful degradation** (`degraded=True`, partial findings with explicit missing-source flags) — extending the exact fallback pattern you already wrote in `ml/serving/app.py`. |
| **6** | **ML Feature Freshness & Training Load Hurting Live ERP** | Pulling 2 years of sales, stock movements, and shipments across 3+ schemas to train LightGBM or run Evidently drift checks can lock or slow down live ERP transactions. | Point all ML batch jobs (`ml-pipelines/`) at a **PostgreSQL Read Replica** (or scheduled DuckDB/Parquet exports to MinIO). Keep **`pandera` data contracts** at both training and inference boundaries so schema changes in `sales-service` fail fast instead of silently poisoning forecasts. |
| **7** | **Distributed Debugging Across ERP → RabbitMQ → AI → ML** | One QR scan now touches `inventory-service` → `RabbitMQ` → `ai-worker` → `mcp-gateway` → `procurement-service` → `ml-inference-service`. Without tracing, debugging is guesswork. | Inject `X-Correlation-ID` at Caddy Gateway, include it in every `OutboxEvent` payload, RabbitMQ header, `structlog` JSON log line, and OpenTelemetry span (flowing to **Langfuse** for LLM traces and **Grafana/Loki** for service logs). |
| **8** | **Managing 6–8 Swagger UIs Without a Frontend** | Without a Next.js UI, opening `localhost:8000/docs`, `:8001/docs`, `:8002/docs`, `:8003/docs`, etc. becomes messy fast. | Host a **single Unified Swagger UI / Scalar API Portal** container behind Caddy at `http://localhost/docs` with a dropdown listing every service's OpenAPI spec (`Core`, `Inventory`, `Procurement`, `Sales`, `AI Orchestrator`, `ML Inference`, plus `CMS`/`EMS`), with shared Bearer JWT auth. |

---

## 6. Backend-First Monorepo Folder Structure (ORIGIN Pattern → AegisChain)

Notice how this mirrors ORIGIN's monorepo (`services/`, `libs/`, `contracts/`, `infra/`, `tools/`) — **renamed to `aegischain`**, with `frontend/` and `packages/ui/` removed, and `ai-services/` + `ml-pipelines/` cleanly integrated:

```text
aegischain/
├── services/                              # ERP MICROSERVICES (Django 5 + DRF + drf-spectacular)
│   ├── platform-core-service/             # schema: core (Users, Tenants, Branches, Depts, RBAC, Entitlements, Order Book)
│   ├── inventory-service/                 # schema: inventory (Products, Warehouses, Balances, QR Scans, Ledgers)
│   ├── procurement-service/               # schema: procurement (Suppliers, POs, Shipments)
│   ├── sales-service/                     # schema: sales (Sales Orders, Demand History)
│   ├── cms-service/                       # [Optional ORIGIN practice] schema: cms (Cutting, RSMS, Bundles)
│   ├── ems-service/                       # [Optional ORIGIN practice] schema: ems (Embellishment)
│   └── _template-service/                 # Cookie-cutter scaffold (`make new-service name=...`)
│
├── ai-services/                           # AI & ML RUNTIME MICROSERVICES (FastAPI / FastMCP)
│   ├── ai-orchestrator-service/           # schema: ai (System 1, System 2, Agents, Guardrails, Prompts, AI Worker, RAG)
│   │   ├── Dockerfile                     # Runs API (uvicorn) AND Worker (`python -m events.worker`)
│   │   ├── pyproject.toml
│   │   ├── alembic/                       # Migrations for `ai` schema ONLY (assessments, deliberations, embeddings)
│   │   ├── agents/                        # inventory_agent, forecast_agent, supplier_risk_agent
│   │   ├── orchestrator/                  # intent_classifier, supervisor
│   │   ├── system1/ & system2/ & routing/ # reflex, deliberate, escalation
│   │   ├── harness/ & guardrails/         # loop, blackboard, budget_breaker, input/output guards
│   │   ├── prompts/                       # versioned YAML prompts + SHA-256 hash
│   │   ├── events/                        # RabbitMQ consumer + DLQ metrics
│   │   └── main.py                        # FastAPI app (/api/v1/ai/*, /docs, /health, /metrics)
│   │
│   ├── mcp-gateway-service/               # Stateless FastMCP HTTP/SSE tool facade over ERP services
│   │   ├── Dockerfile
│   │   ├── pyproject.toml
│   │   └── server.py                      # Permission-aware tools calling Gateway /api/v1/*
│   │
│   └── ml-inference-service/              # Stateless FastAPI model serving (Champion + Shadow Challenger)
│       ├── Dockerfile
│       ├── pyproject.toml
│       └── app.py                         # /predict, /health, /metrics, MLflow model loader
│
├── ml-pipelines/                          # BATCH MLOPS & EVALS (NOT microservices — run via cron/CI)
│   ├── pyproject.toml
│   ├── data/                              # Synthetic generator & feature extraction from Read Replica
│   ├── features/                          # pandera data contracts + feature engineering
│   ├── training/                          # LightGBM + CQR training -> logs to MLflow/MinIO
│   ├── eval/                              # Backtesting, inventory simulation, Evidently drift reports
│   └── agent_evals/                       # Golden-set scenarios.yaml + red-team security suite
│
├── libs/                                  # SHARED INTERNAL PYTHON PACKAGES
│   └── aegis-py-common/                   # Installed by every Django service (and shared schemas for AI)
│       ├── pyproject.toml
│       └── aegis_common/
│           ├── auth/                      # Unmanaged `core.users` model + RS256 JWKS JWT verification
│           ├── rbac/                      # HasModuleEntitlement, HasBranchDeptPermission, TenantRLSMiddleware
│           ├── order_book/                # Unmanaged read-only views (`core.v_order_book_*`)
│           ├── events/                    # OutboxEvent base model, RabbitMQ publisher, Idempotency helper
│           ├── models/                    # BaseUUIDModel, TenantBranchScopedModel, AuditMixin, VersionMixin
│           ├── errors/                    # Standard JSON error handler (403/409/422)
│           ├── logging/                   # structlog JSON + X-Correlation-ID middleware
│           └── health/                    # /health/live and /health/ready views
│
├── contracts/                             # SINGLE SOURCE OF TRUTH FOR ALL APIS & EVENTS
│   ├── openapi/                           # core.yaml, inventory.yaml, procurement.yaml, sales.yaml, ai.yaml, ml.yaml
│   └── events/                            # Versioned JSON Schemas (inventory.*, procurement.*, sales.*, cms.*, ems.*)
│       └── catalog.md
│
├── infra/                                 # GATEWAY, DB, SWAGGER HUB, COMPOSE
│   ├── gateway/
│   │   └── Caddyfile                      # Routes /api/v1/<svc>/* and /docs -> Unified Swagger Hub
│   ├── swagger-hub/
│   │   └── swagger-config.json            # Aggregates all service OpenAPI specs in one Swagger UI dropdown
│   ├── postgres/
│   │   ├── init-schemas.sql               # Creates `core`, `inventory`, `procurement`, `sales`, `ai` (+ pgvector)
│   │   │                                  # Least-privilege users + RO view grants + security_invoker RLS
│   │   └── pgbouncer.ini                  # Per-service pool caps & statement_timeout
│   ├── rabbitmq/
│   │   └── definitions.json               # Exchanges, queues, Dead-Letter Queues
│   └── compose/
│       ├── docker-compose.core.yml        # Gateway, Swagger Hub, Postgres+PgBouncer, Redis, RabbitMQ, ERP services
│       ├── docker-compose.ai.yml          # ai-orchestrator, ai-worker, mcp-gateway, ml-inference
│       ├── docker-compose.mlops.yml       # Profile `mlops`: MLflow, MinIO
│       └── docker-compose.obs.yml         # Profile `obs`: Langfuse, Prometheus, Grafana, Loki
│
├── tools/
│   ├── scaffold/                          # `make new-service name=cms`
│   └── checks/                            # CI boundary checks (no cross-service imports, oasdiff, RLS tests)
│
├── docs/                                  # Architecture docs, ADRs, evals.md, red-team.md
├── .github/workflows/                     # Path-filtered CI per service + eval gate + Trivy scan
├── Makefile                               # make up-core, make up-ai, make docs, make test-<svc>, make new-service
└── README.md
```

---

## 7. Phased Migration Plan (From Your Current Repo to Microservices)

Do **not** rewrite everything at once. Migrate in **4 clean phases**, keeping tests green at every step:

### Phase 0 — Infrastructure Rails & Unified Swagger Hub (Week 1)
- Create `infra/postgres/init-schemas.sql` (schemas `core`, `inventory`, `procurement`, `sales`, `ai` + `pgvector` + least-privilege users + `security_invoker` RLS pattern) and `infra/postgres/pgbouncer.ini`.
- Create `libs/aegis-py-common/` (UUID/Tenant/Audit mixins, RS256 JWT auth, `Company -> Branch -> Dept -> Module -> RBAC` permissions, `SET LOCAL` RLS middleware, `OutboxEvent`, `structlog`).
- Add **Caddy API Gateway** + **Unified Swagger UI container** (`/docs`) so every service you split immediately appears in one Swagger dropdown.
- **Exit criterion:** `make up-core` starts Postgres + PgBouncer + Redis + RabbitMQ + Caddy + Swagger Hub cleanly.

### Phase 1 — Extract `platform-core-service` & Decouple the `ai` Schema (Weeks 2–3)
- Stand up `services/platform-core-service/` owning the `core` schema (Users, Companies, Branches, Departments, Entitlements, RBAC, Order Book views).
- Move `Assessment`, `Deliberation`, `SupplierProfile`, `ApprovalRequest`, and `documents` embeddings out of `erp_core` into **`ai-orchestrator-service`** (`ai` schema with Alembic migrations).
- Add RabbitMQ event publishing from the outbox and switch `ai-worker` from raw SQL polling (`core_outboxevent`) to RabbitMQ consumption.
- **Exit criterion:** `ai_usr` has **zero** write access to `core`; cross-tenant RLS CI test passes with 0 leaks.

### Phase 2 — Split `erp_core` into Domain Microservices + MCP Gateway (Weeks 4–5)
- Split `erp_core` one bounded context at a time:
  1. `services/inventory-service/` (`inventory` schema)
  2. `services/procurement-service/` (`procurement` schema)
  3. `services/sales-service/` (`sales` schema)
- Replace cross-app Django `ForeignKey`s with UUID references + snapshot fields.
- Upgrade `mcp/erp_mcp_server.py` → `ai-services/mcp-gateway-service/` (HTTP/SSE, JWT forwarding, timeouts, circuit breakers) and update `ai-orchestrator-service` to call ERP services through it.
- **Exit criterion:** Stopping `procurement-service` causes **0 errors** in `inventory-service` and produces a clean `degraded=True` response in `ai-orchestrator-service`.

### Phase 3 — Productionize MLOps & Practice ORIGIN Modules (Weeks 6–7)
- Wire `ml-inference-service` to load `Production` / `Staging` models from MLflow + MinIO (`--profile mlops`), with batch training/backtesting/Evidently drift scripts in `ml-pipelines/`.
- Enable `--profile obs` (Langfuse + Prometheus + Grafana) and verify `X-Correlation-ID` traces end-to-end across ERP → RabbitMQ → AI → ML.
- *(Optional ORIGIN Practice)* Run `make new-service name=cms` and `make new-service name=ems` to implement Cutting and Embellishment as backend-only Swagger-managed microservices — proving your architecture is 100% ready for ORIGIN's real build!

---

## 8. Non-Negotiable Rules Checklist (Carry Straight Into ORIGIN)

- [ ] **One schema per service, one runtime DB user per service** (`inventory_usr` cannot touch `procurement` or write to `core`).
- [ ] **All shared `core` views use `WITH (security_invoker = true, security_barrier = true)`** + `FORCE ROW LEVEL SECURITY` on underlying tables.
- [ ] **Department is an RBAC permission scope, NOT a hard DB row filter** (allows cross-department handoffs like Cutting → Embellishment or Warehouse → Procurement).
- [ ] **PgBouncer safety:** `SET LOCAL app.tenant_id` inside `transaction.atomic()`, `DISABLE_SERVER_SIDE_CURSORS = True`, `CONN_MAX_AGE = 0`.
- [ ] **Never split individual AI agents into separate microservices** — keep multi-agent orchestration in `ai-orchestrator-service`, ML serving in `ml-inference-service`, tools in `mcp-gateway-service`, and MLOps training/evals as batch jobs.
- [ ] **Every write action (shop-floor scan or AI-proposed approval) requires `Idempotency-Key`**, `Decimal` math (never floats), and immutable ledgers.
- [ ] **All APIs managed via Unified Swagger UI (`/docs`)** with `oasdiff` breaking-change checks in CI.
