# AegisChain — Microservices Architecture, File-Level Guide & Developer Playbook

> **Audience:** Developers, architects, and maintainers working on **AegisChain** (aligned with **ORIGIN ERP v2.2 + ADR 0001**).
> **Scope:** Complete legacy-leftover audit, Phase 0–3 verification summary, folder-by-folder & file-by-file logic reference, full tech stack, Docker Compose execution guide, and step-by-step instructions for future development.

---

## 1. Legacy Monolith Leftover Audit (Old vs. New Architecture)

During the Strangler Fig migration from the original monolith to the ORIGIN-aligned microservices architecture, several **legacy folders and files were intentionally left in the repository** as reference or because old CI/Makefile targets still point to them.

| Legacy Path | Old Role | Replaced By (New Microservices) | Still Referenced By | Safe to Remove? |
| :--- | :--- | :--- | :--- | :--- |
| `erp_core/` | Monolithic Django ERP (`core`, `documents`, `inventory`, `procurement`, `sales`) | `services/platform-core-service/`, `services/cms-service/`, `services/ems-service/` | `Makefile` (`test`, `lint`, `seed`, `replay-dlq`), `docker-compose.yml`, `.github/workflows/ci.yml` | **Archive/delete only after** updating `.github/workflows/ci.yml` & `Makefile` |
| `aegis_ai/` | Monolithic AI harness (`inventory_agent`, `forecast_agent`, `supplier_risk_agent`) | `ai-services/ai-orchestrator-service/` + `ai-services/mcp-gateway-service/` | `Makefile` (`test`, `lint`), `docker-compose.yml`, `.github/workflows/ci.yml`, `.github/workflows/eval.yml` | **Archive/delete only after** updating `.github/workflows/` |
| `ml/` | Legacy SKU demand forecasting pipeline (`data/`, `features/`, `models/`, `eval/`, `serving/`) | `ml-pipelines/` + `ai-services/ml-inference-service/` | Root `docker-compose.yml` (`docker/Dockerfile.model`) | **Yes** — safe to remove once root `docker-compose.yml` is retired |
| `mcp/erp_mcp_server.py` | Old stdio MCP prototype pointing at monolith | `ai-services/mcp-gateway-service/server.py` (HTTP/SSE + RBAC + Circuit Breaker) | None | **Yes — safe to delete now** |
| `docker/` (`Dockerfile.erp`, `Dockerfile.ai`, `Dockerfile.model`) | Old monolith Dockerfiles | Per-service `Dockerfile` inside `services/*/` and `ai-services/*/` | Root `docker-compose.yml`, `.github/workflows/ci.yml` | **Remove together with** root `docker-compose.yml` & CI update |
| Root `docker-compose.yml` | Old monolith Compose stack (Postgres `:5432`, `erp`, `ai`, `model`) | `infra/compose/docker-compose.{base,erp,ai,mlops,obs}.yml` | `Makefile` (`up`, `up-all`, `down`, `seed`) | **Remove once** `Makefile` points strictly to `infra/compose/` |
| `docs/evals.md`, `docs/red-team.md` | Legacy monolith eval & red-team docs | `ml-pipelines/agent_evals/` + `docs/microservices/06-origin-transfer-checklist.md` | None | Keep as historical reference or archive |

> **Important:** None of the new microservices (`services/*`, `ai-services/*`, `ml-pipelines/`, `libs/aegis-py-common/`) import or depend on any legacy folder. All legacy folders are also excluded from Docker builds via root `.dockerignore`.

---

## 2. Implementation Plan Completion Status (Phases 0–3)

All four phases of the Revised Phased Implementation Plan (`docs/microservices/05-phased-implementation-plan.md`) are **100% completed and verified**:

- **Phase 0 (Infra Rails & Swagger Hub):** PostgreSQL 16 (`pgvector`, `pg_trgm`, `pgcrypto`), `core`/`cms`/`ems`/`ai` schema isolation + least-privilege `*_usr` / `*_migrator` roles, PgBouncer transaction pooling, Redis 7, RabbitMQ (`aegis.events`, `aegis.dlx`, `aegis.dlq`, `ai.events.q`, `cms.events.q`, `ems.events.q`), MinIO, Caddy 2 gateway (preserving `X-Correlation-ID`), Unified Swagger Hub (`http://localhost/docs`, 6 services), `libs/aegis-py-common/` (**5/5 tests passed**), `_template-service/`, and `tools/scaffold/new_service.py`.
- **Phase 1 (`platform-core-service` & `ai` Schema):** Full Org & RBAC hierarchy, `seed_rbac`, RS256 JWT + JWKS, Order Book with `FORCE ROW LEVEL SECURITY`, versioned `security_invoker` views with **strict column-level `SELECT` grants blocking `unit_fob_usd`**, decoupled `ai.*` RLS tables, FastAPI `/api/v1/ai/{ask,assessments,approvals}`, `ai-worker`, and automated `*-migrate` init jobs (**5/5 unit tests passed**).
- **Phase 2 (`cms-service`, `ems-service`, `mcp-gateway-service`, `ai-orchestrator` Agents):**
  - `cms-service`: `FabricRoll` + deadlock-safe `reserve-atomic`, `RollInspection`, immutable `RollLedger`, `Marker`, `CutOrder` (+ `409` optimistic lock), RSMS v1, `LayQCInspection`, `CutPanelQC` → auto `RecutRequest`, `CutBundle` (Global Bundle ID + QR/barcode + `dispatch-ems`), `FORCE RLS` on all 10 tables (**3/3 tests passed**).
  - `ems-service`: `EMSVendor`, `EmbTemplate`, `EMSDevelopment` (+ MinIO SigV4 presigned artwork upload), `AutoPlan` + `SendingPlan`, `SupplierWIPBundle` (+ `check-delays` emitting `ems.wip.delayed.v1`), `EMSMobileScan` (+ Redis `Idempotency-Key`), `ReceiveGRN`, `EMSQualityInspection`, `ems-worker` (`cms.bundle.ready_for_ems.v1`), `FORCE RLS` on all 9 tables (**2/2 tests passed**).
  - `mcp-gateway-service`: 9 permission-filtered read-only ERP tools (+ aliases), per-service stateful `ServiceCircuitBreaker`, `2.5s` timeouts, Streamable HTTP/SSE MCP RPC (`/api/v1/mcp/rpc`, `/api/v1/mcp/sse`), registered in Caddy & Swagger Hub (**3/3 tests passed**).
  - `ai-orchestrator-service`: `CuttingRiskAgent`, `RSMSAdvisorAgent`, `EMSVendorRiskAgent`, `AegisSupervisor`, `SO-*` filtering, local Ollama synthesis with deterministic fallback, live EMS fault-isolation verified (`CMS 200 OK`, `AI 200 OK` with `degraded=True, degraded_services=['ems']`) (**4/4 tests passed**).
