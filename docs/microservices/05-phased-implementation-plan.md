# 05 — Revised Phased Implementation Plan (Aligned with ORIGIN ERP)

> **Goal:** Build **AegisChain** as an **AI-ready, backend-first Microservices ERP** matching **ORIGIN v2.2 + ADR 0001** — focusing on **`platform-core-service` + `cms-service` + `ems-service` + AI/MLOps** (with legacy `inventory`, `procurement`, and `sales` modules removed from Phase 2 because they are excluded from the current ORIGIN delivery and developed separately).
>
> **Environment:** Local **Windows + WSL2 (Ubuntu) Docker Engine**, zero frontend (managed via **Unified Swagger UI at `http://localhost/docs`** + Postman/Bruno + `pytest`).

---

## Scope Update Summary (v2 — 2026-11-24)
- **Removed from Phase 2:** `inventory-service`, `procurement-service`, and `sales-service` (excluded from current ORIGIN scope; legacy `erp_core/` remains untouched/archived as reference).
- **Added to Phase 2:** **`cms-service`** (`cms` schema — Cutting, Fabric Rolls, Markers, RSMS v1, Lay/Panel QC, Global Bundle IDs) and **`ems-service`** (`ems` schema — Embellishment Dev, Auto-Plan, Mobile Scans, Supplier WIP, GRN, QC), plus CMS ↔ EMS RabbitMQ handoffs.
- **Kept in Phase 2:** **`mcp-gateway-service`** (FastMCP over HTTP/SSE with RS256 JWT forwarding, RBAC tool filtering, timeouts, and circuit breakers) wired into **`ai-orchestrator-service`** with graceful `degraded=True` partial-outage handling.

---

## Phase 0 — Infrastructure Rails & Unified Swagger Hub — ✅ COMPLETED
- `.gitattributes` (WSL2 LF enforcement), `.gitignore` (`.venv/`, `.pytest_cache/`), `.env.example`, and `Makefile`.
- Central PostgreSQL 16 (`aegis_db`, `pgvector`, `pg_trgm`, `pgcrypto`) with schema-per-service (`core`, `cms`, `ems`, `ai`) + least-privilege runtime (`*_usr`) and migration (`*_migrator`) roles + PgBouncer (`transaction` pooling).
- RabbitMQ (`aegis.events`, `aegis.dlx`, `aegis.dlq`, `ai.events.q`, `cms.events.q`, `ems.events.q`), Redis 7, MinIO (`pgsty/silo`), Caddy API Gateway, and Unified Swagger Hub (`http://localhost/docs`).
- Shared library `libs/aegis-py-common/` (5/5 unit tests passing) + `services/_template-service/` + `tools/scaffold/new_service.py`.

---

## Phase 1 — `platform-core-service` & Decoupled `ai` Schema — ✅ COMPLETED
- **`services/platform-core-service/` (`core` schema):**
  - Org Hierarchy & RBAC (`Company → Branch → Department → TenantEntitlement → CoreUser → Role/Permission → UserBranchDepartmentRole`) + `seed_rbac`.
  - RS256 JWT Auth (`/api/v1/core/auth/login/`, `/switch-context/`, `/me/context/`, `/.well-known/jwks.json`) and Org APIs (`/api/v1/core/org/branches/`, `/departments/`).
  - Shared Order Book (`/api/v1/core/order-book/`) with fail-closed **`FORCE ROW LEVEL SECURITY`** and `WITH (security_invoker = true, security_barrier = true)` read views (`core.v_order_book_cms_v1`, `core.v_order_book_ems_v1`).
- **`ai-services/ai-orchestrator-service/` (`ai` schema):**
  - Decoupled `ai.*` tables (`assessments`, `deliberations`, `approval_requests`, `doc_chunks`, `processed_events`) with `FORCE ROW LEVEL SECURITY`.
  - FastAPI API (`/api/v1/ai/ask`, `/api/v1/ai/assessments`) enforcing RS256 JWT + `ai` module entitlement + RBAC permissions, plus RabbitMQ `ai-worker` consuming `ai.events.q`.

---

## Phase 2 — CMS & EMS Microservices + MCP Gateway Integration (Weeks 4–5)

**Goal:** Build ORIGIN's first two operational ERP microservices (**`cms-service`** and **`ems-service`**) with strict schema isolation, cross-department handoffs via RabbitMQ, and upgrade `mcp/` into **`mcp-gateway-service`** so `ai-orchestrator-service` reasons over live Order Book + CMS + EMS data.

