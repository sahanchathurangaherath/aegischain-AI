# 03 — CMS, EMS & AI Agent Architecture

> **Goal:** Define the exact **AI agents, ML models, domain events, and MCP tools** needed alongside **CMS (Cutting + RSMS + Cutting QC)** and **EMS (Embellishment)**, and show how to adapt your existing `aegis_ai` code (`System 1`, `System 2`, `BaseAgent`, `Supervisor`, `MCP`, `ml/serving`) so you can validate AI features in AegisChain before proposing them for **ORIGIN**.

---

## 1. Core AI Design Principle (Shared by AegisChain & ORIGIN)

> **AI never replaces deterministic ERP rules or human sign-off.**
> If `ai-orchestrator-service` or `ml-inference-service` is shut down, **CMS and EMS keep running at 100% capacity with zero errors.**

AegisChain keeps its proven **Two-Tier Cognitive Architecture**:
- **System 1 (Reflex — `< 200ms`, zero LLM cost):** Deterministic rules + fast ML scores triggered automatically by RabbitMQ events from CMS & EMS. Writes an `ai.assessments` row and escalates to System 2 only when thresholds trip (with cooldown deduplication).
- **System 2 (Deliberate — LLM + MCP Tools + Guardrails):** Triggered either by System 1 escalation or an explicit user question via Swagger/API (`/api/v1/ai/ask`). Reads scoped ERP data through `mcp-gateway-service`, synthesizes an explainable answer with citations, and — if an action is needed — writes a draft `ai.approval_requests` row for **Human-in-the-Loop (HITL)** confirmation.

---

## 2. AI Features & Agents Needed for CMS & EMS

Following ORIGIN's 5-level AI roadmap (**Guide → Explain → Draft → Predict → Optimize**), here is what to build alongside CMS and EMS:

### 2.1 CMS (Cutting, RSMS & Cutting QC) AI Capabilities

| Agent / Model | AI Level | Trigger | What It Does | Output / Action |
|---|---|---|---|---|
| **`CuttingRiskAgent`** *(adapts `InventoryAgent`)* | **Explain + Reflex** | Event: `cms.roll.shortage.v1`, `cms.lay_qc.failed.v1`, `cms.recut.spike.v1` | Checks fabric roll balances, shade/width mismatches, cut-order completion vs. Ex-Factory date, and abnormal recut % per marker/fabric lot. | Risk score (`low`/`medium`/`high`/`critical`), root-cause explanation, escalation to System 2. |
| **`RSMSAdvisorAgent`** | **Explain + Draft** | User query (`POST /api/v1/ai/ask`) or high wastage event (`cms.reconciliation.variance.v1`) | Explains *why* RSMS chose a specific roll combination or left high end-bits; compares top 3 scenarios in plain English; drafts an alternate roll reservation or recut plan. | Cited explanation + optional `ApprovalRequest` (`cms.draft_recut_order`). |
| **Fabric Wastage & Shrinkage Predictor** *(inside `ml-inference-service`)* | **Predict** | Called by `CuttingRiskAgent` & RSMS | Predicts expected fabric wastage % and defect-driven recut buffer by fabric supplier, GSM, and shade lot using LightGBM + CQR confidence intervals (`q10`/`q50`/`q90`). | Calibrated wastage/buffer recommendation fed into RSMS planning. |
| **RSMS v2 Solver** *(inside `cms-service` Celery worker)* | **Optimize** | Async Celery task | Upgrades rule-based RSMS v1 to a constrained **OR-Tools** roll/lay optimizer; `RSMSAdvisorAgent` translates solver outputs for planners. | Ranked optimal lay scenarios. |

### 2.2 EMS (Embellishment) AI Capabilities

