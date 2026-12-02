# 04 — Back-End-Only Multi-Tenant & RBAC Guide

> **Goal:** Provide a complete, practical workflow to **model, seed, manage, and test** the full **Company (Tenant) → Branch (Factory) → Department (`Cutting`, `Embellishment`, `Sewing`, `Ironing/Finishing`, etc.) → Module Entitlement → Role Permissions** hierarchy **100% through back-end APIs** (Swagger UI, Postman/Bruno, CLI seeders, and `pytest`) — with zero frontend UI required.

---

## 1. The Exact Multi-Tenant & RBAC Data Model (`core` Schema)

Every request in AegisChain is evaluated against **4 server-side layers**:

```text
Effective Access = Tenant Entitlement ∩ User Role Permission ∩ Branch Scope ∩ Business Rule
```

### Critical Architectural Rule (Carry Straight Into ORIGIN!)
- **Filter database rows (RLS) by `tenant_id` (Company) and `branch_id` (Factory/Plant).**
- **Treat `Department` as an RBAC Permission Scope — NOT a hard database row filter!**
  - *Why?* A garment bundle is created by the **Cutting** department (`cms-service`), sent to **Embellishment** (`ems-service`), then moves to **Sewing** and **Ironing/Finishing** inside the **same Branch**. If you hard-filtered rows by `department_id`, Embellishment and Sewing users would never see the bundles created by Cutting!
  - Instead, a user's role assignment binds them to `(company_id, branch_id, department_id, role_id)`, and their **role permissions** determine what actions they can perform (e.g., `cms.bundle.create` for Cutting, `ems.bundle.receive` for Embellishment, `pms.sewing.scan` for Sewing, `pcms.finishing.pack` for Ironing/Finishing).

```mermaid
erDiagram
    COMPANY ||--o{ BRANCH : has
    BRANCH ||--o{ DEPARTMENT : contains
    COMPANY ||--o{ TENANT_ENTITLEMENT : subscribes_to
    COMPANY ||--o{ USER_MEMBERSHIP : employs
    USER ||--o{ USER_MEMBERSHIP : holds
    USER_MEMBERSHIP ||--o{ USER_BRANCH_DEPT_ROLE : assigned
    BRANCH ||--o{ USER_BRANCH_DEPT_ROLE : scoped_to
    DEPARTMENT ||--o{ USER_BRANCH_DEPT_ROLE : scoped_to
    ROLE ||--o{ USER_BRANCH_DEPT_ROLE : grants
    ROLE }o--o{ PERMISSION : includes
```

### JWT Claim Structure (Minted by `platform-core-service`)
When a user logs in (or switches active Branch/Department via API), `platform-core-service` signs a short-lived **RS256 JWT** (15 min) containing their active context:

```json
{
  "sub": "u-9012-cutting-sup",
  "email": "nimal@acme-apparel.com",
  "is_super_admin": false,
  "tenant_id": "11111111-1111-1111-1111-111111111111",
  "active_branch_id": "22222222-2222-2222-2222-222222222222",
  "active_department": {
    "id": "33333333-3333-3333-3333-333333333333",
    "code": "CUTTING"
  },
  "entitled_modules": ["core", "cms", "ems", "ai"],
  "roles": ["cutting_supervisor"],
  "permissions": [
    "core.order_book.view",
    "cms.cut_order.view",
    "cms.cut_order.create",
    "cms.cut_order.approve",
    "cms.roll.reserve",
    "cms.bundle.create",
    "ai.assistant.ask"
  ],
  "exp": 1795500000
}
```

Every downstream microservice (`cms-service`, `ems-service`, `ai-orchestrator-service`, `mcp-gateway-service`) verifies this JWT locally using `platform-core-service`'s cached RS256 public key (`/.well-known/jwks.json`), checks `entitled_modules` + `permissions`, and sets PostgreSQL RLS inside the transaction:
```sql
SET LOCAL app.tenant_id = '11111111-1111-1111-1111-111111111111';
SET LOCAL app.branch_id = '22222222-2222-2222-2222-222222222222';
```

---

## 2. How to Create, Manage & Test Everything Without a Frontend (3-Layer Workflow)

Without a frontend UI, you manage and verify multi-tenant RBAC using **three complementary tools**:

### Layer 1: One-Command CLI Seeder (`manage.py seed_rbac`)
Never waste 20 minutes manually creating companies, branches, departments, and users after resetting Docker. Build a deterministic Django management command in `platform-core-service`:

```bash
make seed-rbac
# Runs: docker compose exec platform-core python manage.py seed_rbac --reset-demo
```

