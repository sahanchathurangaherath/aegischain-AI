from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, status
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

_bearer = HTTPBearer(auto_error=True)
_jwk_client = PyJWKClient(JWKS_URL, cache_keys=True, lifespan=300)

app = FastAPI(title="AegisChain — MCP Tool Gateway", version="1.0.0")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    service: str
    module_code: str
    required_permission: str
    path: str
    description: str


TOOL_CATALOG: dict[str, ToolSpec] = {
    "core_get_order_book": ToolSpec(
        name="core_get_order_book",
        service="core",
        module_code="core",
        required_permission="core.order_book.view",
        path="/api/v1/core/order-book/",
        description="Read tenant-scoped Order Book entries.",
    ),
    "cms_get_cut_orders": ToolSpec(
        name="cms_get_cut_orders",
        service="cms",
        module_code="cms",
        required_permission="cms.cut_order.view",
        path="/api/v1/cms/cut-orders/",
        description="Read CMS cut orders for the active company.",
    ),
    "cms_get_rolls": ToolSpec(
        name="cms_get_rolls",
        service="cms",
        module_code="cms",
        required_permission="cms.roll.view",
        path="/api/v1/cms/rolls/",
        description="Read CMS fabric roll balances and shade groups.",
    ),
    "cms_get_lay_qc": ToolSpec(
        name="cms_get_lay_qc",
        service="cms",
        module_code="cms",
        required_permission="cms.qc.view",
        path="/api/v1/cms/lay-qc/",
        description="Read CMS Lay QC inspection pass/fail logs.",
    ),
    "ems_get_vendors": ToolSpec(
        name="ems_get_vendors",
        service="ems",
        module_code="ems",
        required_permission="ems.wip.view",
        path="/api/v1/ems/vendors/",
        description="Read EMS embellishment vendors, daily capacity, and reliability.",
    ),
    "ems_get_wip_bundles": ToolSpec(
        name="ems_get_wip_bundles",
        service="ems",
        module_code="ems",
        required_permission="ems.wip.view",
        path="/api/v1/ems/wip-bundles/",
        description="Read EMS supplier WIP bundle statuses.",
    ),
}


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


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "healthy", "service": "mcp-gateway-service"}


@app.get("/tools")
async def list_allowed_tools(caller: tuple[dict[str, Any], str] = Depends(_verify_caller)) -> dict[str, Any]:
    payload, _ = caller
    allowed = [
        {
            "name": t.name,
            "service": t.service,
            "description": t.description,
        }
        for t in TOOL_CATALOG.values()
        if _is_allowed(payload, t)
    ]
    return {"tools": allowed, "count": len(allowed)}


@app.post("/tools/{tool_name}")
async def invoke_tool(
    tool_name: str,
    caller: tuple[dict[str, Any], str] = Depends(_verify_caller),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    payload, raw_token = caller
    tool = TOOL_CATALOG.get(tool_name)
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

    headers = {"Authorization": f"Bearer {raw_token}"}
    if x_correlation_id:
        headers["X-Correlation-ID"] = x_correlation_id

    url = f"{GATEWAY_URL}{tool.path}"
    try:
        async with httpx.AsyncClient(timeout=TOOL_TIMEOUT_SECONDS) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code >= 500:
                return {
                    "ok": False,
                    "degraded": True,
                    "service": tool.service,
                    "tool": tool.name,
                    "error": f"Upstream returned {resp.status_code}",
                    "data": [],
                }
            resp.raise_for_status()
            return {
                "ok": True,
                "degraded": False,
                "service": tool.service,
                "tool": tool.name,
                "data": resp.json(),
            }
    except (httpx.TimeoutException, httpx.ConnectError, httpx.HTTPError) as exc:
        logger.warning("mcp_tool_degraded", tool=tool.name, service=tool.service, error=str(exc))
        return {
            "ok": False,
            "degraded": True,
            "service": tool.service,
            "tool": tool.name,
            "error": f"{tool.service}-service unavailable",
            "data": [],
        }
