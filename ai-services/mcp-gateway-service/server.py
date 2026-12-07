from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
import os
import time
from typing import Any

from fastapi import Body, Depends, FastAPI, Header, HTTPException, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import httpx
import jwt
from jwt import PyJWKClient
import structlog

logger = structlog.get_logger("mcp-gateway")

GATEWAY_URL = os.getenv("ERP_GATEWAY_URL", "http://caddy:80")
JWKS_URL = os.getenv("JWT_JWKS_URL", "http://platform-core:8000/api/v1/core/.well-known/jwks.json")
JWT_ISSUER = os.getenv("JWT_ISSUER", "aegischain-core")
JWT_AUDIENCE = os.getenv("JWT_AUDIENCE", "aegischain-services")
TOOL_TIMEOUT_SECONDS = float(os.getenv("TOOL_TIMEOUT_SECONDS", "2.5"))
CB_FAILURE_THRESHOLD = int(os.getenv("CB_FAILURE_THRESHOLD", "3"))
CB_RECOVERY_SECONDS = float(os.getenv("CB_RECOVERY_SECONDS", "30.0"))

_bearer = HTTPBearer(auto_error=True)
_jwk_client = PyJWKClient(JWKS_URL, cache_keys=True, lifespan=300)

app = FastAPI(
    title="AegisChain — MCP Tool Gateway",
    version="2.0.0",
    openapi_url="/api/v1/mcp/openapi.json",
    docs_url="/api/v1/mcp/docs",
)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    service: str
    module_code: str
    required_permission: str
    method: str
    path: str
    description: str
    post_filter: str | None = None


class ServiceCircuitBreaker:
    """Lightweight per-service circuit breaker (CLOSED -> OPEN -> HALF_OPEN)."""

    def __init__(self, threshold: int = CB_FAILURE_THRESHOLD, recovery_seconds: float = CB_RECOVERY_SECONDS) -> None:
        self.threshold = threshold
        self.recovery_seconds = recovery_seconds
        self._failures: dict[str, int] = {}
        self._opened_until: dict[str, float] = {}

    def is_open(self, service: str) -> bool:
        until = self._opened_until.get(service, 0.0)
        if until <= 0.0:
            return False
        if time.monotonic() >= until:
            # Transition to HALF_OPEN: allow next probe
            self._opened_until[service] = 0.0
            self._failures[service] = max(0, self.threshold - 1)
            return False
        return True

    def record_success(self, service: str) -> None:
        self._failures[service] = 0
        self._opened_until[service] = 0.0

    def record_failure(self, service: str) -> bool:
        count = self._failures.get(service, 0) + 1
        self._failures[service] = count
        if count >= self.threshold:
            self._opened_until[service] = time.monotonic() + self.recovery_seconds
            return True
        return False

    def snapshot(self) -> dict[str, dict[str, Any]]:
        now = time.monotonic()
        services = sorted(set(self._failures.keys()) | {"core", "cms", "ems"})
        return {
            svc: {
                "state": "OPEN" if self._opened_until.get(svc, 0.0) > now else "CLOSED",
                "consecutive_failures": self._failures.get(svc, 0),
                "retry_after_seconds": max(0.0, round(self._opened_until.get(svc, 0.0) - now, 1)),
            }
            for svc in services
        }


circuit_breaker = ServiceCircuitBreaker()


