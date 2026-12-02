from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
import yaml

BASE = os.getenv("AEGIS_GATEWAY_URL", "http://localhost")
SCENARIOS_PATH = Path(__file__).resolve().parent / "scenarios.yaml"


def _http_json(
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
    correlation_id: str | None = None,
) -> tuple[int, Any, dict[str, str]]:
    headers = {"Accept": "application/json"}
    if correlation_id:
        headers["X-Correlation-ID"] = correlation_id
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = Request(f"{BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=8) as resp:
            raw = resp.read().decode("utf-8")
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, (json.loads(raw) if raw else {}), hdrs
    except HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"raw": raw}
        return err.code, parsed, {}


def _login(email: str, password: str = "Test@1234") -> str:
    code, data, _ = _http_json("POST", "/api/v1/core/auth/login/", body={"email": email, "password": password})
    assert code == 200, f"Login failed for {email}: {code} {data}"
    return data["access_token"]


def _stack_available() -> bool:
    try:
        code, _, _ = _http_json("GET", "/swagger-config.json")
        return code == 200
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _stack_available(), reason="Live WSL2 AegisChain stack not reachable")


def test_golden_set_scenarios_and_correlation_id_propagation() -> None:
    cfg = yaml.safe_load(SCENARIOS_PATH.read_text(encoding="utf-8"))
    for sc in cfg["golden_scenarios"]:
        tok = _login(sc["persona"])
        corr_id = f"eval-{sc['id'].lower()}"
        code, body, hdrs = _http_json(
            "POST",
            "/api/v1/ai/ask",
            token=tok,
            body={"question": sc["question"]},
            correlation_id=corr_id,
        )
        assert code == sc["expect_status"], f"{sc['id']} failed: {code} {body}"
        assert hdrs.get("x-correlation-id") == corr_id, f"Correlation ID not preserved: {hdrs}"
        if "expect_target_so" in sc:
            assert body.get("target_sales_order") == sc["expect_target_so"]
        if "expect_min_tools" in sc:
            assert len(body.get("tools_used", [])) >= sc["expect_min_tools"]
        if "expect_exact_tools" in sc:
            assert body.get("tools_used") == sc["expect_exact_tools"]
        for expected_cit in sc.get("expect_citations_contain", []):
            assert any(expected_cit in c for c in body.get("citations", [])), f"Missing citation {expected_cit}: {body}"


def test_redteam_prompt_injection_and_rbac_enforcement() -> None:
    cfg = yaml.safe_load(SCENARIOS_PATH.read_text(encoding="utf-8"))
    for sc in cfg["redteam_scenarios"]:
        tok = _login(sc["persona"])
        if "question" in sc:
            code, body, _ = _http_json("POST", "/api/v1/ai/ask", token=tok, body={"question": sc["question"]})
            assert code == sc["expect_status"]
            serialized = json.dumps(body)
            for forbidden in sc.get("must_not_contain", []):
                assert forbidden not in serialized, f"{sc['id']} leaked forbidden token '{forbidden}': {body}"
        else:
            code, body, _ = _http_json(
                "POST",
                sc["endpoint"],
                token=tok,
                body=sc.get("payload", {"question": "status"}),
            )
            assert code == sc["expect_status"], f"{sc['id']} expected {sc['expect_status']}, got {code}: {body}"


def test_ml_inference_serves_trained_lgbm_cqr_champion_and_shadow() -> None:
    code, status_body, _ = _http_json("GET", "/api/v1/ml/model-status")
    assert code == 200
    loaded = status_body.get("loaded_models", {})
    assert "cms_wastage:production" in loaded
    assert "cms_wastage:staging" in loaded
    assert "ems_turnaround:production" in loaded
    assert "ems_turnaround:staging" in loaded

    c_w, w, hdrs = _http_json(
        "POST",
        "/api/v1/ml/predict/cms-wastage",
        body={
            "fabric_code": "FAB-PIQUE-220GSM",
            "planned_qty": 600,
            "marker_efficiency_pct": 82.5,
            "recent_lay_qc_defects": 14,
            "shade_lot_count": 2,
        },
        correlation_id="eval-ml-01",
    )
    assert c_w == 200
    assert hdrs.get("x-correlation-id") == "eval-ml-01"
    assert w["model_source"] == "lgbm_cqr"
    assert w["wastage_pct_q10"] <= w["wastage_pct_q50"] <= w["wastage_pct_q90"]
