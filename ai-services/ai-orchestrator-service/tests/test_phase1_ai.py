from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx

from agents import extract_sales_order, run_rsms_advisor_agent
from auth import AIPrincipal, require_ai_principal
from main import app


def _make_principal(
    *,
    entitled: set[str],
    perms: set[str],
    tenant_id: str | None = None,
) -> AIPrincipal:
    return AIPrincipal(
        user_id="00000000-0000-0000-0000-000000000001",
        email="tester@acme.local",
        tenant_id=tenant_id,
        branch_id=None,
        department_code="CUTTING",
        entitled_modules=frozenset(entitled),
        permissions=frozenset(perms),
        is_super_admin=False,
    )


async def _post_ask(headers: dict[str, str] | None = None) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(
            "/api/v1/ai/ask",
            headers=headers or {},
            json={"question": "Why is SO-2026-221 at risk?"},
        )


def test_ask_requires_bearer_token() -> None:
    app.dependency_overrides.clear()
    resp = asyncio.run(_post_ask())
    assert resp.status_code in (401, 403)


def test_ask_blocks_user_without_ask_permission() -> None:
    app.dependency_overrides[require_ai_principal] = lambda: _make_principal(
        entitled={"core", "ai"},
        perms=set(),
    )
    try:
        resp = asyncio.run(_post_ask(headers={"Authorization": "Bearer fake-token"}))
        assert resp.status_code == 403
        assert resp.json()["detail"]["code"] == "PERMISSION_DENIED"
    finally:
        app.dependency_overrides.clear()


def test_ask_returns_degraded_payload_cleanly() -> None:
    app.dependency_overrides[require_ai_principal] = lambda: _make_principal(
        entitled={"core", "cms", "ems", "ai"},
        perms={"ai.assistant.ask"},
        tenant_id=None,
    )
    mock_result: dict[str, Any] = {
        "target_sales_order": "SO-2026-221",
        "agents_invoked": ["CuttingRiskAgent", "RSMSAdvisorAgent", "EMSVendorRiskAgent", "AegisSupervisor"],
        "risk_level": "high",
        "tools_used": ["core_get_order_book", "cms_get_lay_qc"],
        "citations": ["core:order_book (1 orders)"],
        "ml_predictions": {},
        "proposed_action": None,
        "degraded": True,
        "degraded_services": ["ems"],
        "model_used": "aegis-supervisor-deterministic-v2",
        "conclusion": "Partial synthesis with ems degraded.",
    }
    try:
        with patch("main.run_supervisor", new=AsyncMock(return_value=mock_result)):
            resp = asyncio.run(
                _post_ask(headers={"Authorization": "Bearer fake-token", "X-Correlation-ID": "corr-unit-1"})
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["degraded"] is True
        assert body["degraded_services"] == ["ems"]
        assert "RSMSAdvisorAgent" in body["agents_invoked"]
    finally:
        app.dependency_overrides.clear()


def test_extract_sales_order_and_rsms_advisor() -> None:
    assert extract_sales_order("Why is so-2026-221 delayed?") == "SO-2026-221"
    assert extract_sales_order("Show general cutting status") is None

    out = run_rsms_advisor_agent(
        {
            "cms_get_rolls": {"ok": True, "data": [{"roll_code": "R1", "available_length_m": "18.50"}]},
            "cms_get_rsms_scenarios": {
                "ok": True,
                "data": {"scenarios": [{"scenario_name": "min_end_bit", "roll_count": 2, "expected_end_bit_m": "3.20"}]},
            },
        }
    )
    assert any("RSMSAdvisorAgent" in f and "min_end_bit" in f for f in out["findings"])
    assert any("cms:rsms" in c for c in out["citations"])