TOOL_CATALOG: dict[str, ToolSpec] = {
    "core_get_order_book": ToolSpec(
        name="core_get_order_book",
        service="core",
        module_code="core",
        required_permission="core.order_book.view",
        method="GET",
        path="/api/v1/core/order-book/",
        description="Read tenant-scoped Order Book entries.",
    ),
    "cms_get_cut_orders": ToolSpec(
        name="cms_get_cut_orders",
        service="cms",
        module_code="cms",
        required_permission="cms.cut_order.view",
        method="GET",
        path="/api/v1/cms/cut-orders/",
        description="Read CMS cut orders for the active company.",
    ),
    "cms_get_rolls": ToolSpec(
        name="cms_get_rolls",
        service="cms",
        module_code="cms",
        required_permission="cms.roll.view",
        method="GET",
        path="/api/v1/cms/rolls/",
        description="Read CMS fabric roll balances and shade groups.",
    ),
    "cms_get_lay_qc": ToolSpec(
        name="cms_get_lay_qc",
        service="cms",
        module_code="cms",
        required_permission="cms.qc.view",
        method="GET",
        path="/api/v1/cms/lay-qc/",
        description="Read CMS Lay QC inspection pass/fail logs.",
    ),
    "cms_get_rsms_scenarios": ToolSpec(
        name="cms_get_rsms_scenarios",
        service="cms",
        module_code="cms",
        required_permission="cms.roll.view",
        method="POST",
        path="/api/v1/cms/rsms/recommend/",
        description="Compute ranked RSMS v1 roll/lay scenarios for a fabric code and required length.",
    ),
    "cms_get_lay_sheets": ToolSpec(
        name="cms_get_lay_sheets",
        service="cms",
        module_code="cms",
        required_permission="cms.cut_order.view",
        method="GET",
        path="/api/v1/cms/lay-sheets/",
        description="Read versioned CMS Lay Sheets, roll sequence allocations, and Lay QC clearance status.",
    ),
    "cms_get_variances": ToolSpec(
        name="cms_get_variances",
        service="cms",
        module_code="cms",
        required_permission="cms.cut_order.view",
        method="GET",
        path="/api/v1/cms/variances/",
        description="Read fabric roll tag-vs-actual variance records from cutting floor captures.",
    ),
    "cms_get_cost_comparisons": ToolSpec(
        name="cms_get_cost_comparisons",
        service="cms",
        module_code="cms",
        required_permission="cms.cut_order.view",
        method="GET",
        path="/api/v1/cms/cost-comparisons/",
        description="Read RSMS worst-case vs optimized fabric usage and cost savings.",
    ),
    "cms_get_cutting_tables": ToolSpec(
        name="cms_get_cutting_tables",
        service="cms",
        module_code="cms",
        required_permission="cms.cut_order.view",
        method="GET",
        path="/api/v1/cms/cutting-tables/",
        description="Read cutting table capacities (daily productive minutes, operators, efficiency).",
    ),
    "cms_get_fabric_reconciliation": ToolSpec(
        name="cms_get_fabric_reconciliation",
        service="cms",
        module_code="cms",
        required_permission="cms.roll.view",
        method="GET",
        path="/api/v1/cms/analytics/fabric-reconciliation/",
        description="Read deterministic Decimal fabric reconciliation (issued vs expected vs returns vs scrap).",
    ),
    "cms_get_cut_to_bundle_audit": ToolSpec(
        name="cms_get_cut_to_bundle_audit",
        service="cms",
        module_code="cms",
        required_permission="cms.cut_order.view",
        method="GET",
        path="/api/v1/cms/analytics/cut-to-bundle-audit/",
        description="Reconcile CutBatch accepted quantities against CutBundle quantities and missing components.",
    ),
    "cms_get_recut_matching_rolls": ToolSpec(
        name="cms_get_recut_matching_rolls",
        service="cms",
        module_code="cms",
        required_permission="cms.roll.view",
        method="GET",
        path="/api/v1/cms/analytics/recut-matching-rolls/",
        description="Find AVAILABLE remnant rolls matching a RecutRequest's exact shade and shrinkage group.",
    ),
    "cms_get_scrap_anomalies": ToolSpec(
        name="cms_get_scrap_anomalies",
        service="cms",
        module_code="cms",
        required_permission="cms.roll.view",
        method="GET",
        path="/api/v1/cms/analytics/scrap-anomalies/",
        description="Detect suspicious scrap write-offs exceeding rolling average or logged without QC failure.",
    ),
    "cms_get_recuts": ToolSpec(
        name="cms_get_recuts",
        service="cms",
        module_code="cms",
        required_permission="cms.qc.view",
        method="GET",
        path="/api/v1/cms/recuts/",
        description="Read CMS defect-linked recut requests and approval statuses.",
    ),
    "cms_get_panel_qc": ToolSpec(
        name="cms_get_panel_qc",
        service="cms",
        module_code="cms",
        required_permission="cms.qc.view",
        method="GET",
        path="/api/v1/cms/panel-qc/",
        description="Read post-cutting panel QC inspection results and defect reasons.",
    ),
    "ems_get_vendors": ToolSpec(
        name="ems_get_vendors",
        service="ems",
        module_code="ems",
        required_permission="ems.wip.view",
        method="GET",
        path="/api/v1/ems/vendors/",
        description="Read EMS embellishment vendors, daily capacity, and reliability.",
    ),
    "ems_get_wip_bundles": ToolSpec(
        name="ems_get_wip_bundles",
        service="ems",
        module_code="ems",
        required_permission="ems.wip.view",
        method="GET",
        path="/api/v1/ems/wip-bundles/",
        description="Read EMS supplier WIP bundle statuses.",
    ),
    "ems_get_delayed_bundles": ToolSpec(
        name="ems_get_delayed_bundles",
        service="ems",
        module_code="ems",
        required_permission="ems.wip.view",
        method="GET",
        path="/api/v1/ems/wip-bundles/",
        description="Read overdue EMS supplier WIP bundles past expected return date.",
        post_filter="delayed_bundles",
    ),
    "ems_get_qc_defects": ToolSpec(
        name="ems_get_qc_defects",
        service="ems",
        module_code="ems",
        required_permission="ems.qc.view",
        method="GET",
        path="/api/v1/ems/qc-inspections/",
        description="Read failed EMS quality inspections and defect counts.",
        post_filter="failed_qc",
    ),
}

