# Moku RMS Backend vs. AegisChain `cms-service` Comparison

This document compares the standalone **Moku RMS Backend** (`Moku-RSM-backend`) against the combined **CMS + RMS** service (`services/cms-service`) inside **AegisChain** (`aegischain-AI`).

---

## 1. Quick Summary

**Are they 100% the same?** **No.**

| Category | Details |
| :--- | :--- |
| **Shared RMS Core (In Both)** | Fabric pools (`MainOrder` / `FabricPool`), fabric rolls & balance ledger, CAD markers with points & size ratios, cutting tables & dockets, RSMS roll sequencing, lay sheets, cost comparisons, spreading capture (`LayExecution`), variance records, and re-optimization runs. |
| **Extra Inside AegisChain `cms-service`** | 4-point Roll QC, end-bit returns & scrap write-offs, Marker approval/revisions, First-Lay QC gate, Cut Batches, Panel QC, Recut Requests, Global Bundling (QR/barcode + dispatch/receipt), RabbitMQ outbox events, and PostgreSQL RLS isolation. |
| **Extra Across AegisChain Platform** | `platform-core-service`, `ems-service`, `ai-orchestrator-service`, `mcp-gateway-service`, `ml-inference-service`, `ml-pipelines`, and Caddy/PgBouncer/RabbitMQ/Redis/MinIO/Observability stack. |
| **Only in Standalone `Moku-RSM-backend`** | Dynamic Excel/CSV/TUM import mapper & custom field configuration (`imports`), built-in PDF/Excel report exports (`ops` / `laysheets`), and local monolith apps (`accounts`, `tenants`, `masters`, `approvals`, `audit`, `activity`). |

---

## 2. Workflow Diagrams

Color legend:
- **Blue** = Shared RMS core (present in both)
- **Orange** = Standalone `Moku-RSM-backend` only
- **Green** = Extra features in AegisChain `cms-service`

### 2.1 Standalone RMS Backend Workflow (`Moku-RSM-backend`)

```mermaid
flowchart TD
    classDef shared fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef rmsOnly fill:#ffedd5,stroke:#ea580c,color:#7c2d12

    A["Local Monolith Auth, Tenants & Masters\n(accounts, tenants, masters, Order)"]:::rmsOnly
    B["Dynamic Import Mapper & Field Config\n(Excel / CSV / TUM uploads)"]:::rmsOnly
    C["Fabric Pool & Rolls\n(MainOrder, Roll, RollBalanceLedger)"]:::shared
    D["CAD Markers\n(Marker, MarkerPoint, MarkerRatio)"]:::shared
    E["Cut Plans & Capacity Board\n(CutPlan, Cut, Tables / Dockets)"]:::shared
    F["RSMS Roll Sequencing & Lay Sheets\n(LaySheet, Lock/Issue, CostComparison)"]:::shared
    G["Spreading Capture, Variance & Re-Optimization\n(LayExecution -> VarianceRecord -> ReoptimizationRun)"]:::shared
    H["Built-in Reports & Exports\n(Dashboard, Balance/Variance, Lay Sheet PDF & Excel)"]:::rmsOnly
    I["Local Approvals, Audit & Activity Logs"]:::rmsOnly

    A --> B
    B --> C
    B --> D
    A --> E
    C --> F
    D --> F
    E --> F
    F --> G
    G --> F
    G --> H
    F --> H
    G --> I
```

### 2.2 AegisChain Combined CMS + RMS Service Workflow (`cms-service`)