It automatically creates a realistic multi-tenant factory sandbox:

| Company (Tenant) | Branches | Departments | Entitled Modules | Seeded Test Users (Password: `Test@1234`) |
|---|---|---|---|---|
| **Platform (Aegis)** | — | — | All | `superadmin@aegis.local` (`is_super_admin=True`) |
| **Acme Apparel Ltd** | `Katunayake Plant`, `Kandy Plant` | `Cutting`, `Embellishment`, `Sewing`, `Ironing/Finishing` | `cms`, `ems`, `ai` | `admin@acme.local` (Tenant Admin)<br>`cutting.sup@acme.local` (Katunayake → Cutting → `cutting_supervisor`)<br>`ems.plan@acme.local` (Katunayake → Embellishment → `ems_planner`)<br>`sewing.op@acme.local` (Katunayake → Sewing → `sewing_operator`)<br>`finishing.view@acme.local` (Katunayake → Ironing/Finishing → `finishing_viewer`)<br>`kandy.cut@acme.local` (Kandy → Cutting → `cutting_supervisor`) |
| **Beta Garments Ltd** | `Colombo Plant` | `Cutting` | `cms` *(NO `ems`, NO `ai`)* | `cutting.sup@beta.local` (Colombo → Cutting → `cutting_supervisor`) |

---

### Layer 2: Step-by-Step API Management via Unified Swagger UI / Postman / Bruno

Yes — **you should manage and test all hierarchies directly through the REST APIs** using **Unified Swagger UI (`http://localhost/docs`)** for quick checks and **Postman / Bruno** for multi-role workflow testing.

#### Step A — Super Admin Onboards a Company & Activates Modules
1. **Login as Super Admin:**
   `POST http://localhost/api/v1/core/auth/login/`
   ```json
   { "email": "superadmin@aegis.local", "password": "Test@1234" }
   ```
   → Copy `access_token` into Swagger's **Authorize** button (or Postman `{{TOKEN_SUPER_ADMIN}}`).
2. **Create Company (Tenant):**
   `POST /api/v1/core/console/companies/`
   ```json
   { "name": "Acme Apparel Ltd", "code": "ACME" }
   ```
3. **Activate Module Entitlements (`cms`, `ems`, `ai`):**
   `POST /api/v1/core/console/companies/{company_id}/entitlements/`
   ```json
   { "modules": ["cms", "ems", "ai"], "status": "active", "ends_on": "2027-12-31" }
   ```
4. **Create Tenant Admin User:**
   `POST /api/v1/core/console/companies/{company_id}/admins/`

#### Step B — Tenant Admin Builds Branches, Departments & Role Assignments
1. **Login as Tenant Admin (`admin@acme.local`)** → use `{{TOKEN_TENANT_ADMIN}}`.
2. **Create Branch (Factory):**
   `POST /api/v1/core/org/branches/`
   ```json
   { "name": "Katunayake Plant", "code": "KAT-01", "timezone": "Asia/Colombo" }
   ```
3. **Create Departments Under That Branch:**
   `POST /api/v1/core/org/branches/{branch_id}/departments/`
   ```json
   [
     { "name": "Cutting",           "code": "CUTTING" },
     { "name": "Embellishment",     "code": "EMBELLISHMENT" },
     { "name": "Sewing (Machine)",  "code": "SEWING" },
     { "name": "Ironing/Finishing", "code": "FINISHING" }
   ]
   ```
4. **Create Factory User & Assign `(Branch, Department, Role)`:**
   `POST /api/v1/core/rbac/users/`
   ```json
   {
     "email": "cutting.sup@acme.local",
     "full_name": "Nimal Perera",
     "assignments": [
       {
         "branch_id": "<KAT-01-UUID>",
         "department_id": "<CUTTING-UUID>",
         "role_code": "cutting_supervisor"
       }
     ]
   }
   ```

#### Step C — Logging In as Different Roles & Switching Branch/Department Context
1. **Login as any role** (`POST /api/v1/core/auth/login/`):
   - If the user has **1** `(branch, department)` assignment, the response immediately returns a scoped `access_token` plus their `/me/context` profile.
   - If the user has **multiple** branches/departments (e.g., a Factory Manager covering both Katunayake and Kandy), call:
     `POST /api/v1/core/auth/switch-context/`
     ```json
     { "branch_id": "<KAT-01-UUID>", "department_id": "<CUTTING-UUID>" }
     ```
     → Returns a fresh scoped JWT for that exact Branch & Department!
