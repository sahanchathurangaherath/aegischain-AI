from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import httpx

import server
from server import _verify_caller, app, circuit_breaker


def _override_caller(entitled: list[str], perms: list[str], is_super: bool = False):
    payload = {
        "sub": "user-1",
        "is_super_admin": is_super,
        "entitled_modules": entitled,
        "permissions": perms,
    }
    app.dependency_overrides[_verify_caller] = lambda: (payload, "raw-jwt-token")


async def _req(method: str, path: str, json_body=None, headers=None) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, path, json=json_body, headers=headers or {})


def test_tool_list_filters_by_module_and_permission() -> None:
    _override_caller(entitled=["core", "cms"], perms=["core.order_book.view", "cms.roll.view"])
    try:
        resp = asyncio.run(_req("GET", "/api/v1/mcp/tools"))
        assert resp.status_code == 200
        names = {t["name"] for t in resp.json()["tools"]}
        assert names == {"core_get_order_book", "cms_get_rolls", "cms_get_rsms_scenarios"}
    finally:
        app.dependency_overrides.clear()


def test_circuit_breaker_opens_after_consecutive_failures() -> None:
    circuit_breaker.record_success("ems")
    _override_caller(entitled=["core", "ems"], perms=["ems.wip.view"])
    try:
        with patch("httpx.AsyncClient.get", new=AsyncMock(side_effect=httpx.ConnectError("down"))):
            for _ in range(3):
                r = asyncio.run(_req("POST", "/tools/ems_get_wip_bundles"))
                assert r.status_code == 200
                assert r.json()["degraded"] is True

        # 4th call short-circuits immediately without hitting upstream
        r4 = asyncio.run(_req("POST", "/tools/ems_get_wip_bundles"))
        assert r4.status_code == 200
        assert r4.json()["degraded"] is True
        assert r4.json()["circuit_open"] is True
    finally:
        circuit_breaker.record_success("ems")
        app.dependency_overrides.clear()


def test_mcp_jsonrpc_tools_list_and_denied_call() -> None:
    _override_caller(entitled=["core"], perms=["core.order_book.view"])
    try:
        r_list = asyncio.run(
            _req("POST", "/api/v1/mcp/rpc", json_body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        )
        assert r_list.status_code == 200
        assert [t["name"] for t in r_list.json()["result"]["tools"]] == ["core_get_order_book"]

        r_deny = asyncio.run(
            _req(
                "POST",
                "/api/v1/mcp/rpc",
                json_body={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "ems_get_wip_bundles"},
                },
            )
        )
        assert r_deny.status_code == 200
        assert r_deny.json()["error"]["message"] == "TOOL_PERMISSION_DENIED"
    finally:
        app.dependency_overrides.clear()