### Step 2.1 — Build `services/cms-service/` (`cms` Schema — Cutting, RSMS & Cutting QC)
- Scaffold with `python tools/scaffold/new_service.py cms` (`search_path=cms,core`, runtime user `cms_usr`, migrator `cms_migrator`).
- Add unmanaged read-only model reading `core.v_order_book_cms_v1` (via `rls_scope` — zero commercial `unit_fob_usd` access, zero cross-tenant leaks).
- Implement domain apps & Swagger endpoints under `/api/v1/cms/*`:
  - `apps/rolls/`: `FabricRoll` master, `RollInspection`, immutable `RollLedger` (`Decimal` math, `select_for_update()` with sorted IDs, negative-balance guard).
  - `apps/planning/`: `CutOrder` (linked to `order_book_id`), `Marker` library (size ratios, efficiency), optimistic locking (`version` → `409 Conflict`).
  - `apps/rsms/`: **RSMS v1** rule-based roll/lay scenario generator (shade/width constraints, ranked scenarios).
  - `apps/quality/`: `LayQC` & `CutPanelQC` inspection logs + defect-linked Recut tracking.
  - `apps/bundling/`: **Global Bundle ID** + QR/barcode generation and dispatch to EMS.
  - `apps/events/`: `cms.outbox_events` → RabbitMQ publisher (`cms.lay_qc.failed.v1`, `cms.roll.shortage.v1`, `cms.bundle.ready_for_ems.v1`).
- Enable `FORCE ROW LEVEL SECURITY` on all `cms.*` tables.

### Step 2.2 — Build `services/ems-service/` (`ems` Schema — Embellishment)
- Scaffold with `python tools/scaffold/new_service.py ems` (`search_path=ems,core`, runtime user `ems_usr`, migrator `ems_migrator`).
- Add unmanaged read-only model reading `core.v_order_book_ems_v1` (via `rls_scope`).
- Implement domain apps & Swagger endpoints under `/api/v1/ems/*`:
  - `apps/suppliers/`: Embellishment vendor master (daily capacity, lead time, quality rating).
  - `apps/development/`: `EmbDevelopment` (graphic specs, artwork upload link to MinIO, approval flow) & `EmbTemplate`.
  - `apps/planning/`: `AutoPlan` engine (vendor capacity allocation & scenario calculation) & `SendingPlan`.
  - `apps/execution/`: `SendBundle` (references CMS Global Bundle ID — **proves Department is an RBAC scope, not a hard DB row filter!**) & idempotent `MobileScanLog` (`Idempotency-Key` header via Redis).
  - `apps/wip/`: `SupplierWIP` tracking, `ReceiveGRN` reconciliation, and `EMSQualityInspection`.
  - `apps/events/`: RabbitMQ consumer for `cms.bundle.ready_for_ems.v1` + outbox publisher (`ems.wip.delayed.v1`, `ems.qc.defect_spike.v1`, `ems.bundle.returned.v1`).
- Enable `FORCE ROW LEVEL SECURITY` on all `ems.*` tables.