# Spec-name aliases so both canonical and plan tool names resolve cleanly
TOOL_ALIASES: dict[str, str] = {
    "cms_get_cut_order": "cms_get_cut_orders",
    "cms_get_roll_balances": "cms_get_rolls",
    "cms_get_lay_qc_failures": "cms_get_lay_qc",
    "ems_get_vendor_wip": "ems_get_wip_bundles",
}


def _resolve_tool(tool_name: str) -> ToolSpec | None:
    canonical = TOOL_ALIASES.get(tool_name, tool_name)
    return TOOL_CATALOG.get(canonical)


def _apply_post_filter(post_filter: str | None, data: Any) -> Any:
    if not isinstance(data, list) or not post_filter:
        return data
    if post_filter == "delayed_bundles":
        today_iso = date.today().isoformat()
        return [
            b
            for b in data
            if b.get("status") in {"awaiting_intake", "in_vendor_wip"}
            and b.get("expected_return_date")
            and str(b["expected_return_date"]) < today_iso
        ]
    if post_filter == "failed_qc":
        return [q for q in data if q.get("result") == "FAILED"]
    return data


def _verify_caller(creds: HTTPAuthorizationCredentials = Depends(_bearer)) -> tuple[dict[str, Any], str]:
    try:
        key = _jwk_client.get_signing_key_from_jwt(creds.credentials).key
        payload = jwt.decode(
            creds.credentials,
            key,
            algorithms=["RS256"],
            issuer=JWT_ISSUER,
            audience=JWT_AUDIENCE,
        )
        return payload, creds.credentials
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid JWT: {exc}") from exc


def _is_allowed(payload: dict[str, Any], tool: ToolSpec) -> bool:
    if payload.get("is_super_admin"):
        return True
    entitled = set(payload.get("entitled_modules", []))
    perms = set(payload.get("permissions", []))
    return tool.module_code in entitled and tool.required_permission in perms


