# 05 — Phased Migration Implementation Plan (Monolith → AI-Ready Microservices)

> **Goal:** Migrate `aegischain-AI` from a single Django monolith (`erp_core`) to an **AI-ready, backend-first Microservices Architecture** (matching **ORIGIN v2.2 + ADR 0001**) in **4 incremental phases** — keeping all existing tests green at every step using the **Strangler Fig** pattern.
>
> **Environment:** Local **Windows + WSL2 (Ubuntu) Docker**, zero frontend (managed via **Unified Swagger UI at `http://localhost/docs`** + Postman/Bruno + `pytest`).

---

## Execution Rules

1. **Do not delete `erp_core/` until Phase 2 passes.** New microservices stand up alongside the existing stack so `make test` never breaks.
2. **Finish Phase 0 completely before writing any domain model.** Every service depends on `infra/postgres/init-schemas.sql`, `libs/aegis-py-common/`, and the Unified Swagger Hub.
3. **One PR / commit per numbered step** (`0.1`, `0.2`, …) with verification commands run before moving on.
4. **Everything stays WSL2-friendly:** enforce `LF` line endings via `.gitattributes`, use Docker named volumes for stateful services, and use Compose profiles (`base`, `erp`, `ai`, `mlops`, `obs`) so laptop RAM stays low.

---

## Phase 0 — Infrastructure Rails & Unified Swagger Hub (Week 1)

**Goal:** Stand up the shared microservices foundation — central PostgreSQL 16 (`aegis_db`) with schema-per-service + `pgvector` + least-privilege users + PgBouncer, Redis 7, RabbitMQ, Caddy Gateway, Unified Swagger Hub, and `libs/aegis-py-common/` — without breaking existing `erp_core` or `aegis_ai`.

### Step 0.1 — WSL2 Hygiene & Environment Template
- **Create `.gitattributes`** at repo root enforcing `eol=lf` for `*.sh`, `*.py`, `*.sql`, `*.yml`, `Dockerfile*`.
- **Update `.env.example`** to add microservices variables (while keeping existing `erp_core` vars intact):
  - Per-service DB users/passwords (`CORE_DB_USER`, `INVENTORY_DB_USER`, `PROCUREMENT_DB_USER`, `SALES_DB_USER`, `CMS_DB_USER`, `EMS_DB_USER`, `AI_DB_USER` + migrator users).
  - `RABBITMQ_USER`, `RABBITMQ_PASSWORD`, `REDIS_URL`, `MINIO_ROOT_USER`, `MINIO_ROOT_PASSWORD`.
  - `JWT_ISSUER=aegischain-core`, `JWT_PRIVATE_KEY_PATH` / `JWT_PUBLIC_KEY_URL=http://platform-core:8000/api/v1/core/.well-known/jwks.json`.
  - `LLM_BASE_URL=http://host.docker.internal:11434` (reaches Windows-hosted Ollama from WSL2 Docker).

### Step 0.2 — Central PostgreSQL Schema-per-Service & PgBouncer
- **Create `infra/postgres/init-schemas.sql`:**
  - Enable `pgvector` (`CREATE EXTENSION IF NOT EXISTS vector;`) and `pg_trgm`.
  - Create schemas: `core`, `inventory`, `procurement`, `sales`, `cms`, `ems`, `ai`.
  - Create least-privilege runtime users (`core_usr`, `inventory_usr`, `procurement_usr`, `sales_usr`, `cms_usr`, `ems_usr`, `ai_usr`) and separate migration users (`*_migrator`).
  - Set `REVOKE ALL ON SCHEMA public FROM PUBLIC;` and grant each runtime user **RW only on its own schema**, **USAGE on `core`** (views granted in Phase 1 with `security_invoker = true`), and **ZERO access** to other business schemas.
  - Set per-user `statement_timeout = '10s'` and `CONNECTION LIMIT`.
- **Create `infra/postgres/pgbouncer.ini` & `infra/postgres/userlist.txt.template`:**
  - `pool_mode = transaction`, `max_prepared_statements = 200`, `default_pool_size = 20`.

### Step 0.3 — RabbitMQ Topology & Caddy Gateway + Unified Swagger Hub
- **Create `infra/rabbitmq/definitions.json`:**
  - Topic exchange `aegis.events` + Dead-Letter Exchange `aegis.dlx` + DLQ `aegis.dlq`.
  - Queues: `ai.events.q` (binds `inventory.#`, `procurement.#`, `sales.#`, `cms.#`, `ems.#`), `cms.events.q`, `ems.events.q`.
- **Create `infra/swagger-hub/swagger-config.json`:**
  - Aggregates OpenAPI specs for `Platform Core`, `Inventory`, `Procurement`, `Sales`, `CMS`, `EMS`, `AI Orchestrator`, and `ML Inference` in one dropdown.