- **Phase 3 (`ml-pipelines/`, `ml-inference-service`, Observability, Red-Team & ORIGIN Gate):**
  - `ml-pipelines/`: Pandera contracts, LightGBM Quantile + Split-CQR calibration (`80.8%–83.3%` empirical coverage), PSI/KS drift checks, 4 trained Champion (`Production`) & Challenger (`Staging`) models loaded live in `ml-inference-service` (`model_source == "lgbm_cqr"`), MLflow wired to MinIO S3 (**3/3 pipeline tests passed**).
  - Observability (`--profile obs`): Prometheus, Grafana (auto-provisioned datasources), Loki, Langfuse, `/metrics` across `ml-inference`, `ai-orchestrator`, `mcp-gateway`, end-to-end `X-Correlation-ID` verified.
  - Evals & Transfer Gate: `ml-pipelines/agent_evals/` (**3/3 golden-set + prompt-injection + RBAC/HITL red-team passed**), `tools/checks/verify_phase3_gate.py` (**7/7 passed**), `infra/scripts/check-schemas.sh` (**ALL PASSED**), and `docs/microservices/06-origin-transfer-checklist.md`.

---

## 3. High-Level Microservices Architecture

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

## 4. Complete Project Structure & File-by-File Logic Breakdown

### 4.1 Root Configuration Files

| File | Purpose & Logic |
| :--- | :--- |
| `.dockerignore` | Excludes `.git`, `**/.venv`, `**/__pycache__`, `erp_core`, `aegis_ai`, `ml`, and `.parquet` files from Docker build contexts, keeping WSL2 builds fast (`<1MB`). |
| `.env` / `.env.example` | Environment variables for PostgreSQL passwords, RabbitMQ, MinIO, Redis, JWT issuer/audience, and `LLM_BASE_URL`. |
| `.gitattributes` | Enforces Unix `LF` line endings across `.sh`, `.py`, `.sql`, `.yml`, `Dockerfile`, and `Caddyfile` so WSL2 Linux containers never fail on Windows `CRLF`. |
| `.gitignore` | Ignores `.venv/`, `.pytest_cache/`, `__pycache__/`, `.env`, and coverage files. |
| `.pre-commit-config.yaml` | Configures `check-yaml`, `ruff`, `ruff-format`, and `detect-secrets` hooks. |
| `Makefile` | Convenience commands (`make up-infra`, `make down-infra`, `make check-schemas`, `make test-common`, `make new-service name=qms`). |

---

### 4.2 Shared Internal Library — `libs/aegis-py-common/`

Editable Python package installed by **every Django ERP microservice** (`platform-core`, `cms`, `ems`, and future services) so auth, RBAC, RLS, outbox, and logging never diverge.

