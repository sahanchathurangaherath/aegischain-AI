# 01 — AegisChain Microservices File & Folder Structure

> **Goal:** Convert the current `aegischain-AI` monolithic ERP (`erp_core`) into a clean, backend-first **Microservices Monorepo** that mirrors **ORIGIN v2.2** — starting with `platform-core-service`, `cms-service`, and `ems-service` alongside the AI/ML services — so every pattern you build and test in AegisChain transfers 1-to-1 into ORIGIN.

---

## 1. Monorepo Decision (Why One Repo for All Services)

Even though AegisChain runs as independent microservices, **keep all services in one Git repository (`aegischain-AI`)**:
- **Shared library (`libs/aegis-py-common/`)** is updated and tested against every service in a single commit — no private PyPI publishing overhead.
- **OpenAPI & Event Contracts (`contracts/`)** stay in sync with the services that produce and consume them.
- **Independent Deployments are still 100% preserved**: every service under `services/` and `ai-services/` has its own `Dockerfile`, `pyproject.toml`, `uv.lock`, and isolated PostgreSQL schema (`<schema>.django_migrations` or Alembic table).
- **Strict Boundary Rule:** `services/cms-service` must **NEVER** import Python code from `services/ems-service`, and `cms_usr` must **NEVER** have database access to the `ems` schema.

---

## 2. Complete Target Directory Tree (Backend-Only / No Frontend)

