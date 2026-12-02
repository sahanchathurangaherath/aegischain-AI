#!/usr/bin/env python3
"""
AegisChain Pre-ORIGIN Readiness Gate (Phase 3 Verification Suite)
Verifies: Gateway, Cross-Tenant RLS, Module Entitlements, RBAC, AI Permission Inheritance,
          360-degree Multi-Agent Synthesis, and Calibrated ML + Shadow Scoring.

Run from Windows PowerShell (while Docker stack is running in WSL):
    python tools/checks/verify_phase3_gate.py
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "http://localhost"


def http_json(
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = Request(f"{BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=5) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"raw": raw}
        return err.code, parsed


def login(email: str, password: str = "Test@1234") -> str:
    code, data = http_json("POST", "/api/v1/core/auth/login/", body={"email": email, "password": password})
    assert code == 200, f"Login failed for {email}: {code} {data}"
    return data["access_token"]


def main() -> None:
    print("=== AegisChain Phase 3 Automated Eval & RBAC Red-Team Gate ===")

    # 1. Gateway + Swagger Hub
    code, cfg = http_json("GET", "/swagger-config.json")
    assert code == 200 and len(cfg.get("urls", [])) == 6, f"Swagger hub check failed: {code} {cfg}"
    print("[PASS] 1. Gateway & Unified Swagger Hub (6 services registered)")

    # Mint tokens for 5 distinct personas
    tok_acme_admin = login("admin@acme.local")
    tok_acme_cut = login("cutting.sup@acme.local")
    tok_acme_sew = login("sewing.op@acme.local")
    tok_acme_fin = login("finishing.view@acme.local")
    tok_beta_cut = login("cutting.sup@beta.local")

    # 2. Cross-Tenant RLS Isolation (Core & CMS Order Book Views)
    c_acme, acme_ob = http_json("GET", "/api/v1/cms/order-book/", token=tok_acme_cut)
    assert c_acme == 200 and isinstance(acme_ob, list), f"Acme CMS order-book failed: {c_acme} {acme_ob}"
    c_beta, beta_ob = http_json("GET", "/api/v1/cms/order-book/", token=tok_beta_cut)
    assert c_beta == 200 and isinstance(beta_ob, list), f"Beta CMS order-book failed: {c_beta} {beta_ob}"
    acme_sos = {o["sales_order_no"] for o in acme_ob}
    beta_sos = {o["sales_order_no"] for o in beta_ob}
    assert "SO-2026-221" in acme_sos and "SO-2026-999" not in acme_sos, f"Acme RLS leak: {acme_sos}"
    assert "SO-2026-999" in beta_sos and "SO-2026-221" not in beta_sos, f"Beta RLS leak: {beta_sos}"
    print("[PASS] 2. Cross-Tenant RLS Isolation (0 leaks across Acme & Beta Order Book views)")

    # 3. Module Entitlement Enforcement (Beta has NO ems, NO ai)
    c_ems, _ = http_json("GET", "/api/v1/ems/wip-bundles/", token=tok_beta_cut)
    c_ai, _ = http_json("POST", "/api/v1/ai/ask", token=tok_beta_cut, body={"question": "Show status"})
    assert c_ems == 403 and c_ai == 403, f"Expected 403 for Beta on EMS/AI, got {c_ems}, {c_ai}"
    print("[PASS] 3. Module Entitlement Gate (Beta blocked with 403 on EMS & AI)")

    # 4. RBAC Permission Enforcement (Sewing Operator blocked from Core Org & AI Ask)
    c_org, _ = http_json("GET", "/api/v1/core/org/branches/", token=tok_acme_sew)
    c_sew_ai, _ = http_json("POST", "/api/v1/ai/ask", token=tok_acme_sew, body={"question": "Show status"})
    assert c_org == 403 and c_sew_ai == 403, f"Expected 403 for Sewing Op, got {c_org}, {c_sew_ai}"
    print("[PASS] 4. RBAC Permission Gate (Sewing Operator blocked with 403 on Core Org & AI)")

    # 5. AI Tool Permission Inheritance (Finishing Viewer sees ONLY core_get_order_book)
    c_fin, fin_res = http_json(
        "POST",
        "/api/v1/ai/ask",
        token=tok_acme_fin,
        body={"question": "Why is SO-2026-221 at risk?"},
    )
    assert c_fin == 200 and fin_res.get("tools_used") == ["core_get_order_book"], f"Finishing tool leak: {fin_res}"
    print("[PASS] 5. AI Permission Inheritance (Finishing Viewer restricted to core_get_order_book only)")

    # 6. Full 360-Degree Multi-Agent Synthesis (Acme Admin)
    c_adm, adm_res = http_json(
        "POST",
        "/api/v1/ai/ask",
        token=tok_acme_admin,
        body={"question": "Why is SO-2026-221 at risk?"},
    )
    assert c_adm == 200 and len(adm_res.get("tools_used", [])) >= 6, f"Expected >=6 tools for Admin: {adm_res}"
    print(f"[PASS] 6. 360-Degree Multi-Agent Synthesis (risk={adm_res['risk_level']}, tools={len(adm_res['tools_used'])})")

    # 7. ML Inference Calibrated Quantiles + Shadow Challenger
    c_w, w = http_json(
        "POST",
        "/api/v1/ml/predict/cms-wastage",
        body={
            "fabric_code": "FAB-PIQUE-220GSM",
            "planned_qty": 600,
            "marker_efficiency_pct": 82.5,
            "recent_lay_qc_defects": 14,
            "shade_lot_count": 2,
        },
    )
    assert c_w == 200 and w["wastage_pct_q10"] <= w["wastage_pct_q50"] <= w["wastage_pct_q90"], f"Invalid quantiles: {w}"
    c_t, t = http_json(
        "POST",
        "/api/v1/ml/predict/ems-turnaround",
        body={
            "vendor_code": "VND-PRINTCRAFT",
            "technique": "EMBROIDERY",
            "bundle_qty": 600,
            "vendor_daily_capacity": 400,
            "vendor_reliability_score": 84.0,
            "days_until_ex_factory": 4,
        },
    )
    assert c_t == 200 and t["turnaround_days_q10"] <= t["turnaround_days_q50"] <= t["turnaround_days_q90"], f"Invalid quantiles: {t}"
    c_s, s = 0, {}
    for _ in range(10):
        c_s, s = http_json("GET", "/api/v1/ml/shadow-log")
        if c_s == 200 and s.get("count", 0) >= 2:
            break
        time.sleep(0.2)
    assert c_s == 200 and s.get("count", 0) >= 2, f"Shadow log empty: {s}"
    print(f"[PASS] 7. ML Inference Quantiles & Shadow Challenger ({s['count']} shadow entries logged)")

    print("\n=== ALL 7 PRE-ORIGIN READINESS CHECKS PASSED! ===")


if __name__ == "__main__":
    try:
        main()
    except AssertionError as exc:
        print(f"[FAIL] {exc}")
        sys.exit(1)