- **Create `infra/gateway/Caddyfile`:**
  - Injects `X-Correlation-ID` if missing.
  - Routes `/docs*` → `swagger-hub:8080`, `/api/v1/core/*` → `platform-core:8000`, `/api/v1/inventory/*` → `inventory-service:8000`, `/api/v1/procurement/*` → `procurement-service:8000`, `/api/v1/sales/*` → `sales-service:8000`, `/api/v1/cms/*` → `cms-service:8000`, `/api/v1/ems/*` → `ems-service:8000`, `/api/v1/ai/*` → `ai-orchestrator:8001`, `/api/v1/ml/*` → `ml-inference:8003`.

### Step 0.4 — Modular Docker Compose (`infra/compose/`) & `Makefile`
- **Create `infra/compose/docker-compose.base.yml`** (profile `core`):
  - `postgres` (`pgvector/pgvector:pg16`, mounts `init-schemas.sql`), `pgbouncer`, `redis`, `rabbitmq` (management UI on `:15672`), `minio` (`:9000` / `:9001`), `caddy` (`:80`), `swagger-hub`.
  - All stateful data uses **named Docker volumes** (WSL2-safe).
- **Update `Makefile`** with non-breaking targets: `make up-infra`, `make down-infra`, `make check-schemas`, `make up-core`, `make up-ai`, `make seed-rbac`, `make test-rbac`.

### Step 0.5 — Shared Python Library (`libs/aegis-py-common/`)
- **Create `libs/aegis-py-common/pyproject.toml`** and package `aegis_common/`:
  - `models/`: `BaseUUIDModel`, `TimeStampedModel`, `TenantBranchScopedModel`, `VersionMixin` (optimistic locking), `AuditMixin`.
  - `auth/`: RS256 JWKS JWT verification + `AegisPrincipal` (carries `user_id`, `tenant_id`, `active_branch_id`, `active_department`, `entitled_modules`, `permissions`, `is_super_admin`).
  - `rbac/`: DRF permission classes `HasModuleEntitlement` (`403 MODULE_NOT_ENTITLED`) and `HasBranchDeptPermission` (`403 PERMISSION_DENIED`), plus `TenantRLSMiddleware` executing `SET LOCAL app.tenant_id` and `SET LOCAL app.branch_id` inside `transaction.atomic()`.
  - `events/`: `OutboxEvent` abstract model, RabbitMQ publisher helper, and `IdempotencyKeyMixin` (backed by Redis).
  - `logging/`: `structlog` JSON formatter binding `correlation_id`, `tenant_id`, `service`.
  - `health/`: `/health/live` and `/health/ready` views.
- **Add unit tests** in `libs/aegis-py-common/tests/` (JWT verification, entitlement/permission checks, correlation ID propagation).

### Step 0.6 — Service Scaffold Template (`services/_template-service/`)
- Create a minimal, runnable Django 5 + DRF + `drf-spectacular` + `aegis-py-common` template with PgBouncer-safe settings (`CONN_MAX_AGE = 0`, `DISABLE_SERVER_SIDE_CURSORS = True`, `search_path=<schema>,core`) and `tools/scaffold/new_service.py` (`make new-service name=<svc>`).

### Phase 0 Exit Criteria
- [ ] `make up-infra` starts Postgres (`aegis_db`), PgBouncer, Redis, RabbitMQ, MinIO, Caddy, and Swagger Hub with all healthchecks green.
- [ ] `http://localhost/docs` loads the Unified Swagger UI in your Windows browser.
- [ ] `psql` test confirms `inventory_usr` can write to `inventory`, cannot write to `core`, and gets `permission denied` on `procurement` and `ai`.
- [ ] `cd libs/aegis-py-common && uv run pytest` passes 100%, and existing `make test` remains green.

---

## Phase 1 — Extract `platform-core-service` & Decouple the `ai` Schema (Weeks 2–3)

**Goal:** Build the central IAM / Org Hierarchy / Entitlements / Order Book service (`platform-core-service`), move all AI tables out of Django into `ai-orchestrator-service`'s own `ai` schema, and switch `ai-worker` from raw SQL polling to RabbitMQ.

### Step 1.1 — Stand Up `services/platform-core-service/` (`core` Schema)
- Scaffold from `_template-service` with `search_path=core`.
- Implement apps:
  - `apps/tenancy/`: `Company` (Tenant), `Branch` (Factory/Plant), `Department` (`CUTTING`, `EMBELLISHMENT`, `SEWING`, `FINISHING`, etc.).
  - `apps/accounts/`: `core.users`, `/api/v1/core/auth/login/`, `/refresh/`, `/switch-context/`, `/.well-known/jwks.json` (RS256 keypair).
  - `apps/rbac/`: `Role`, `Permission`, `UserBranchDepartmentRole`, `GET /api/v1/core/me/context/`.
  - `apps/subscriptions/`: `Module`, `TenantEntitlement` (`trial | active | grace | read_only | locked`), Super Admin console APIs (`/api/v1/core/console/*`).
  - `apps/order_book/`: `Buyer`, `Style`, `SalesOrder`, `OrderLine` + SQL migration creating RLS-safe views `core.v_users_auth_v1`, `core.v_order_book_cms_v1`, `core.v_order_book_ems_v1` **with `WITH (security_invoker = true, security_barrier = true)`** and `FORCE ROW LEVEL SECURITY` on underlying tables.