```text
aegischain-AI/
├── services/                                # ERP MICROSERVICES (Django 5 + DRF + drf-spectacular)
│   ├── platform-core-service/               # Schema: `core` — Auth, Companies, Branches, Depts, RBAC, Entitlements, Order Book
│   ├── cms-service/                         # Schema: `cms`  — Cutting, Fabric Rolls, Markers, RSMS, Lay/Panel QC, Bundles
│   ├── ems-service/                         # Schema: `ems`  — Embellishment Dev, Templates, Auto-Plan, Scan, WIP, GRN, QC
│   ├── _template-service/                   # Scaffold template (`make new-service name=qms`) for future modules (QMS, PMS, SCM, etc.)
│   └── legacy-erp-reference/                # (Temporary during migration) Old `erp_core/` kept for reference until cutover
│
├── ai-services/                             # AI & ML RUNTIME MICROSERVICES (FastAPI / FastMCP)
│   ├── ai-orchestrator-service/             # Schema: `ai` (+ pgvector) — System 1 Reflex, System 2 Deliberate, Agents, Worker, RAG
│   ├── mcp-gateway-service/                 # Stateless — FastMCP HTTP/SSE permission-aware tool gateway over ERP services
│   └── ml-inference-service/                # Stateless — FastAPI forecast/risk model server (Champion + Shadow Challenger)
│
├── ml-pipelines/                            # BATCH MLOPS & EVALS (Scheduled / CLI jobs — NOT HTTP microservices)
│   ├── pyproject.toml
│   ├── data/                                # Synthetic generators & read-replica feature extractors
│   ├── features/                            # Pandera data contracts & feature builders (CMS/EMS/Demand)
│   ├── training/                            # LightGBM / CQR / OR-Tools experiments -> logs to MLflow + MinIO
│   ├── eval/                                # Backtesting, inventory/WIP simulation, Evidently drift checks
│   └── agent_evals/                         # Golden-set YAML scenarios & red-team RBAC/injection tests
│
├── libs/                                    # SHARED INTERNAL PYTHON PACKAGES
│   └── aegis-py-common/                     # Editable local package installed by every Django microservice
│       ├── pyproject.toml
│       └── aegis_common/
│           ├── auth/                        # Unmanaged `core.users` model + RS256 JWKS JWT verification
│           ├── rbac/                        # HasModuleEntitlement, HasBranchDeptPermission, TenantRLSMiddleware
│           ├── order_book/                  # Unmanaged read-only models for `core.v_order_book_cms_v1` & `core.v_order_book_ems_v1`
│           ├── events/                      # OutboxEvent base model, RabbitMQ publisher, Idempotency-Key mixin
│           ├── models/                      # BaseUUIDModel, TenantBranchScopedModel, AuditMixin, VersionMixin (optimistic lock)
│           ├── errors/                      # Standardized JSON error handler (403/409/422)
│           ├── logging/                     # structlog JSON formatter + X-Correlation-ID middleware
│           └── health/                      # /health/live and /health/ready views
│
├── contracts/                               # API & EVENT CONTRACTS (Single Source of Truth)
│   ├── openapi/                             # Exported OpenAPI 3 specs: core.yaml, cms.yaml, ems.yaml, ai.yaml, ml.yaml
│   └── events/                              # Versioned JSON Schemas for RabbitMQ domain events
│       ├── catalog.md                       # Master index of producers, consumers, and payloads
│       ├── cms/                             # cms.lay_qc.failed.v1.json, cms.bundle.ready_for_ems.v1.json
│       └── ems/                             # ems.wip.delayed.v1.json, ems.bundle.returned.v1.json
│
├── infra/                                   # LOCAL WSL2 DOCKER INFRASTRUCTURE & GATEWAY
│   ├── gateway/
│   │   └── Caddyfile                        # Routes /api/v1/<svc>/* and /docs -> Unified Swagger UI
│   ├── swagger-hub/
│   │   └── swagger-config.json              # Lists all service OpenAPI URLs in one Swagger dropdown
│   ├── postgres/
│   │   ├── init-schemas.sql                 # Creates `core`, `cms`, `ems`, `ai` schemas + least-privilege DB users + pgvector
│   │   └── pgbouncer.ini                    # Transaction pooling, per-service connection caps & statement_timeout
│   ├── rabbitmq/
│   │   └── definitions.json                 # Exchanges, queues, and Dead-Letter Queues (DLQ)
│   ├── compose/
│   │   ├── docker-compose.base.yml          # Postgres, PgBouncer, Redis, RabbitMQ, MinIO, Caddy, Swagger Hub
│   │   ├── docker-compose.erp.yml           # platform-core, cms-service (+ worker), ems-service (+ worker)
│   │   ├── docker-compose.ai.yml            # ai-orchestrator, ai-worker, mcp-gateway, ml-inference
│   │   └── docker-compose.mlops.yml         # Profiles `mlops` & `obs`: MLflow, Langfuse, Prometheus, Grafana
│   └── scripts/
│       ├── seed-rbac.sh                     # Runs `manage.py seed_rbac` for local backend-only testing
│       └── check-isolation.sh               # Verifies cross-schema & cross-tenant isolation
│
├── postman/                                 # BACKEND-ONLY API TESTING COLLECTIONS (Postman / Bruno)
│   ├── aegischain.collection.json           # Pre-built requests for Core RBAC, CMS, EMS, AI & ML
│   └── environments/
│       └── local-wsl.env.json               # Pre-configured role token variables (SuperAdmin, TenantAdmin, Cutting, EMS, Sewing)
│
├── tools/
│   ├── scaffold/                            # `make new-service name=qms` generator
│   └── checks/                              # CI boundary checks (no cross-service imports, oasdiff)
│
├── docs/
│   ├── microservices/                       # THIS 4-part documentation pack
│   │   ├── 01-microservices-file-structure.md
│   │   ├── 02-tech-stack-and-wsl-docker-setup.md
│   │   ├── 03-cms-ems-ai-agent-architecture.md
│   │   └── 04-backend-only-multitenant-rbac-guide.md
│   ├── evals.md
│   └── red-team.md
│
├── Makefile                                 # Single command entrypoint (`make up`, `make seed-rbac`, `make test-cms`, etc.)
├── .env.example
└── README.md
```

---

## 3. Inside Each Microservice (Exact Internal Layout)

Every Django ERP microservice follows the **HackSoft-style layered pattern** (`models / services / selectors / api / events`) so any developer switching between `platform-core`, `cms`, `ems`, and future modules sees the exact same layout.

