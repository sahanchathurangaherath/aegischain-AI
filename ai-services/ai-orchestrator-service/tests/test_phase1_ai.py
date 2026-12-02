from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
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
        "risk_level": "high",
        "tools_used": ["core_get_order_book", "cms_get_lay_qc"],
        "citations": ["core:order_book (1 orders)"],
        "ml_predictions": {},
        "proposed_action": None,
        "degraded": True,
        "degraded_services": ["ems"],
        "conclusion": "Partial synthesis with ems degraded.",
    }
    try:
        with patch("main.run_supervisor", new=AsyncMock(return_value=mock_result)):
            resp = asyncio.run(
                _post_ask(
                    headers={
                        "Authorization": "Bearer fake-token",
                        "X-Correlation-ID": "corr-unit-1",
                    }
                )
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["degraded"] is True
        assert body["degraded_services"] == ["ems"]
    finally:
        app.dependency_overrides.clear()