| File | Business / Application Logic |
| :--- | :--- |
| `pyproject.toml` / `uv.lock` | Declares `aegis-py-common` dependencies (`django`, `djangorestframework`, `pyjwt[crypto]`, `structlog`, `redis`). |
| `aegis_common/auth/principal.py` | Defines immutable `AegisPrincipal` dataclass extracted from verified JWT claims (`user_id`, `email`, `tenant_id`, `active_branch_id`, `active_department_id`, `active_department_code`, `entitled_modules`, `roles`, `permissions`, `is_super_admin`). |
| `aegis_common/auth/jwt_auth.py` | DRF `RS256JWTAuthentication` class. Verifies RS256 signatures via local public key (`platform-core`) or cached JWKS endpoint (`PyJWKClient` for `cms`/`ems`), enforces `iss` and `aud`, and attaches `AegisPrincipal` to `request.user`. |
| `aegis_common/rbac/permissions.py` | Two DRF permission classes: `HasModuleEntitlement` (returns `403 MODULE_NOT_ENTITLED` if the tenant hasn't subscribed to `view.module_code`) and `HasBranchDeptPermission` (checks `view.required_permission` or `view.action_permissions[action]` against the caller's active JWT permissions). |
| `aegis_common/rbac/rls.py` | PgBouncer-safe `rls_scope(tenant_id, branch_id)` context manager. Wraps DB queries in `transaction.atomic()` and runs `SELECT set_config('app.tenant_id', ..., true)` (`SET LOCAL`) so tenant context resets automatically at transaction end and never leaks across pooled connections. |
| `aegis_common/models/base.py` | Abstract base models: `BaseUUIDModel` (UUID primary key), `TimeStampedModel` (`created_at`/`updated_at`), and `TenantBranchScopedModel` (`tenant_id`, `branch_id`, `created_by`, `updated_by`, optimistic-lock `version`). |
| `aegis_common/events/outbox.py` | Abstract `OutboxEventBase` model (`event_id`, `event_type`, `tenant_id`, `branch_id`, `correlation_id`, `payload`, `published_at`) used by CMS & EMS transactional outboxes. |
| `aegis_common/logging/structured.py` | Configures JSON `structlog` output and provides `CorrelationIDMiddleware` to extract or mint `X-Correlation-ID`, bind it to log contextvars, and echo it on HTTP responses. |
| `aegis_common/health/views.py` | Standard `/health/live/` (process up) and `/health/ready/` (executes `SELECT 1` against Postgres via PgBouncer). |
| `tests/test_common.py` | 5 unit tests verifying RS256 decode, expired JWT rejection, module entitlement gate, RBAC action gate, and `CorrelationIDMiddleware`. |

---

### 4.3 ERP Microservices — `services/`

#### A. `services/platform-core-service/` (Schema: `core`, Runtime User: `core_usr`)
Owns identity, multi-tenant organization hierarchy, module entitlements, RBAC, RS256 JWT minting, and the Shared Order Book.

| File | Business / Application Logic |
| :--- | :--- |
| `Dockerfile` / `pyproject.toml` | Multi-stage Python 3.12 + `uv` non-root container running `gunicorn` on `:8000`. |
| `config/settings.py` | Connects to PgBouncer (`CONN_MAX_AGE=0`, `DISABLE_SERVER_SIDE_CURSORS=True`, `search_path=core,public`), wires `RS256JWTAuthentication`, `HasModuleEntitlement`, `HasBranchDeptPermission`, and `drf-spectacular`. |
| `config/test_settings.py` | Fast isolated SQLite `:memory:` settings + workspace-local `JWT_KEY_DIR` for offline `pytest`. |
| `config/urls.py` | Routes `/health/*`, `/api/v1/core/schema/`, `/api/v1/core/.well-known/jwks.json`, `/auth/login/`, `/auth/switch-context/`, `/me/context/`, `/console/*`, `/rbac/users/`, `/org/*`, `/order-book/`. |
| `apps/identity/models.py` | Models: `Company` (tenant), `Branch` (factory plant), `Department` (RBAC scope, not a hard row filter), `TenantEntitlement` (`trial`/`active`/`grace`/`read_only`/`locked`), `CoreUser`, `Permission` (`<module>.<resource>.<action>`), `Role`, `UserBranchDepartmentRole`. |
| `apps/identity/jwt_tokens.py` | Generates/loads RS256 keypair (`JWT_KEY_DIR`), exposes JWKS JSON (`get_jwks()`), and mints 15-minute RS256 JWTs (`mint_access_token`) embedding active branch/department, entitled modules, roles, and filtered permissions. |
| `apps/identity/views.py` | `JWKSView`, `LoginView`, `SwitchContextView` (validates user actually holds a role in target branch/department), `MeContextView`, `BranchViewSet`, `DepartmentViewSet`. |
| `apps/identity/console_views.py` | Super-admin console endpoints for onboarding companies, toggling `TenantEntitlement`, and creating tenant users (`/console/companies/`, `/console/entitlements/`, `/rbac/users/`). |
| `apps/identity/serializers.py` | DRF serializers for auth requests, companies, branches, departments, entitlements, and user creation. |
| `apps/identity/management/commands/seed_rbac.py` | Idempotent demo seeder creating `superadmin@aegis.local`, **Acme Apparel** (entitled: `core, cms, ems, ai`, plants Katunayake & Kandy, 6 role personas, `SO-2026-221`), and **Beta Garments** (entitled: `core, cms` ONLY, `SO-2026-999`). |
| `apps/order_book/models.py` | `OrderBookEntry` (`sales_order_no`, `po_number`, `buyer_name`, `style_code`, `fabric_code`, `size_matrix`, `total_qty`, `has_graphic`, `ex_factory_date`, sensitive commercial `unit_fob_usd`). Protected by Postgres `FORCE RLS`. |
| `apps/order_book/views.py` / `serializers.py` | `OrderBookViewSet` executing every read/write inside `rls_scope(tenant_id, branch_id)`. |
| `apps/*/migrations/0001_initial.py` | Committed initial DDL migrations for `core.*` tables. |
| `tests/conftest.py` & `tests/test_phase1_core.py` | Registers SQLite `set_config` shim and verifies `seed_rbac`, JWKS, login, `/me/context/`, RBAC `403`, unassigned branch switch `403`, and Beta entitlement scoping. |