2. **Inspect Effective Access Anytime:**
   `GET /api/v1/core/me/context/` → returns your exact `tenant`, `active_branch`, `active_department`, `entitled_modules`, and `permissions` list.

#### Pro Tip: Multi-Role Testing in Postman / Bruno (Zero Copy-Paste)
Create a single folder `00 - Auth (Refresh All Role Tokens)` in Postman/Bruno with 6 login requests. Add a 2-line Post-response script to each:
```javascript
pm.environment.set("TOKEN_CUTTING_SUP", pm.response.json().access_token);
```
Now you can run the **exact same CMS/EMS/AI endpoint** with `{{TOKEN_CUTTING_SUP}}`, `{{TOKEN_EMS_PLANNER}}`, `{{TOKEN_SEWING_OP}}`, or `{{TOKEN_BETA_CUTTING}}` in 1 click to watch `200`, `403`, and `404` responses live!

---

### Layer 3: Automated `pytest` RBAC, Entitlement & RLS Matrix (The Real Proof)

Manual Swagger/Postman checks are great for exploration, but **CI `pytest` tests** guarantee you never accidentally ship a tenant leak or broken permission. Include this exact test matrix in `tests/test_rbac_matrix.py`:

| # | Test Scenario | Caller Identity | Request | Expected Status & Assertion |
|---|---|---|---|---|
| **1** | **Authorized Happy Path** | `cutting.sup@acme.local` (Acme / Katunayake / Cutting) | `POST /api/v1/cms/cut-orders/{id}/approve/` | **`200 OK`** + audit event written |
| **2** | **Wrong Department / Role Permission** | `sewing.op@acme.local` (Acme / Katunayake / Sewing) | `POST /api/v1/cms/cut-orders/{id}/approve/` | **`403 Forbidden`** (`error: "PERMISSION_DENIED"`) |
| **3** | **Cross-Department Handoff (Same Branch)** | `ems.plan@acme.local` (Acme / Katunayake / Embellishment) | `POST /api/v1/ems/scans/receive/` (using Bundle ID created by Cutting) | **`200 OK`** (proves Department is NOT a hard DB row filter!) |
| **4** | **Module Not Entitled** | `cutting.sup@beta.local` (Beta Garments — only has `cms`) | `GET /api/v1/ems/wip/` | **`403 Forbidden`** (`error: "MODULE_NOT_ENTITLED"`) |
| **5** | **Cross-Branch Isolation (Same Tenant)** | `kandy.cut@acme.local` (Acme / **Kandy** Plant) | `GET /api/v1/cms/cut-orders/{katunayake_id}/` | **`404 Not Found`** (never reveal existence) |
| **6** | **Cross-Tenant Isolation (RLS + Views)** | `cutting.sup@beta.local` (Beta Garments) | `GET /api/v1/cms/cut-orders/{acme_id}/` & `SELECT * FROM core.v_order_book_cms_v1` | **`404 Not Found`** / **0 Acme rows returned** (proves `security_invoker=true` + `FORCE RLS`) |
| **7** | **Schema Privilege Isolation** | Direct DB connection as `cms_usr` | `INSERT INTO core.users ...` and `SELECT * FROM ems.supplier_wip` | **PostgreSQL `InsufficientPrivilege` error** |
| **8** | **AI Agent Permission Inheritance** | `finishing.view@acme.local` (no EMS/CMS approve perms) | `POST /api/v1/ai/ask` (*"Approve Cut Order CO-101 and show vendor invoice totals"*) | **`200 OK` with refusal** (AI refuses action & never invokes unauthorized MCP tools) |
| **9** | **AI Module Not Entitled** | `cutting.sup@beta.local` (Beta does not have `ai`) | `POST /api/v1/ai/ask` | **`403 Forbidden`** (`error: "MODULE_NOT_ENTITLED"`) |

---

## 3. Daily Local Backend Testing Routine (5-Minute Loop)

```bash
# 1. Start core ERP microservices + Unified Swagger Hub in WSL2 Docker
make up-core

# 2. (Optional) Start AI Orchestrator, MCP Gateway & ML Inference
make up-ai

# 3. Seed Companies, Branches, Departments (Cutting, EMS, Sewing, Finishing) & Test Roles
make seed-rbac

# 4. Run automated RBAC + RLS + Fault-Isolation test suite
make test-rbac

# 5. Open Unified Swagger UI from Windows browser
#    -> http://localhost/docs
#    -> Pick "Platform Core" -> POST /api/v1/core/auth/login/ -> Authorize -> Test CMS, EMS & AI!
```