async def _execute_tool(
    tool: ToolSpec,
    raw_token: str,
    correlation_id: str | None,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if circuit_breaker.is_open(tool.service):
        return {
            "ok": False,
            "degraded": True,
            "circuit_open": True,
            "service": tool.service,
            "tool": tool.name,
            "error": f"{tool.service}-service circuit breaker OPEN",
            "data": [],
        }

    headers = {"Authorization": f"Bearer {raw_token}"}
    if correlation_id:
        headers["X-Correlation-ID"] = correlation_id

    url = f"{GATEWAY_URL}{tool.path}"
    try:
        async with httpx.AsyncClient(timeout=TOOL_TIMEOUT_SECONDS) as client:
            if tool.method == "POST":
                body = arguments or {
                    "fabric_code": "FAB-PIQUE-220GSM",
                    "required_length_m": "40.00",
                    "min_width_mm": 1450,
                }
                resp = await client.post(url, headers=headers, json=body)
            else:
                query_params = {k: str(v) for k, v in (arguments or {}).items() if v is not None}
                resp = await client.get(url, headers=headers, params=query_params or None)

            if resp.status_code >= 500:
                opened = circuit_breaker.record_failure(tool.service)
                return {
                    "ok": False,
                    "degraded": True,
                    "circuit_open": opened,
                    "service": tool.service,
                    "tool": tool.name,
                    "error": f"Upstream returned {resp.status_code}",
                    "data": [],
                }
            resp.raise_for_status()
            circuit_breaker.record_success(tool.service)
            data = _apply_post_filter(tool.post_filter, resp.json())
            return {
                "ok": True,
                "degraded": False,
                "circuit_open": False,
                "service": tool.service,
                "tool": tool.name,
                "data": data,
            }
    except (httpx.TimeoutException, httpx.ConnectError, httpx.HTTPError) as exc:
        opened = circuit_breaker.record_failure(tool.service)
        logger.warning("mcp_tool_degraded", tool=tool.name, service=tool.service, circuit_open=opened, error=str(exc))
        return {
            "ok": False,
            "degraded": True,
            "circuit_open": opened,
            "service": tool.service,
            "tool": tool.name,
            "error": f"{tool.service}-service unavailable",
            "data": [],
        }


@app.get("/health")
@app.get("/api/v1/mcp/health")
async def health() -> dict[str, str]:
    return {"status": "healthy", "service": "mcp-gateway-service"}


@app.get("/metrics")
async def metrics():
    from starlette.responses import PlainTextResponse

    snap = circuit_breaker.snapshot()
    lines = ["# TYPE aegis_mcp_circuit_open gauge"]
    for svc, st in snap.items():
        val = 1 if st["state"] == "OPEN" else 0
        lines.append(f'aegis_mcp_circuit_open{{service="{svc}"}} {val}')
    return PlainTextResponse("\n".join(lines) + "\n")


@app.get("/api/v1/mcp/circuit-status")
async def circuit_status() -> dict[str, Any]:
    return {"circuits": circuit_breaker.snapshot()}


@app.get("/tools")
@app.get("/api/v1/mcp/tools")
async def list_allowed_tools(caller: tuple[dict[str, Any], str] = Depends(_verify_caller)) -> dict[str, Any]:
    payload, _ = caller
    allowed = [
        {"name": t.name, "service": t.service, "method": t.method, "description": t.description}
        for t in TOOL_CATALOG.values()
        if _is_allowed(payload, t)
    ]
    return {"tools": allowed, "count": len(allowed)}


@app.post("/tools/{tool_name}")
@app.post("/api/v1/mcp/tools/{tool_name}")
async def invoke_tool(
    tool_name: str,
    arguments: dict[str, Any] | None = Body(default=None),
    caller: tuple[dict[str, Any], str] = Depends(_verify_caller),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    payload, raw_token = caller
    tool = _resolve_tool(tool_name)
    if not tool:
        raise HTTPException(status_code=404, detail=f"Unknown tool '{tool_name}'")

    if not _is_allowed(payload, tool):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "TOOL_PERMISSION_DENIED",
                "tool": tool.name,
                "required_module": tool.module_code,
                "required_permission": tool.required_permission,
            },
        )

    return await _execute_tool(tool, raw_token, x_correlation_id, arguments)


@app.post("/api/v1/mcp/rpc")
async def mcp_jsonrpc(
    request_body: dict[str, Any] = Body(...),
    caller: tuple[dict[str, Any], str] = Depends(_verify_caller),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    """Streamable HTTP MCP JSON-RPC 2.0 handler (`tools/list`, `tools/call`)."""
    payload, raw_token = caller
    req_id = request_body.get("id")
    method = request_body.get("method")
    params = request_body.get("params") or {}

    if method == "tools/list":
        tools = [
            {"name": t.name, "description": t.description, "inputSchema": {"type": "object", "properties": {}}}
            for t in TOOL_CATALOG.values()
            if _is_allowed(payload, t)
        ]
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}}

    if method == "tools/call":
        name = str(params.get("name", ""))
        args = params.get("arguments") or {}
        tool = _resolve_tool(name)
        if not tool:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown tool '{name}'"}}
        if not _is_allowed(payload, tool):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32003, "message": "TOOL_PERMISSION_DENIED"}}
        res = await _execute_tool(tool, raw_token, x_correlation_id, args)
        return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps(res)}]}}

    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unsupported method '{method}'"}}


@app.get("/api/v1/mcp/sse")
async def mcp_sse_stream(caller: tuple[dict[str, Any], str] = Depends(_verify_caller)) -> StreamingResponse:
    """SSE endpoint advertising permitted MCP tools and RPC endpoint."""
    payload, _ = caller
    allowed = [t.name for t in TOOL_CATALOG.values() if _is_allowed(payload, t)]

    async def _event_gen():
        yield f"event: endpoint\ndata: /api/v1/mcp/rpc\n\n"
        yield f"event: tools\ndata: {json.dumps({'tools': allowed})}\n\n"

    return StreamingResponse(_event_gen(), media_type="text/event-stream")