| Agent / Model | AI Level | Trigger | What It Does | Output / Action |
|---|---|---|---|---|
| **`EMSVendorRiskAgent`** *(adapts `SupplierRiskAgent`)* | **Explain + Reflex** | Event: `ems.wip.delayed.v1`, `ems.grn.short_received.v1`, `ems.qc.defect_spike.v1` | Evaluates embellishment vendor reliability (`ai.supplier_profiles`: p50/p90 turnaround, defect rate by print/embroidery technique, current WIP load vs. daily capacity). | Flags overloaded or low-quality vendors before bundles miss sewing input dates. |
| **`AutoPlanAdvisorAgent`** | **Explain + Draft** | Event: `ems.autoplan.capacity_exceeded.v1` or user query | Explains why Auto-Plan split a style across Vendor A and Vendor B; drafts a vendor re-allocation plan or vendor delay follow-up message. | Draft re-allocation (`ApprovalRequest`) or vendor follow-up draft. |
| **EMS Turnaround & Delay Predictor** *(inside `ml-inference-service`)* | **Predict** | Called by `EMSVendorRiskAgent` & Auto-Plan | Forecasts actual return date (`q50` / `q90` days) for bundles sent to a vendor based on technique complexity, quantity, and vendor queue depth. | Early late-return alert (`ems_return_eta_p90 > sewing_input_date`). |

### 2.3 Cross-Module Supervisor (`AegisSupervisor`) — The Killer ERP Feature
Because `ai-orchestrator-service` sees **Order Book (`core`) + CMS + EMS** together, the Supervisor answers cross-department questions no single module can answer alone:
- **Example Query:** *"Why is Sales Order `SO-2026-221` at risk?"*
- **Supervisor Execution (Parallel Agents):**
  1. Calls `mcp-gateway` → `core.get_order_book(so="SO-2026-221")`
  2. Runs **`CuttingRiskAgent`** → discovers Roll `R-402` failed Lay QC in Katunayake Cutting Dept (+1.5 days delay, 180 panels need recut).
  3. Runs **`EMSVendorRiskAgent`** → discovers assigned vendor `PrintCraft` is at 114% WIP capacity with a 90th-percentile turnaround of 5.2 days (+2 days delay).
  4. **Synthesizes:** *"SO-2026-221 is at **CRITICAL** risk (+3.5 days slip). Cause 1: CMS Lay QC failure on Roll R-402 (180 panels). Cause 2: EMS Vendor PrintCraft overloaded (114% capacity). Recommended Draft Actions: (A) Approve CMS recut from Roll R-409; (B) Re-route 40% of EMS bundles to Vendor 'ArtStitch' (68% load)."*

---

## 3. Event-Driven Runtime Flow (CMS + EMS + AI)

```mermaid
sequenceDiagram
    autonumber
    participant CMS as cms-service (schema: cms)
    participant MQ as RabbitMQ (Topic Exchange)
    participant EMS as ems-service (schema: ems)
    participant WRK as ai-worker (ai-orchestrator)
    participant MCP as mcp-gateway-service
    participant ML as ml-inference-service
    participant DB as aegis_db (schema: ai)

    CMS->>CMS: Lay QC fails / Bundle dispatched<br/>Write domain row + cms.outbox_events (atomic)
    CMS->>MQ: Relay publishes `cms.lay_qc.failed.v1`<br/>(tenant_id, branch_id, correlation_id, payload)

    par ERP-to-ERP Flow
        MQ->>EMS: (When `cms.bundle.ready_for_ems.v1`)<br/>Create pending EMS intake
    and ERP-to-AI Flow
        MQ->>WRK: Consume event (idempotent by event_id)
        WRK->>WRK: System 1 Reflex check + Cooldown check
        WRK->>ML: POST /predict (wastage / turnaround p90)
        ML-->>WRK: q50, q90, calibrated_coverage
        WRK->>DB: Insert `ai.assessments`
        alt Escalation threshold tripped
            WRK->>MCP: Read-only tool calls (with tenant/branch context)
            MCP-->>WRK: Scoped Order Book + CMS Roll + EMS WIP data
            WRK->>WRK: System 2 Deliberation (Ollama / LLM)
            WRK->>DB: Insert `ai.deliberations` + draft `ai.approval_requests`
        end
    end
```