### 3.1 `services/platform-core-service/` (Schema: `core`)
```text
services/platform-core-service/
├── Dockerfile                        # Multi-stage Python 3.12 + uv non-root image
├── pyproject.toml                    # django, djangorestframework, drf-spectacular, pyjwt, cryptography, aegis-py-common
├── manage.py
├── config/
│   ├── settings/
│   │   ├── base.py                   # DB search_path=core, DRF, drf-spectacular, JWT RS256 settings
│   │   ├── local.py
│   │   └── test.py
│   ├── urls.py                       # /api/v1/core/*, /api/v1/core/schema/, /health/*
│   ├── celery.py
│   └── wsgi.py
├── apps/
│   ├── tenancy/                      # Company (Tenant), Branch (Plant), Department (Cutting, Sewing, Finishing, EMS)
│   ├── accounts/                     # Central `core.users`, Login, Refresh, Context-Switch JWT issuance, JWKS endpoint
│   ├── rbac/                         # Role, Permission, UserBranchDepartmentRole, `/me/context` endpoint
│   ├── subscriptions/                # Module registry (`cms`, `ems`, `ai`), TenantEntitlement, expiry checks
│   ├── order_book/                   # Shared Order Book (Buyer, Style, PO, Size-Colour Matrix) + SQL views:
│   │                                 # `core.v_order_book_cms_v1`, `core.v_order_book_ems_v1` (with security_invoker=true)
│   ├── console/                      # Super Admin APIs (/api/v1/core/console/tenants/, /entitlements/)
│   ├── audit/                        # Append-only IAM & entitlement audit events
│   └── management/commands/
│       └── seed_rbac.py              # One-command local hierarchy + multi-role user seeder for backend testing
└── tests/
    ├── test_auth_jwt.py
    ├── test_rbac_matrix.py           # Tests Company -> Branch -> Dept -> Entitlement -> Permission
    └── test_rls_views.py             # Verifies Tenant A sees 0 rows from Tenant B through every `core.v_*` view
```

### 3.2 `services/cms-service/` (Schema: `cms` — Cutting + RSMS + Cutting QC)
```text
services/cms-service/
├── Dockerfile
├── pyproject.toml                    # django, drf, drf-spectacular, celery, numpy, or-tools, aegis-py-common
├── manage.py
├── config/                           # settings (search_path=cms,core), urls.py (/api/v1/cms/*), celery.py
├── apps/
│   ├── rolls/                        # FabricRoll master, RollInspection, atomic RollLedger (swappable adapter for future SCM)
│   ├── markers/                      # Marker library, size-ratio grids, efficiency, CAD file links (MinIO)
│   ├── planning/                     # CutOrder (reads `core.v_order_book_cms_v1`), CutCapacityCalendar, approvals
│   ├── rsms/                         # RSMS v1 (rule-based roll/lay scenario generator) -> v2 (OR-Tools solver)
│   ├── execution/                    # LayPlan, atomic roll reservation/issue, SpreadingLog, LayQC, CuttingLog
│   ├── quality/                      # CutPanelQC, defect codes, defect-linked Recut console
│   ├── bundling/                     # Global Bundle IDs + QR/barcodes, EMS/Sewing dispatch
│   ├── reconciliation/               # Actual vs planned fabric consumption, remnants, end-bits, variance KPIs
│   └── events/                       # `cms.outbox_events` publisher + RabbitMQ consumers (`ems.bundle.returned.v1`)
└── tests/                            # Concurrent roll lock, negative balance guard, RLS isolation, API contract tests
```

### 3.3 `services/ems-service/` (Schema: `ems` — Embellishment)
```text
services/ems-service/
├── Dockerfile
├── pyproject.toml                    # django, drf, drf-spectacular, celery, openpyxl, aegis-py-common
├── manage.py
├── config/                           # settings (search_path=ems,core), urls.py (/api/v1/ems/*), celery.py
├── apps/
│   ├── suppliers/                    # Embellishment vendor profiles (daily capacity, lead time, rating)
│   ├── development/                  # EmbDevelopment (reads `core.v_order_book_ems_v1`), artworks (MinIO), EmbTemplate
│   ├── planning/                     # InputPlanningData, AutoPlan & AutoPlanLine, SendingPlan
│   ├── execution/                    # SendItems & Bundles (references CMS Global Bundle ID), idempotent MobileScanLog
│   ├── wip/                          # SupplierWIP tracking, ReceiveGRN (partial/full receipt reconciliation)
│   ├── quality/                      # EMS QCInspection, QCDefect, corrective actions
│   ├── finance/                      # Simple SupplierInvoice (until future FMS arrives)
│   └── events/                       # `ems.outbox_events` publisher + RabbitMQ consumers (`cms.bundle.ready_for_ems.v1`)
└── tests/                            # Auto-plan capacity tests, scan idempotency, GRN reconciliation, RLS tests
```