#### B. `services/cms-service/` (Schema: `cms`, Runtime User: `cms_usr`)
Owns Cutting Management: fabric rolls, inspections, immutable ledger, markers, RSMS v1 roll optimization, cut orders, lay & panel QC, recut tracking, and Global Bundle ID minting.

| File | Business / Application Logic |
| :--- | :--- |
| `Dockerfile` / `pyproject.toml` / `config/*` | Service container, `search_path=cms,public`, JWKS validation against `platform-core`, Swagger at `/api/v1/cms/schema/`. |
| `apps/cutting/models.py` | `OrderBookCMSView` (unmanaged read-only view of `"core"."v_order_book_cms_v1"` — zero `unit_fob_usd`), `FabricRoll`, `RollInspection`, immutable `RollLedger` (blocks `.delete()`), `Marker`, `CutOrder`, `LayQCInspection`, `CutBundle` (auto-generates `barcode_value` & JSON `qr_payload`), `CutPanelQC`, `RecutRequest`, `CMSOutboxEvent`. |
| `apps/cutting/rsms.py` | **RSMS v1** rule-based roll/lay recommender using strict `Decimal` math: filters rolls by fabric, width, and shade group, builds `fewest_rolls` and `min_end_bit` scenarios, and ranks by lowest end-bit waste. |
| `apps/cutting/events.py` | Writes `CMSOutboxEvent` inside the DB transaction and publishes via `transaction.on_commit()` to RabbitMQ exchange `aegis.events` (`cms.roll.shortage.v1`, `cms.lay_qc.failed.v1`, `cms.bundle.ready_for_ems.v1`). |
| `apps/cutting/views.py` & `serializers.py` | All ViewSets wrapped in `RLSMixin` (`rls_scope`): `FabricRollViewSet` (auto-writes `RollLedger` `RECEIPT` + deadlock-free `reserve-atomic` with sorted `select_for_update()`, `422` negative-balance guard, `ISSUE` ledger row, and `<50m` shortage event), `RollInspectionViewSet`, read-only `RollLedgerViewSet`, `MarkerViewSet`, `CutOrderViewSet` (`approve` with optimistic-lock `409 Conflict`), `RSMSRecommendView`, `LayQCInspectionViewSet`, `CutPanelQCViewSet` (auto-creates `RecutRequest` on failures), `RecutRequestViewSet`, `CutBundleViewSet` (`dispatch-ems`). |
| `apps/cutting/migrations/0001..0002` | Schema migrations for all 10 `cms.*` tables. |
| `tests/conftest.py` & `tests/test_phase2_cms.py` | Tests roll receipt + ledger immutability + `422` over-issue + atomic reserve, marker + `409` optimistic lock + bundle QR/barcode + failed panel QC auto-recut, and RSMS v1 ranking. |

#### C. `services/ems-service/` (Schema: `ems`, Runtime User: `ems_usr`)
Owns Embellishment Management: vendors, templates, developments + MinIO artwork presigned uploads, auto-plan + sending plans, supplier WIP bundles, idempotent mobile scans, GRN reconciliation, QC inspections, and async CMS bundle intake.

| File | Business / Application Logic |
| :--- | :--- |
| `Dockerfile` / `pyproject.toml` / `config/*` | Service container, `search_path=ems,public`, JWKS validation, Redis + MinIO env wiring, Swagger at `/api/v1/ems/schema/`. |
| `apps/embellishment/models.py` | `OrderBookEMSView` (unmanaged `"core"."v_order_book_ems_v1"`), `EMSVendor`, `EmbTemplate`, `EMSDevelopment`, `SendingPlan`, `SupplierWIPBundle` (references CMS Global Bundle ID + `expected_return_date`), `EMSMobileScan`, `ReceiveGRN` (auto-computes `qty_shortage` & `reconciled`), `EMSQualityInspection`, `EMSOutboxEvent`. |
| `apps/embellishment/autoplan.py` | **EMS Auto-Plan** engine: ranks vendors by reliability & capacity, subtracts live WIP (`awaiting_intake` + `in_vendor_wip`), allocates quantities, computes utilization % & estimated turnaround days, and flags `capacity_exceeded`. |
| `apps/embellishment/events.py` | Transactional outbox publisher to `aegis.events` (`ems.wip.delayed.v1`, `ems.qc.defect_spike.v1`, `ems.bundle.returned.v1`, `ems.autoplan.capacity_exceeded.v1`). |
| `apps/embellishment/worker.py` | Standalone RabbitMQ consumer (`ems-worker` container) listening on `ems.events.q` for `cms.bundle.ready_for_ems.v1` and idempotently creating `SupplierWIPBundle` rows inside `rls_scope` (`get_or_create`). |
| `apps/embellishment/views.py` & `serializers.py` | `RLSMixin` ViewSets: `EMSVendorViewSet`, `EmbTemplateViewSet`, `EMSDevelopmentViewSet` (`approve` + pure-stdlib AWS SigV4 `artwork-upload-url` for MinIO), `SendingPlanViewSet`, `SupplierWIPBundleViewSet` (`check-delays` emitting `ems.wip.delayed.v1`), `EMSMobileScanViewSet` (Redis `SET NX EX` fast-path + Postgres unique `Idempotency-Key` guard), `ReceiveGRNViewSet`, `EMSQualityInspectionViewSet`, `EMSAutoPlanRecommendView`. |
| `apps/embellishment/migrations/0001..0002` | Schema migrations for all 9 `ems.*` tables. |
| `tests/conftest.py` & `tests/test_phase2_ems.py` | Tests template + development + SigV4 MinIO URL + approval, vendor + auto-plan + sending plan + idempotent duplicate scan (`201` then `200` same ID) + delay check + GRN shortage + QC failure status update. |