---

## 4. Adapting Your Existing `aegis_ai` Code to CMS & EMS

You do **not** need to throw away your existing `aegis_ai` framework! Keep the core engine (`BaseAgent`, `System1Reflex`, `System2Deliberate`, `Blackboard`, `Guardrails`, `PromptRegistry`) and adapt only the domain plug-ins:

| Existing `aegis_ai` Module | Keep As-Is vs. Adapt | Concrete Change |
|---|---|---|
| `agents/base_agent.py` | **Keep** | Add `tenant_id`, `branch_id`, and `user_jwt` to `AgentContext`. |
| `agents/inventory_agent.py` | **Adapt → `cutting_risk_agent.py`** | Swap `get_inventory_balance()` calls for `cms_get_roll_stock()`, `cms_get_cut_order()`, `cms_get_lay_qc_summary()`. |
| `agents/supplier_risk_agent.py` | **Adapt → `ems_vendor_agent.py`** | Swap `get_delayed_shipments()` for `ems_get_vendor_wip()`, `ems_get_overdue_grns()`, `ems_get_qc_defects()`. |
| `agents/forecast_agent.py` | **Extend** | Support both SKU demand forecasting AND **EMS turnaround / CMS wastage forecasting** via `ml-inference-service`. |
| `orchestrator/intent_classifier.py` & `orchestrator.py` | **Extend** | Add intent routes: `cutting_risk`, `rsms_explain`, `ems_vendor_risk`, `ems_autoplan`, `order_delay_360`. |
| `events/outbox_consumer.py` | **Replace SQL poller with RabbitMQ consumer** | Consume `cms.*` and `ems.*` routing keys from RabbitMQ; write `assessments`/`deliberations` to **`ai` schema** (using `ai_usr`). |
| `services/erp_client.py` | **Replace with `MCPGatewayClient`** | Call `mcp-gateway-service` over HTTP/SSE, forwarding the caller's `Authorization: Bearer <jwt>`, `X-Branch-ID`, and `X-Correlation-ID`. |
| `mcp/erp_mcp_server.py` | **Upgrade → `mcp-gateway-service`** | Register read-only CMS, EMS, and Core Order Book tools (see table below) with per-tool timeouts & circuit breakers. |

### Initial MCP Tool Catalog (`mcp-gateway-service`)

| Tool Name | Target Service Endpoint | Required Permission | Write? |
|---|---|---|---|
| `core_get_order_book` | `GET /api/v1/core/order-book/{so_no}/` | `core.order_book.view` | No |
| `cms_get_cut_order` | `GET /api/v1/cms/cut-orders/{id}/` | `cms.cut_order.view` | No |
| `cms_get_roll_balances` | `GET /api/v1/cms/rolls/?fabric_code=...` | `cms.roll.view` | No |
| `cms_get_lay_qc_failures` | `GET /api/v1/cms/quality/lay-qc/?status=FAILED` | `cms.qc.view` | No |
| `cms_get_rsms_scenarios` | `GET /api/v1/cms/rsms/cut-orders/{id}/scenarios/` | `cms.rsms.view` | No |
| `ems_get_vendor_wip` | `GET /api/v1/ems/wip/summary/?vendor_id=...` | `ems.wip.view` | No |
| `ems_get_delayed_bundles` | `GET /api/v1/ems/wip/overdue/` | `ems.wip.view` | No |
| `ems_get_qc_defects` | `GET /api/v1/ems/quality/defects/?style=...` | `ems.qc.view` | No |
| `ai_create_draft_approval` | `POST /api/v1/ai/approvals/` (internal) | `ai.draft.create` | Draft only |

> [!CAUTION]
> **Permission Inheritance Rule:** Before `ai-orchestrator-service` passes tools to the LLM, `mcp-gateway-service` filters the tool list against the caller's JWT **entitlements + permissions**. If a user in the **Sewing** department asks the AI about **EMS vendor invoices**, those tools are never even exposed to the LLM.