### 3.4 `ai-services/` (AI Orchestrator, MCP Gateway & ML Inference)
```text
ai-services/
├── ai-orchestrator-service/          # Migrated from `aegis_ai/` (owns `ai` schema via Alembic)
│   ├── Dockerfile                    # Same image runs FastAPI API (:8001) and RabbitMQ `ai-worker`
│   ├── pyproject.toml
│   ├── alembic/                      # Owns `ai.assessments`, `ai.deliberations`, `ai.supplier_profiles`, `ai.approvals`, `ai.doc_chunks`
│   ├── agents/                       # base_agent.py, cutting_risk_agent.py, ems_vendor_agent.py, forecast_agent.py
│   ├── orchestrator/                 # intent_classifier.py, supervisor.py (Order -> CMS -> EMS cross-module synthesis)
│   ├── system1/ & system2/ & routing/# reflex.py, deliberate.py, escalation.py
│   ├── harness/ & guardrails/        # loop.py, blackboard.py, budget_breaker.py, inputs.py, outputs.py
│   ├── prompts/                      # registry.py, cms_explain.yaml, ems_explain.yaml, system2_deliberate.yaml
│   ├── events/                       # rabbitmq_consumer.py (replaces raw SQL polling of `core_outboxevent`), worker.py
│   └── main.py                       # FastAPI app (/api/v1/ai/*, /docs, /health, /metrics)
│
├── mcp-gateway-service/              # Migrated from `mcp/erp_mcp_server.py`
│   ├── Dockerfile
│   ├── pyproject.toml
│   └── server.py                     # FastMCP HTTP/SSE server forwarding user JWTs to Core, CMS & EMS APIs
│
└── ml-inference-service/             # Migrated from `ml/serving/`
    ├── Dockerfile
    ├── pyproject.toml
    └── app.py                        # FastAPI /predict, /health, /metrics (loads Champion & Shadow models from MLflow)
```

---

## 4. Migration Mapping: Current `aegischain-AI` → New Microservices

| Current Path | Action | New Path |
|---|---|---|
| `erp_core/core/models.py` (`OutboxEvent`, `UUIDModel`, `TimeStampedModel`) | Extract shared base classes | `libs/aegis-py-common/aegis_common/` |
| `erp_core/core/models.py` (`Assessment`, `Deliberation`, `SupplierProfile`, `ApprovalRequest`) | **Move out of Django** into `ai` schema | `ai-services/ai-orchestrator-service/` (Alembic) |
| `erp_core/documents/` | Move RAG SOP chunks to `ai` schema + MinIO | `ai-services/ai-orchestrator-service/` |
| `erp_core/inventory`, `procurement`, `sales` | Archive as reference (or keep as optional services later); prioritize **Platform Core + CMS + EMS** first to match ORIGIN | `services/legacy-erp-reference/` → later `services/scm-service/` |
| `aegis_ai/` | Move & decouple from `core_outboxevent` SQL | `ai-services/ai-orchestrator-service/` |
| `mcp/erp_mcp_server.py` | Upgrade to HTTP/SSE gateway | `ai-services/mcp-gateway-service/` |
| `ml/serving/` | Keep as standalone serving microservice | `ai-services/ml-inference-service/` |
| `ml/data`, `features`, `models`, `eval` | Keep as batch MLOps pipelines | `ml-pipelines/` |
| `docker-compose.yml` + `docker/` | Split into modular Compose files + profiles | `infra/compose/` + per-service `Dockerfile` |