#### D. `services/_template-service/`
Cookiecutter-style template cloned by `tools/scaffold/new_service.py` whenever you create a new ERP microservice (e.g., `pms`, `qms`, `scm`).

---

### 4.4 AI & ML Runtime Microservices — `ai-services/`

#### A. `ai-services/mcp-gateway-service/` (`:8004`, Stateless)
Permission-aware ERP tool gateway sitting between AI agents and ERP microservices.

| File | Business / Application Logic |
| :--- | :--- |
| `server.py` | Verifies caller RS256 JWT via JWKS; filters 9 read-only tools (`core_get_order_book`, `cms_get_cut_orders`, `cms_get_rolls`, `cms_get_lay_qc`, `cms_get_rsms_scenarios`, `ems_get_vendors`, `ems_get_wip_bundles`, `ems_get_delayed_bundles`, `ems_get_qc_defects` + spec aliases) by `entitled_modules` & `permissions`; forwards caller JWT & `X-Correlation-ID` through Caddy; enforces `2.5s` timeout + stateful `ServiceCircuitBreaker` (`CLOSED → OPEN → HALF_OPEN`); exposes REST `/tools`, Streamable HTTP MCP JSON-RPC `/api/v1/mcp/rpc`, SSE `/api/v1/mcp/sse`, `/api/v1/mcp/circuit-status`, `/metrics`, and OpenAPI `/api/v1/mcp/openapi.json`. |
| `tests/test_mcp_gateway.py` | Verifies RBAC tool filtering, circuit breaker opening after 3 consecutive failures, and MCP JSON-RPC `tools/list` + denied `tools/call`. |

#### B. `ai-services/ai-orchestrator-service/` (`:8001`, Schema: `ai`, User: `ai_usr`)
Multi-agent supervisor, System 1 event worker, and Human-in-the-Loop (HITL) approval service.

| File | Business / Application Logic |
| :--- | :--- |
| `auth.py` | FastAPI dependency `require_ai_principal` verifying RS256 JWT via JWKS and enforcing `ai` module entitlement (`403 MODULE_NOT_ENTITLED`). |
| `agents.py` | Implements `CuttingRiskAgent`, `RSMSAdvisorAgent`, `EMSVendorRiskAgent`, and `AegisSupervisor` (`run_supervisor`). Extracts target `SO-*` from question, fans out permitted tools via `mcp-gateway`, calls `ml-inference` for wastage/turnaround quantiles, handles partial outages cleanly (`degraded=True, degraded_services=[...]`), and synthesizes conclusions via local Ollama (`host.docker.internal:11434`) with deterministic grounded fallback. |
| `main.py` | FastAPI endpoints: `/health`, `/metrics`, `GET /api/v1/ai/assessments`, `POST /api/v1/ai/ask` (enforces `ai.assistant.ask`, saves `ai.deliberations` + draft `ai.approval_requests` under `SET LOCAL app.tenant_id`, echoes `X-Correlation-ID`), `GET /api/v1/ai/approvals`, `POST /api/v1/ai/approvals/{id}/decide` (enforces `ai.approval.decide`). |
| `events/worker.py` | Async `aio-pika` RabbitMQ consumer (`ai-worker` container) listening on `ai.events.q`, deduplicating via `ai.processed_events`, and inserting tenant-scoped System 1 reflex assessments into `ai.assessments`. |
| `tests/test_phase1_ai.py` | Verifies missing Bearer rejection, `ai.assistant.ask` `403`, degraded partial-outage response, `SO-*` extraction, and `RSMSAdvisorAgent`. |

#### C. `ai-services/ml-inference-service/` (`:8003`, Stateless)
Serves calibrated LightGBM + Split-CQR predictions with asynchronous Champion/Challenger shadow scoring.

| File | Business / Application Logic |
| :--- | :--- |
| `app.py` | Loads trained Champion (`Production`) & Challenger (`Staging`) `.joblib` bundles from `/models` (mounted from `ml-pipelines/artifacts/`) with heuristic fallback; serves `POST /api/v1/ml/predict/cms-wastage`, `POST /api/v1/ml/predict/ems-turnaround`, `GET /api/v1/ml/model-status`, `GET /api/v1/ml/shadow-log`, and Prometheus `/metrics`; runs Staging shadow predictions via `BackgroundTasks`; echoes `X-Correlation-ID`. |
| `Dockerfile` | Installs `libgomp1` (required by LightGBM on Debian slim) + `uv` venv. |
| `tests/test_ml_inference.py` | Verifies monotonic `q10 <= q50 <= q90`, `X-Correlation-ID` header echo, and shadow log recording. |

---

### 4.5 Batch MLOps & AI Evaluation Suite — `ml-pipelines/`