```mermaid
flowchart TD
    classDef shared fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef cmsExtra fill:#dcfce7,stroke:#16a34a,color:#14532d

    S0["Security & Order Intake\n(RS256 JWT + RBAC + PostgreSQL FORCE RLS\n+ Read-Only OrderBookCMSView hiding unit_fob_usd)"]:::cmsExtra

    R1["Fabric Pool & Rolls\n(New rolls start in qc_hold)"]:::shared
    R2["EXTRA: 4-Point Roll QC Gate\n(RollInspection: width, defects, shade, shrinkage -> available)"]:::cmsExtra

    M1["EXTRA: Marker Approval & Revisions\n(draft -> cad_verified -> qa_approved -> active -> superseded\n+ MarkerPoints, Ratios, MiniMarkers)"]:::cmsExtra

    P1["Cut Order & Capacity Planning\n(CutOrder, Cut, CuttingTable, CutDocket, OrderClub)"]:::shared
    P2["RSMS Sequencing & Versioned Lay Sheets\n(RSMS Engine, Atomic Reserve, CostComparison, LaySheet)"]:::shared

    Q1["EXTRA: First-Lay QC Gate\n(LayQCInspection: width, shade, tension, ply -> Pass or Hold)"]:::cmsExtra

    V1["Spreading Capture, Variance & Re-Optimization\n(LayExecution -> VarianceRecord -> ReoptimizationRun)"]:::shared
    V2["EXTRA: End-Bit Returns & Scrap Write-Offs\n(Excess-return guard + Immutable RollLedger)"]:::cmsExtra

    C1["EXTRA: Physical Cutting Execution\n(CutBatch: machine, operator, size output)"]:::cmsExtra
    C2["EXTRA: Post-Cutting Panel QC\n(CutPanelQC per batch / bundle / size)"]:::cmsExtra
    C3["EXTRA: Defect-Linked Recut Requests\n(Preserves roll, lay, shade & shrinkage group)"]:::cmsExtra

    B1["EXTRA: Global Bundling & Dispatch\n(CutBundle: QR/Barcode, component check,\ndispatch to EMS / Fusing / Sewing + receipt)"]:::cmsExtra
    E1["EXTRA: RabbitMQ Outbox Events\n(CMSOutboxEvent -> aegis.events -> ems-worker & ai-worker)"]:::cmsExtra

    S0 --> P1
    R1 --> R2
    R2 --> P2
    M1 --> P2
    P1 --> P2
    P2 --> Q1
    Q1 -- "FAILED (Hold)" --> E1
    Q1 -- "PASSED / Exception" --> C1
    Q1 --> V1
    V1 --> P2
    V1 --> V2
    C1 --> C2
    C2 -- "Failed Panels" --> C3
    C3 --> C1
    C2 -- "Passed Panels" --> B1
    B1 -- "cms.bundle.ready_for_ems.v1" --> E1
```

---

## 3. Detailed Breakdown of the 10 Extra Features in `cms-service`

### 1. 4-Point Roll QC Gate (`RollInspection`)
- **Source:** `services/cms-service/apps/cutting/models/inventory.py`
- **Problem solved:** Prevents uninspected rolls with narrow width, wrong shade/shrinkage, or high defect points from entering sequencing.
- **How it works:**
  - New `FabricRoll` records start in `qc_hold`.
  - QC submits `POST /api/v1/cms/roll-inspections/` recording `actual_width_mm`, `selvedge_allowance_mm`, `actual_length_m`, `defect_points`, `defect_map`, `shade_verified`, and `shrinkage_group_verified`.
  - Only a `PASSED` inspection transitions the roll to `available` (`width_verified = True`).
- **Factory example:** A roll tagged 1500 mm wide measures 1460 mm at QC; because it stays on `qc_hold` until verified, it cannot be assigned to a 1480 mm marker.

### 2. End-Bit Returns & Scrap Write-Offs (`RollReturnView`, `RollScrapView`)
- **Source:** `services/cms-service/apps/cutting/services/reconciliation.py`
- **Problem solved:** Reconciles usable fabric remnants and damaged scrap after spreading without allowing stock inflation or history deletion.
- **How it works:**
  - **End-Bit Return (`POST /api/v1/cms/roll-movements/return/`):** Restores usable remnant length to `available_length_m` and sets status back to `available`. Enforces `ExcessReturnError` so returned length can never exceed issued length.
  - **Scrap Write-Off (`POST /api/v1/cms/roll-movements/scrap/`):** Logs damaged length into `unusable_length_m` with a supervisor reason; marks the roll `depleted` when remaining balance reaches `0`.
  - **Immutable Ledger:** Every stock movement appends to `RollLedger`, where `delete()` raises `ValueError`.
- **Factory example:** 80 m was issued from Roll R-101 and 6 m of clean fabric remains. Returning 6 m restores stock safely, while an erroneous return of 85 m is rejected automatically.