### Step 1.2 — Backend-Only Seeder & Postman/Swagger Role Workflow
- Implement `python manage.py seed_rbac --reset-demo` seeding Super Admin, **Acme Apparel** (`Katunayake Plant` & `Kandy Plant`, departments `Cutting`, `Embellishment`, `Sewing`, `Ironing/Finishing`, entitled to `cms`, `ems`, `ai`), and **Beta Garments** (entitled to `cms` only) with role-specific test users.
- Add `postman/aegischain.collection.json` + `postman/environments/local-wsl.env.json` with auto-token-refresh scripts.

### Step 1.3 — Decouple `ai` Schema into `ai-services/ai-orchestrator-service/`
- Copy/move `aegis_ai/` → `ai-services/ai-orchestrator-service/`.
- Add **Alembic** migrations targeting `schema="ai"` (using `ai_migrator`) owning:
  - `ai.assessments` (with `tenant_id`, `branch_id`)
  - `ai.deliberations`
  - `ai.supplier_profiles`
  - `ai.approval_requests`
  - `ai.doc_chunks` (`vector(384)` for RAG SOPs)
- Add JWT verification middleware (using `platform-core`'s JWKS) + `ai` module entitlement check on `/api/v1/ai/*`.

### Step 1.4 — Switch `ai-worker` from Raw SQL Polling to RabbitMQ
- Replace raw `SELECT ... FROM core_outboxevent` in `events/outbox_consumer.py` with an async RabbitMQ consumer (`aio-pika`) listening on `ai.events.q` with `processed_events` idempotency and DLQ routing.
- Update `ai-worker` to write assessments/deliberations into `ai.assessments` / `ai.deliberations` using `ai_usr` (zero access to `core_*` tables).

### Phase 1 Exit Criteria
- [ ] `make seed-rbac` populates Companies, Branches, Departments, Entitlements, and Roles cleanly.
- [ ] In `http://localhost/docs`, logging in as Super Admin, Tenant Admin, Cutting Supervisor, and Sewing Operator returns scoped RS256 JWTs and accurate `/me/context/`.
- [ ] Automated `pytest` RLS test confirms Tenant B (`Beta Garments`) gets **0 rows** from Tenant A (`Acme Apparel`) across every endpoint and `core.v_*` view.
- [ ] Automated DB privilege test confirms `ai_usr` has **zero write access** to `core`.
- [ ] Publishing a test event to RabbitMQ `aegis.events` triggers `ai-worker` and writes an `ai.assessments` row in the `ai` schema.

---

## Phase 2 — Split `erp_core` into Domain Microservices + MCP Gateway (Weeks 4–5)

**Goal:** Decompose the remaining `erp_core` apps (`inventory`, `procurement`, `sales`) into independent microservices with zero cross-schema ForeignKeys, and upgrade `mcp/` into an HTTP/SSE permission-aware `mcp-gateway-service`.

### Step 2.1 — Extract `services/inventory-service/` (`inventory` Schema)
- Move `Product`, `Warehouse`, `InventoryBalance`, `StockMovement`, and QR scan endpoints into `services/inventory-service/`.
- Add `tenant_id`, `branch_id`, `FORCE RLS`, `Idempotency-Key` on scan POSTs, `select_for_update()` with sorted IDs, and `inventory.outbox_events` → RabbitMQ (`inventory.stock.scanned.v1`, `inventory.stock.low.v1`).

### Step 2.2 — Extract `services/procurement-service/` (`procurement` Schema)
- Move `Supplier`, `PurchaseOrder`, `PurchaseOrderLine`, `Shipment` into `services/procurement-service/`.
- **Replace Django `ForeignKey` to `Product`/`Warehouse`** with `product_id: UUIDField`, `product_code_snapshot: CharField`, `warehouse_id: UUIDField`.
- Publish `procurement.po.created.v1`, `procurement.shipment.delayed.v1` via outbox → RabbitMQ.

### Step 2.3 — Extract `services/sales-service/` (`sales` Schema)
- Move `SalesOrder`, `SalesOrderLine` into `services/sales-service/` (UUID + snapshot references to `Product`/`Warehouse`).
- Expose read-only demand history endpoint/view for `ml-inference-service` and publish `sales.order.created.v1`.

### Step 2.4 — Upgrade `mcp/` → `ai-services/mcp-gateway-service/` (HTTP/SSE)
- Move `mcp/erp_mcp_server.py` to `ai-services/mcp-gateway-service/server.py` running FastMCP over Streamable HTTP/SSE.
- Route all tool calls through Caddy Gateway (`/api/v1/{core,inventory,procurement,sales}/*`) forwarding the caller's **Bearer JWT** and **`X-Correlation-ID`**.
- Filter exposed tools by caller's JWT entitlements & permissions; add per-tool timeouts (`2.5s`) and circuit breakers returning structured `degraded` payloads when a downstream service is unreachable.

### Step 2.5 — Wire `ai-orchestrator-service` to `mcp-gateway-service` & Retire Legacy `erp_core`
- Replace `ERPClient` static-token calls in `ai-orchestrator-service` with `MCPGatewayClient`.
- Update Supervisor & Agents to handle partial service outages gracefully (`degraded=True`, explicit missing-source notes).
- Archive `erp_core/` (or remove once all migrated tests pass).

### Phase 2 Exit Criteria
- [ ] All 4 ERP services (`core`, `inventory`, `procurement`, `sales`) + `ai-orchestrator` appear in `http://localhost/docs` and pass `pytest`.
- [ ] **Fault-Isolation Test:** `docker compose stop procurement-service` → `inventory-service` continues with **0 errors**, and `POST /api/v1/ai/ask` returns `200 OK` with `degraded=True` instead of `500`.
- [ ] **Cross-Service Security Test:** `inventory_usr` cannot query `procurement` or `sales`; RBAC matrix (403 `MODULE_NOT_ENTITLED`, 403 `PERMISSION_DENIED`, 404 cross-branch/cross-tenant) passes 100%.

---

## Phase 3 — Productionize MLOps & Practice ORIGIN Modules (`cms` & `ems`) (Weeks 6–7)

**Goal:** Complete the MLOps lifecycle (MLflow + MinIO + batch pipelines + observability profiles) and use `make new-service` to build **ORIGIN's `cms-service` and `ems-service`** + their AI agents directly inside AegisChain.

### Step 3.1 — Productionize `ai-services/ml-inference-service/` & `ml-pipelines/`
- Move `ml/serving/` → `ai-services/ml-inference-service/` and `ml/{data,features,models,eval}/` → `ml-pipelines/`.
- Add `infra/compose/docker-compose.mlops.yml` (`--profile mlops`: MLflow + MinIO).
- Update `ml-inference-service` to load `Production` (Champion) and `Staging` (Shadow Challenger) models from MLflow/MinIO, validated by `pandera` contracts.
- Add CLI targets `make ml-train`, `make ml-backtest`, `make ml-drift` (Evidently).

### Step 3.2 — Enable Observability Profile (`--profile obs`)
- Add `infra/compose/docker-compose.obs.yml` (Prometheus, Grafana, Loki, Langfuse).
- Verify one QR scan or AI query produces a single unbroken `X-Correlation-ID` trace across `Caddy → ERP Service → RabbitMQ → ai-worker → mcp-gateway → ml-inference → Langfuse`.

### Step 3.3 — Practice ORIGIN's `cms-service` & `ems-service` + AI Agents
- Run `make new-service name=cms` (`cms` schema: Roll Master, Marker Library, Cut Order reading `core.v_order_book_cms_v1`, RSMS v1 rule-based scenario engine, Lay/Panel QC, Global Bundle IDs).
- Run `make new-service name=ems` (`ems` schema: Vendor Master, EM Development reading `core.v_order_book_ems_v1`, Auto-Plan, idempotent Mobile Scan, Supplier WIP, GRN, EMS QC).
- Wire RabbitMQ handoffs (`cms.bundle.ready_for_ems.v1`, `ems.bundle.returned.v1`) and verify cross-department handoff (Cutting creates bundle → Embellishment scans & receives it in the same Branch).
- Add `CuttingRiskAgent`, `RSMSAdvisorAgent`, and `EMSVendorRiskAgent` + CMS/EMS MCP tools to `ai-orchestrator-service` and `mcp-gateway-service`.

### Phase 3 Exit Criteria
- [ ] `make up-mlops` + `make ml-train` registers a LightGBM+CQR model in MLflow and `ml-inference-service` serves Champion + Shadow Challenger predictions.
- [ ] `cms-service` and `ems-service` run independently (stopping `cms-service` causes 0 errors in `ems-service`) and are fully manageable via `http://localhost/docs`.
- [ ] Asking `POST /api/v1/ai/ask` *"Why is SO-2026-221 at risk?"* synthesizes live Order Book + CMS Lay QC + EMS Vendor WIP data with citations and respects the caller's RBAC permissions.