| File | Business / Application Logic |
| :--- | :--- |
| `data/cms_ems_generator.py` | Generates realistic synthetic cutting-floor wastage and embellishment-vendor turnaround training datasets. |
| `features/contracts.py` | Pandera `DataFrameSchema` contracts (`CMS_WASTAGE_SCHEMA`, `EMS_TURNAROUND_SCHEMA`) rejecting negative quantities or out-of-range metrics before training/scoring. |
| `models/cqr_lgbm.py` | Trains LightGBM quantile regressors (`alpha=0.10, 0.50, 0.90`) with Split Conformalized Quantile Regression (`cqr_q_hat`) guaranteeing ~80% empirical interval coverage on held-out calibration/test splits. |
| `training/train_and_register.py` | CLI pipeline training all 4 Champion (`Production`) & Challenger (`Staging`) models, saving `.joblib` bundles + `manifest.json` to `ml-pipelines/artifacts/`, and logging runs/artifacts to MLflow + MinIO S3 when `MLFLOW_TRACKING_URI` is set. |
| `eval/drift.py` | Computes Population Stability Index (PSI) and Kolmogorov-Smirnov (KS) two-sample drift tests. |
| `tests/test_ml_pipelines.py` | Unit tests verifying Pandera contract rejection, PSI/KS drift detection, and end-to-end 4-model CQR training. |
| `agent_evals/scenarios.yaml` & `test_agent_evals_redteam.py` | Live golden-set multi-agent evaluation + red-team security suite (cross-tenant prompt injection, RBAC tool isolation, Beta entitlement `403`, unauthorized HITL `/decide` `403`, and live `lgbm_cqr` verification). |

---

### 4.6 Infrastructure, Scripts & Tools — `infra/` & `tools/`

| File | Purpose & Logic |
| :--- | :--- |
| `infra/gateway/Caddyfile` | Single `:80` ingress: redirects `/` → `/docs/`, serves `/swagger-config.json`, proxies `/api/v1/{core,cms,ems,ai,ml,mcp}/*`, and runs `preserve_or_mint_correlation_id` (preserves caller `X-Correlation-ID`, mints UUID only if absent). |
| `infra/swagger-hub/swagger-config.json` | Registers all 6 microservice OpenAPI URLs in one Unified Swagger UI dropdown at `http://localhost/docs`. |
| `infra/postgres/init-schemas.sql` | Bootstraps `pgvector`/`pg_trgm`/`pgcrypto`, locks down `public`, creates `core`/`cms`/`ems`/`ai` schemas, creates `*_migrator` & `*_usr` roles with default privileges, and defines fail-closed `core.current_tenant_id()` / `core.current_branch_id()`. |
| `infra/postgres/02-order-book-rls-views.sql` | Enables `FORCE RLS` on `core.order_book_entries`, creates `v_order_book_cms_v1` & `v_order_book_ems_v1` (`security_invoker = true, security_barrier = true`), and revokes/re-grants **column-level `SELECT`** excluding `unit_fob_usd`. |
| `infra/postgres/03-ai-schema-tables.sql` | Runs as `SET ROLE ai_migrator` in `/docker-entrypoint-initdb.d/` to create `ai.*` tables + `FORCE RLS`. |
| `infra/postgres/04-cms-rls.sql` / `05-ems-rls.sql` | Enables fail-closed `FORCE RLS` across all 10 `cms.*` tables and all 9 `ems.*` tables. |
| `infra/postgres/pgbouncer.ini` & `userlist.txt` | Transaction-mode connection pooling (`max_prepared_statements=200`, `ignore_startup_parameters=extra_float_digits,options`) for runtime `*_usr` roles. |
| `infra/rabbitmq/rabbitmq.conf` & `definitions.json` | Pre-declares `aegis.events` (topic), `aegis.dlx`, `aegis.dlq`, `ai.events.q`, `cms.events.q`, `ems.events.q`, and CMS ↔ EMS ↔ AI bindings. |
| `infra/observability/prometheus.yml` | Scrapes `/metrics` from `ml-inference:8003`, `ai-orchestrator:8001`, and `mcp-gateway:8004`. |
| `infra/observability/loki-config.yml` | Single-binary Loki 3 log storage config. |
| `infra/observability/grafana/provisioning/datasources/datasources.yml` | Auto-provisions Prometheus (default) & Loki datasources in Grafana. |
| `infra/scripts/check-schemas.sh` | Verifies extensions, schemas, cross-schema write/read denial, and `unit_fob_usd` column denial for `cms_usr`. |
| `tools/scaffold/new_service.py` | Scaffolds a new Django microservice from `services/_template-service/` (`python tools/scaffold/new_service.py qms`). |
| `tools/checks/verify_phase3_gate.py` | 7-point automated live Pre-ORIGIN readiness gate testing Gateway/Swagger, RLS, entitlements, RBAC, AI permission inheritance, 360° synthesis, and ML shadow logging. |

---

## 5. Complete Tech Stack & Tools