### 3. Marker Approval & Revision Lifecycle (`Marker`)
- **Source:** `services/cms-service/apps/cutting/models/markers.py`
- **Problem solved:** Prevents cutting from unverified or outdated CAD markers.
- **How it works:**
  - Enforces a formal approval pipeline: `draft` -> `cad_verified` -> `qa_approved` -> `active` -> `superseded`.
  - Endpoints `POST /api/v1/cms/markers/{id}/approve/` and `/supersede/` increment `revision` and chain previous versions via `superseded_by`.
- **Factory example:** CAD revises a marker to lift efficiency from 84% to 87%. Revision 2 becomes `active` and Revision 1 is marked `superseded` with full audit traceability.

### 4. First-Lay QC Gate (`LayQCInspection`)
- **Source:** `services/cms-service/apps/cutting/models/execution.py`, `services/cms-service/apps/cutting/models/laysheets.py`
- **Problem solved:** Catches spreading defects (tension, shade mismatch, width, ply count) before cutting begins.
- **How it works:**
  - QC submits `POST /api/v1/cms/lay-qc/` checking `width_ok`, `shade_ok`, `tension_ok`, `ply_count_checked`, and `defect_count`.
  - `PASSED` sets `lay_qc_cleared = True` and unlocks `start-cutting`.
  - `FAILED` puts the `LaySheet` on `hold` and emits `cms.lay_qc.failed.v1`. Overrides require an authorized `/qc-exception/` with a recorded reason.
- **Factory example:** Spreading tension is too tight on Lay #3; QC fails the lay, blocking cutting and raising a live risk alert until corrected or formally overridden.

### 5. Physical Cutting Execution (`CutBatch`)
- **Source:** `services/cms-service/apps/cutting/models/execution.py`
- **Problem solved:** Extends tracking beyond spreading into actual machine cutting and size-level output.
- **How it works:**
  - Creates a `CutBatch` (`POST /api/v1/cms/cut-batches/`) linked to a cleared `LaySheet`, `machine_code`, and `operator_id`.
  - Tracks lifecycle (`new` -> `cutting` -> `panel_qc` -> `accepted` / `rework` / `reject`), `started_at` / `completed_at`, `planned_plies` vs. `actual_plies`, and `expected_qty_by_size` vs. `accepted_qty_by_size`.
- **Factory example:** Cutter CM-02 cuts 50 plies of Lay #3; the system computes expected size breakdown (e.g., S: 50, M: 100, L: 100) and tracks accepted quantities.

### 6. Post-Cutting Panel QC (`CutPanelQC`)
- **Source:** `services/cms-service/apps/cutting/models/execution.py`
- **Problem solved:** Detects miscuts, notch errors, or fabric holes in cut panels before they move downstream.
- **How it works:**
  - QC logs `POST /api/v1/cms/panel-qc/` against `cut_batch`, `bundle`, and `size_code` with `panels_inspected`, `defect_panels`, `defect_reason`, and `result`.
  - Failed panels automatically spawn a linked `RecutRequest`.
- **Factory example:** 4 out of 100 size-M front panels in Batch B-12 have off-spec notches; Panel QC logs the defects and auto-creates a recut for 4 size-M panels.

### 7. Defect-Linked Recut Requests (`RecutRequest`)
- **Source:** `services/cms-service/apps/cutting/models/execution.py`
- **Problem solved:** Ensures replacement panels match the exact shade lot and shrinkage group of the original lay.
- **How it works:**
  - Lifecycle: `open` / `raised` -> `approved` -> `material_assigned` -> `in_progress` -> `cut` -> `inspected` -> `completed` / `closed` (via `/recuts/{id}/approve/` and `/complete/`).
  - Preserves links to `original_roll`, `lay_sheet`, `cut_batch`, `panel_qc`, `shade_group`, and `shrinkage_group`.
- **Factory example:** The 4 defective size-M panels are recut strictly from Shade `A` / Shrinkage `S2` fabric so washed garments have no shade mismatch.