### Step 2.3 — Wire CMS ↔ EMS Event Handoffs & Fault-Isolation Verification
- Add `cms-service` and `ems-service` to `infra/compose/docker-compose.erp.yml` and verify both load in Unified Swagger UI (`http://localhost/docs`).
- Run **Cross-Department Handoff Test:** `cutting.sup@acme.local` creates a Cut Order + Bundle in `cms-service` → RabbitMQ delivers `cms.bundle.ready_for_ems.v1` → `ems.plan@acme.local` scans & receives that bundle in `ems-service` (same Branch).
- Run **Entitlement & Isolation Tests:** `cutting.sup@beta.local` gets `200` on `cms-service` (only Beta's rows) and `403 MODULE_NOT_ENTITLED` on `ems-service`; stopping `cms-service` causes **0 errors** in `ems-service`.

### Step 2.4 — Upgrade `mcp/` → `ai-services/mcp-gateway-service/` (HTTP/SSE)
- Build `ai-services/mcp-gateway-service/` (FastMCP over Streamable HTTP/SSE) routing tool calls through Caddy Gateway (`/api/v1/{core,cms,ems}/*`) while forwarding the caller's **Bearer RS256 JWT** and **`X-Correlation-ID`**.
- Expose permission-filtered, read-only ERP tools:
  - `core_get_order_book`
  - `cms_get_cut_order`, `cms_get_roll_balances`, `cms_get_lay_qc_failures`, `cms_get_rsms_scenarios`
  - `ems_get_vendor_wip`, `ems_get_delayed_bundles`, `ems_get_qc_defects`
- Add per-tool timeouts (`2.5s`) and circuit breakers returning structured `degraded` payloads if either `cms-service` or `ems-service` is down.

### Step 2.5 — Wire `ai-orchestrator-service` to `mcp-gateway-service` + CMS/EMS Agents
- Add **`CuttingRiskAgent`**, **`RSMSAdvisorAgent`**, **`EMSVendorRiskAgent`**, and **`AegisSupervisor`** (Order Book → CMS → EMS 360° synthesis) inside `ai-orchestrator-service`.
- Connect `POST /api/v1/ai/ask` to `mcp-gateway-service` + local Ollama (`host.docker.internal:11434`) with Human-in-the-Loop draft `ai.approval_requests`.
- Ensure stopping `ems-service` produces a clean `200 OK` with `degraded=True` (partial CMS + Order Book findings) instead of `500`.

### Phase 2 Exit Criteria
- [ ] `platform-core`, `cms-service`, `ems-service`, `ai-orchestrator`, and `mcp-gateway` all appear in `http://localhost/docs` and pass `pytest`.
- [ ] **Fault-Isolation Test:** Stopping `cms-service` causes **0 errors** in `ems-service`; stopping `ems-service` causes **0 errors** in `cms-service` and returns `degraded=True` from `/api/v1/ai/ask`.
- [ ] **Security & RLS Test:** `cms_usr` cannot access `ems` or write `core`; Beta Garments gets `403 MODULE_NOT_ENTITLED` on `ems` & `ai` and sees **0 Acme rows** anywhere.
- [ ] **End-to-End AI Synthesis:** `POST /api/v1/ai/ask` (*"Why is SO-2026-221 at risk?"*) combines live Order Book + CMS Lay QC + EMS Vendor WIP data with citations.

---

## Phase 3 — Productionize MLOps, Predictive Models & Observability (Weeks 6–7)

**Goal:** Connect calibrated ML predictions (`ml-inference-service`) to CMS & EMS workflows, stand up local MLOps tracking (`MLflow` + `MinIO`) and observability (`Prometheus` + `Grafana` + `Langfuse`), and run the automated AI eval / red-team gate.

### Step 3.1 — `ai-services/ml-inference-service/` & `ml-pipelines/` (MLOps Profile)
- Move `ml/serving/` → `ai-services/ml-inference-service/` (FastAPI `:8003`, routed at `/api/v1/ml/*` in Swagger Hub).
- Move `ml/{data,features,models,eval}/` → `ml-pipelines/` (batch training, backtesting, `pandera` data contracts, Evidently drift reports).
- Add `infra/compose/docker-compose.mlops.yml` (`--profile mlops`: MLflow tracking/registry backed by MinIO).
- Train & serve two CMS/EMS predictive models (LightGBM + CQR `q10`/`q50`/`q90` intervals + Champion/Challenger shadow scoring):
  1. **CMS Fabric Wastage & Recut Buffer Predictor**
  2. **EMS Vendor Turnaround & Late-Return Predictor**

### Step 3.2 — Observability Profile (`--profile obs`)
- Add `infra/compose/docker-compose.obs.yml` (Prometheus, Grafana, Loki, Langfuse).
- Verify one end-to-end `X-Correlation-ID` trace across `Caddy → CMS/EMS → RabbitMQ → ai-worker → mcp-gateway → ml-inference → Langfuse`.

### Step 3.3 — Automated AI Evals, Red-Team & Pre-ORIGIN Readiness Gate
- Run golden-set scenarios + red-team RBAC/prompt-injection tests (`ml-pipelines/agent_evals/`) verifying **0 permission leaks** and deterministic HITL approval enforcement.
- Document the exact transfer checklist so every pattern in AegisChain (`platform-core`, `cms-service`, `ems-service`, `aegis-py-common`, `ai-orchestrator`, `mcp-gateway`) drops cleanly into **ORIGIN**.

### Phase 3 Exit Criteria
- [ ] `ml-inference-service` loads `Production` (Champion) & `Staging` (Shadow) models from MLflow/MinIO and scores CMS wastage + EMS turnaround predictions.
- [ ] End-to-end `X-Correlation-ID` tracing verified across all services in Grafana/Langfuse.
- [ ] Golden-set AI evals and RBAC red-team tests pass 100%.