| Layer | Technologies & Tools |
| :--- | :--- |
| **ERP Microservices** | Python 3.12, Django 5, Django REST Framework (DRF), `drf-spectacular` (OpenAPI 3), Gunicorn, `psycopg3` |
| **AI & MCP Services** | FastAPI, Uvicorn, Pydantic v2, `httpx` (async), `aio-pika` (async RabbitMQ), Streamable HTTP/SSE MCP JSON-RPC 2.0, local Ollama (`host.docker.internal:11434`) |
| **Database & Pooling** | PostgreSQL 16 + `pgvector` + `pg_trgm` + `pgcrypto`, Schema-per-Service isolation, Fail-closed `FORCE ROW LEVEL SECURITY`, `security_invoker` views + column-level grants, PgBouncer (`transaction` mode) |
| **Messaging, Cache & Storage** | RabbitMQ 3.13 (Topic Exchange + DLX/DLQ + Transactional Outbox), Redis 7 (`Idempotency-Key` `SET NX EX`), MinIO (`pgsty/silo` S3-compatible object store with AWS SigV4 presigned URLs) |
| **API Gateway & Docs** | Caddy 2 (reverse proxy + `X-Correlation-ID` preservation), Swagger UI v5 Unified Hub (`http://localhost/docs`) |
| **ML & MLOps** | LightGBM (Quantile Regression), Split Conformalized Quantile Regression (CQR), `scikit-learn`, `pandas`, `numpy`, `scipy` (PSI + KS drift), Pandera (data contracts), `joblib`, MLflow v2.17 (backed by MinIO S3) |
| **Observability** | `structlog` (JSON logs), Prometheus (`:9090`), Grafana (`:3001`), Loki (`:3100`), Langfuse (`:3002`), `prometheus-client` |
| **Tooling & Quality** | `uv` (dependency & venv management), `pytest` + `pytest-django`, `ruff` (lint + format), WSL2 Ubuntu Docker Engine |

---

## 6. Docker Compose Files & Execution Guide

### Why There Are 5 Modular `docker-compose.*.yml` Files
Splitting Compose by architectural layer lets you start only what you need (saving RAM in WSL2) while sharing one Docker network (`aegis_ms_network`):

| Compose File | Purpose & Containers Started |
| :--- | :--- |
| `infra/compose/docker-compose.base.yml` | **Core Infrastructure Rails:** `postgres` (`:5433`), `pgbouncer` (`:6432`), `redis` (`:6379`), `rabbitmq` (`:5672`, UI `:15672`), `minio` (`:9000`, UI `:9001`), `swagger-hub`, `caddy` (`:80`). Runs `init-schemas.sql` + `03-ai-schema-tables.sql` on fresh DB boot. |
| `infra/compose/docker-compose.erp.yml` | **ERP Microservices + Zero-Touch Migrators:** One-shot `core-migrate`, `cms-migrate`, `ems-migrate` (run `migrate` + RLS SQL + `seed_rbac` as `*_migrator` on `:5432`), followed by `platform-core`, `cms-service`, `ems-service`, and `ems-worker` (all running strictly as least-privilege `*_usr` via PgBouncer `:6432`). |
| `infra/compose/docker-compose.ai.yml` | **AI Runtime:** `mcp-gateway` (`:8004`), `ai-orchestrator` (`:8001`), and `ai-worker` (RabbitMQ consumer). |
| `infra/compose/docker-compose.mlops.yml` | **ML Serving & Optional MLflow:** `ml-inference` (`:8003`, mounts `ml-pipelines/artifacts:/models:ro`) + optional `mlflow` (`:5000`, enabled with `--profile mlops`, backed by MinIO S3). |
| `infra/compose/docker-compose.obs.yml` | **Optional Observability (`--profile obs`):** `prometheus` (`:9090`), `loki` (`:3100`), `grafana` (`:3001`), `langfuse` (`:3002`). |

### Exact Commands to Run Everything (from WSL2 Ubuntu)

```bash
cd /mnt/c/Users/sahan/Desktop/project/aegischain-AI

# 1. Start Standard ERP + AI + ML Stack (Daily Development)
docker compose --env-file .env \
  -f infra/compose/docker-compose.base.yml \
  -f infra/compose/docker-compose.erp.yml \
  -f infra/compose/docker-compose.ai.yml \
  -f infra/compose/docker-compose.mlops.yml up -d --build

# 2. Start FULL Stack including MLflow + Prometheus + Grafana + Loki + Langfuse
docker compose --env-file .env \
  -f infra/compose/docker-compose.base.yml \
  -f infra/compose/docker-compose.erp.yml \
  -f infra/compose/docker-compose.ai.yml \
  -f infra/compose/docker-compose.mlops.yml \
  -f infra/compose/docker-compose.obs.yml \
  --profile mlops --profile obs up -d --build

# 3. Stop everything (keep Postgres/MinIO data)
docker compose --env-file .env \
  -f infra/compose/docker-compose.base.yml \
  -f infra/compose/docker-compose.erp.yml \
  -f infra/compose/docker-compose.ai.yml \
  -f infra/compose/docker-compose.mlops.yml \
  -f infra/compose/docker-compose.obs.yml \
  --profile mlops --profile obs down

# 4. Full clean reset (wipes DB volume; *-migrate jobs auto-rebuild & seed everything!)
docker compose --env-file .env \
  -f infra/compose/docker-compose.base.yml \
  -f infra/compose/docker-compose.erp.yml down -v
```

### Local Service URLs
- **Unified Swagger UI (All 6 Services):** `http://localhost/docs`
- **RabbitMQ Management:** `http://localhost:15672` (`aegis_mq` / `change_me_rabbitmq_pass`)
- **MinIO Console:** `http://localhost:9001` (`aegis_minio` / `change_me_minio_pass`)
- **MLflow UI (`--profile mlops`):** `http://localhost:5000`
- **Prometheus / Grafana / Langfuse (`--profile obs`):** `:9090` / `:3001` (`admin`/`admin`) / `:3002`

