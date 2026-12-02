# 06 — AegisChain to ORIGIN ERP Transfer Checklist

> **Purpose:** Exact 1-to-1 transfer map so every production-tested pattern in **AegisChain** (`platform-core-service`, `cms-service`, `ems-service`, `aegis-py-common`, `mcp-gateway-service`, `ai-orchestrator-service`, `ml-inference-service`, `ml-pipelines/`) drops cleanly into **ORIGIN v2.2 + ADR 0001**.

---

## 1. Shared Foundation (`libs/aegis-py-common/` -> `origin-py-common/`)
- [x] **RS256 JWKS Auth (`auth/jwt_auth.py`):** Stateless JWT signature + `iss`/`aud` verification cached via `PyJWKClient`.
- [x] **Module Entitlement + RBAC (`rbac/permissions.py`):** `HasModuleEntitlement` (`403 MODULE_NOT_ENTITLED`) + `HasBranchDeptPermission` (Department is an RBAC scope, never a hard DB row filter).
- [x] **PgBouncer-Safe RLS (`rbac/rls.py`):** `rls_scope()` executes `SET LOCAL app.tenant_id` / `app.branch_id` inside `transaction.atomic()` — zero connection-pool state bleed.
- [x] **Structured Logging & Tracing (`logging/structured.py`):** `CorrelationIDMiddleware` + `structlog` JSON renderer paired with Caddy `preserve_or_mint_correlation_id`.
- [x] **Outbox Base (`events/outbox.py`) & Base Models (`models/base.py`):** `BaseUUIDModel`, `TenantBranchScopedModel`, optimistic-lock `version`, `OutboxEventBase`.

## 2. Central PostgreSQL 16 & Schema Isolation (ADR 0001)
- [x] **Schema-per-Service (`infra/postgres/init-schemas.sql`):** `core`, `cms`, `ems`, `ai` schemas with separate `*_migrator` (DDL owner, direct `:5432`) and `*_usr` (DML-only, PgBouncer `:6432`, `statement_timeout=10s`, `CONNECTION LIMIT 30`).
- [x] **Zero-Touch Migration Init Jobs (`infra/compose/docker-compose.erp.yml`):** One-shot `core-migrate`, `cms-migrate`, `ems-migrate` containers run `manage.py migrate` + RLS SQL (`02`, `04`, `05`) before runtime `*_usr` containers start.
- [x] **Versioned Order Book Views (`infra/postgres/02-order-book-rls-views.sql`):** `core.v_order_book_cms_v1` and `core.v_order_book_ems_v1` with `WITH (security_invoker = true, security_barrier = true)` + **strict column-level `GRANT SELECT (...)`** blocking `unit_fob_usd` even on raw SQL queries.
- [x] **Verification Script (`infra/scripts/check-schemas.sh`):** Automated CI/CD check confirming cross-schema write denial and `unit_fob_usd` column denial.

## 3. Domain Microservices (`services/`)
- [x] **`platform-core-service` (`core` schema):** `Company -> Branch -> Department -> TenantEntitlement -> CoreUser -> Role/Permission -> UserBranchDepartmentRole`, `seed_rbac`, RS256 `/auth/login/`, `/auth/switch-context/`, `/me/context/`, `/.well-known/jwks.json`, `/order-book/`.
- [x] **`cms-service` (`cms` schema):** `OrderBookCMSView`, `FabricRoll` + deadlock-safe `reserve-atomic`, `RollInspection`, immutable `RollLedger`, `Marker`, `CutOrder` (+ `409` optimistic lock), RSMS v1, `LayQCInspection`, `CutPanelQC` -> auto `RecutRequest`, `CutBundle` (Global Bundle ID + QR/barcode + `dispatch-ems`), `FORCE RLS` on all 10 tables.
- [x] **`ems-service` (`ems` schema):** `OrderBookEMSView`, `EMSVendor`, `EmbTemplate`, `EMSDevelopment` (+ MinIO SigV4 presigned artwork upload), `AutoPlan` + `SendingPlan`, `SupplierWIPBundle` (+ `check-delays` emitting `ems.wip.delayed.v1`), `EMSMobileScan` (+ Redis `Idempotency-Key`), `ReceiveGRN`, `EMSQualityInspection`, `ems-worker` (`cms.bundle.ready_for_ems.v1`), `FORCE RLS` on all 9 tables.

## 4. AI, MCP Gateway & MLOps (`ai-services/` & `ml-pipelines/`)
- [x] **`mcp-gateway-service`:** Permission-filtered read-only ERP tools (9 tools + spec aliases), per-service stateful `ServiceCircuitBreaker`, `2.5s` timeouts, Streamable HTTP/SSE MCP RPC (`/api/v1/mcp/rpc`, `/api/v1/mcp/sse`), registered in Caddy & Swagger Hub.
- [x] **`ai-orchestrator-service` (`ai` schema):** `CuttingRiskAgent`, `RSMSAdvisorAgent`, `EMSVendorRiskAgent`, `AegisSupervisor`, `SO-*` scoping, local Ollama synthesis with deterministic fallback, `degraded=True` partial-outage survival, HITL `ai.approval_requests` + `/decide`, RabbitMQ `ai-worker`.
- [x] **`ml-pipelines/` & `ml-inference-service`:** Pandera data contracts, LightGBM Quantile + Split-CQR calibration (`q10`/`q50`/`q90`), Champion (`Production`) + Challenger (`Staging`) shadow scoring, MLflow backed by MinIO S3 (`--profile mlops`), PSI/KS drift checks.
- [x] **Observability (`--profile obs`) & Evals:** Prometheus, Grafana (auto-provisioned Prometheus + Loki datasources), Loki, Langfuse, `ml-pipelines/agent_evals/` golden-set & RBAC/prompt-injection red-team suite.

## 5. Pre-Production Hardening Checklist for ORIGIN Deployment
1. Replace dev passwords in `.env`, `init-schemas.sql`, and `userlist.txt` with secret-manager injected credentials.
2. Mount RS256 signing keys from Vault / AWS KMS instead of `/tmp/aegis_jwt_keys` volume.
3. Set `DEBUG=False`, `AUTO_SEED_DEMO=false`, and restrict `ALLOWED_HOSTS` to production ingress hostnames.
4. Run `ml-pipelines/training/train_and_register.py` on historical ORIGIN cutting & embellishment tables via a read-replica extract before enabling production ML alerts.
5. Gate every PR in CI with `pytest` across all services + `infra/scripts/check-schemas.sh` + `ml-pipelines/agent_evals/test_agent_evals_redteam.py`.