### 8. Global Bundling — QR/Barcode + Dispatch & Receipt (`CutBundle`)
- **Source:** `services/cms-service/apps/cutting/models/bundling.py`
- **Problem solved:** Guarantees complete, traceable handoffs from cutting to Embellishment (EMS), Fusing, or Sewing.
- **How it works:**
  - Auto-mints `barcode_value` (`AEGIS-{bundle_code}`) and JSON `qr_payload` (bundle, cut order, sales order, size, shade, quantity).
  - Verifies component completeness (`required_components` vs. `verified_components`) before dispatch.
  - Supports `/dispatch/` and `/dispatch-ems/` across `ems`, `fusing`, and `sewing` routes, plus `/confirm-receipt/` with discrepancy `hold` handling.
- **Factory example:** Bundle `BND-001` (25 pcs, Size M, Shade A) verifies Front + Back + Sleeves are complete, prints its QR tag, and dispatches to EMS for screen printing.

### 9. RabbitMQ Outbox Events (`CMSOutboxEvent`)
- **Source:** `services/cms-service/apps/cutting/events.py`
- **Problem solved:** Enables reliable, decoupled event-driven workflows across ERP microservices without losing messages on broker outages.
- **How it works:**
  - Domain events (`cms.bundle.ready_for_ems.v1`, `cms.lay_qc.failed.v1`, etc.) are written to `outbox_events` inside the same DB transaction and published to RabbitMQ (`aegis.events`) on `transaction.on_commit`.
  - `ems-worker` consumes bundle events to create `SupplierWIPBundle` records in `ems-service`, while `ai-worker` runs automated risk assessments.
- **Factory example:** Dispatching a bundle to EMS immediately registers it as `AWAITING_INTAKE` in `ems-service` with zero manual re-entry.

### 10. PostgreSQL RLS Isolation (`FORCE ROW LEVEL SECURITY` + `OrderBookCMSView`)
- **Source:** `infra/postgres/04-cms-rls.sql`, `services/cms-service/apps/cutting/models/planning.py`
- **Problem solved:** Prevents cross-tenant data leaks even if application code omits a filter, and hides confidential commercial pricing from cutting-floor users.
- **How it works:**
  - Requests execute inside `rls_scope()` (`SET LOCAL app.tenant_id`), and PostgreSQL enforces fail-closed `FORCE ROW LEVEL SECURITY` on every query.
  - Sales orders are accessed via the read-only view `core.v_order_book_cms_v1` (`security_invoker = true`), which strips commercial margin fields such as `unit_fob_usd`.
- **Factory example:** A Cutting Supervisor at Beta Garments sees zero rows from Acme Apparel at the DB layer, and no CMS user can read buyer FOB prices.

---

## 4. Platform-Wide Services Outside `cms-service` (In `aegischain-AI`)

| Component | Location | Capabilities |
| :--- | :--- | :--- |
| **Platform Core** | `services/platform-core-service` | Company -> Branch -> Department hierarchy, module entitlements, fine-grained RBAC, RS256 JWT + JWKS, and Shared Order Book. |
| **EMS (Embellishment)** | `services/ems-service` | Vendors, templates, MinIO S3 artwork uploads, Auto-Plan, Redis-idempotent mobile scans, Supplier WIP, GRN reconciliation, and QC. |
| **AI Orchestrator & MCP Gateway** | `ai-services/ai-orchestrator-service`, `ai-services/mcp-gateway-service` | Multi-agent supervisor (`CuttingRiskAgent`, `RSMSAdvisorAgent`, `EMSVendorRiskAgent`, `AegisSupervisor`), HITL draft approvals, `ai-worker`, and RBAC-filtered MCP gateway with circuit breakers. |
| **ML Inference & Pipelines** | `ai-services/ml-inference-service`, `ml-pipelines` | LightGBM + Split-CQR calibrated quantile forecasting (`cms-wastage`, `ems-turnaround`), Champion/Shadow serving, Pandera contracts, PSI/KS drift detection, MLflow, and agent red-team evals. |
| **Infra & Observability** | `infra` | Caddy 2 API gateway, Unified Swagger Hub, PgBouncer, RabbitMQ (with DLQ), Redis, MinIO, Prometheus, Grafana, Loki, and Langfuse. |