### Run All Verification & Test Suites (PowerShell)
```powershell
# Unit Tests (22 tests offline)
cd libs/aegis-py-common; uv run pytest -v; cd ../..
cd services/platform-core-service; uv run --extra dev pytest -v; cd ../..
cd services/cms-service; uv run --extra dev pytest -v; cd ../..
cd services/ems-service; uv run --extra dev pytest -v; cd ../..
cd ai-services/ai-orchestrator-service; uv run --extra dev pytest -v; cd ../..
cd ai-services/mcp-gateway-service; uv run --extra dev pytest -v; cd ../..
cd ml-pipelines; uv run --extra dev pytest -v tests; cd ..

# Live Integration, Security & Red-Team Gates (requires running WSL2 stack)
wsl bash infra/scripts/check-schemas.sh
python tools/checks/verify_phase3_gate.py
cd ml-pipelines; uv run --extra dev pytest -v agent_evals; cd ..
```

---

## 7. How to Develop Further — Step-by-Step Developer Playbook

### 7.1 Adding a New ERP Microservice (e.g., `pms` Sewing or `qms` Quality)
1. **Scaffold the service:**
   ```bash
   python tools/scaffold/new_service.py pms
   ```
2. **Register schema & DB roles:**
   - Add `'pms'` to `services TEXT[]` in `infra/postgres/init-schemas.sql`.
   - Add `"pms_usr" "pms_usr_dev_pass"` to `infra/postgres/userlist.txt`.
   - Create `infra/postgres/06-pms-rls.sql` enabling `FORCE ROW LEVEL SECURITY` on all `pms.*` tables.
3. **Wire Compose, Gateway & Swagger Hub:**
   - Add `pms-migrate` (`pms_migrator` on `postgres:5432`) and `pms-service` (`pms_usr` on `pgbouncer:6432`) to `infra/compose/docker-compose.erp.yml` (include `caddy` in `ALLOWED_HOSTS`).
   - Add a `handle /api/v1/pms/*` block with `import preserve_or_mint_correlation_id` in `infra/gateway/Caddyfile`.
   - Register `/api/v1/pms/schema/` in `infra/swagger-hub/swagger-config.json`.
4. **Register permissions & entitlements:**
   - Add `pms.*` permission codes in `services/platform-core-service/apps/identity/management/commands/seed_rbac.py` and entitle tenants via `TenantEntitlement`.

### 7.2 Adding a New Model & API Endpoint to an Existing Service (`cms` or `ems`)
1. Inherit from `TenantBranchScopedModel` (`aegis_common.models`) so `id`, `tenant_id`, `branch_id`, `version`, and audit fields are standardized.
2. Wrap every ViewSet action in `RLSMixin._run_scoped()` (`rls_scope`) and set `module_code` + `action_permissions`.
3. Add the new table name to `infra/postgres/04-cms-rls.sql` (or `05-ems-rls.sql`) so `FORCE RLS` is enforced.
4. Generate migrations (`makemigrations`), write unit tests in `services/<svc>/tests/`, and rebuild (`docker compose ... up -d --build` — `*-migrate` applies the migration & RLS automatically!).

### 7.3 Adding a New Cross-Service RabbitMQ Event
1. Publish via `emit_cms_event(...)` / `emit_ems_event(...)` using the `<domain>.<entity>.<verb>.v1` naming convention (writes to `outbox_events` and publishes on `transaction.on_commit()`).
2. Add the queue binding in `infra/rabbitmq/definitions.json` if a new service queue should receive it (`ai.events.q` already receives `cms.#` and `ems.#`).
3. Make every consumer idempotent (`get_or_create` or `processed_events` table) and wrap DB writes in `rls_scope(tenant_id=..., branch_id=...)`.

### 7.4 Exposing a New Read-Only Tool to AI Agents
1. Add a `ToolSpec` entry to `TOOL_CATALOG` in `ai-services/mcp-gateway-service/server.py` with its exact `module_code` and `required_permission` (never expose write endpoints directly to LLMs — writes must go through `ai.approval_requests` HITL).
2. Consume the tool output inside a dedicated agent function in `ai-services/ai-orchestrator-service/agents.py`.
3. Add a golden-set and red-team test case in `ml-pipelines/agent_evals/scenarios.yaml`.

### 7.5 Retraining or Adding a New ML Model
1. Add/update data contract in `ml-pipelines/features/contracts.py`.
2. Add training logic in `ml-pipelines/training/train_and_register.py` using `train_cqr_lgbm(...)` (always produce both `Production` Champion and `Staging` Challenger artifacts).
3. Run `cd ml-pipelines && uv run python -m training.train_and_register` (set `MLFLOW_TRACKING_URI=http://localhost:5000` when `--profile mlops` is running to log directly into MLflow + MinIO S3).
4. Restart `aegis_ms_ml_inference` (`docker restart aegis_ms_ml_inference`) to hot-load the new `.joblib` artifacts from `/models`.

### 7.6 Next Recommended Cleanup Task
- Update `.github/workflows/ci.yml` and `.github/workflows/eval.yml` to run the new microservices `pytest` suites + `ml-pipelines/agent_evals/`, then safely archive or remove the legacy monolith folders (`erp_core/`, `aegis_ai/`, `ml/`, `mcp/`, `docker/`, and root `docker-compose.yml`).
