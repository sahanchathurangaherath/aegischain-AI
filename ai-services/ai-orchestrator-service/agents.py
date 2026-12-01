from __future__ import annotations

import asyncio
import os
from typing import Any

import httpx

MCP_GATEWAY_URL = os.getenv("MCP_GATEWAY_URL", "http://mcp-gateway:8004")


async def _call_mcp_tool(
    client: httpx.AsyncClient,
    tool_name: str,
    raw_token: str,
    correlation_id: str | None,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {raw_token}"}
    if correlation_id:
        headers["X-Correlation-ID"] = correlation_id
    try:
        resp = await client.post(f"{MCP_GATEWAY_URL}/tools/{tool_name}", headers=headers)
        if resp.status_code == 403:
            return {"ok": False, "degraded": False, "skipped_reason": "not_permitted", "tool": tool_name, "data": []}
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        return {
            "ok": False,
            "degraded": True,
            "service": tool_name.split("_")[0],
            "tool": tool_name,
            "error": str(exc),
            "data": [],
        }


async def run_supervisor(
    *,
    question: str,
    raw_token: str,
    correlation_id: str | None,
) -> dict[str, Any]:
    """
    AegisSupervisor: discovers caller-permitted tools from `mcp-gateway-service`,
    runs CuttingRiskAgent + EMSVendorRiskAgent + OrderBook checks in parallel,
    and synthesizes a cited, fault-tolerant explanation.
    """
    headers = {"Authorization": f"Bearer {raw_token}"}
    async with httpx.AsyncClient(timeout=5.0) as client:
        tools_resp = await client.get(f"{MCP_GATEWAY_URL}/tools", headers=headers)
        tools_resp.raise_for_status()
        allowed_names = [t["name"] for t in tools_resp.json().get("tools", [])]

        results = await asyncio.gather(
            *[_call_mcp_tool(client, name, raw_token, correlation_id) for name in allowed_names]
        )

    by_tool = {r["tool"]: r for r in results}
    degraded_services = sorted({r["service"] for r in results if r.get("degraded") and r.get("service")})
    citations: list[str] = []
    findings: list[str] = []
    risk_level = "low"

    # 1. Order Book context
    ob_res = by_tool.get("core_get_order_book")
    if ob_res and ob_res.get("ok"):
        orders = ob_res.get("data") or []
        citations.append(f"core:order_book ({len(orders)} orders)")
        if orders:
            so_list = ", ".join(o.get("sales_order_no", "?") for o in orders[:5])
            findings.append(f"Active Order Book entries visible to you: {so_list}.")

    # 2. CuttingRiskAgent synthesis
    qc_res = by_tool.get("cms_get_lay_qc")
    if qc_res and qc_res.get("ok"):
        qc_rows = qc_res.get("data") or []
        failed_qc = [q for q in qc_rows if q.get("result") == "FAILED"]
        citations.append(f"cms:lay_qc ({len(failed_qc)} failed / {len(qc_rows)} total)")
        if failed_qc:
            risk_level = "high"
            total_defects = sum(int(q.get("defect_count", 0)) for q in failed_qc)
            findings.append(
                f"[CuttingRiskAgent] {len(failed_qc)} FAILED Lay QC inspection(s) with {total_defects} total defects."
            )

    co_res = by_tool.get("cms_get_cut_orders")
    if co_res and co_res.get("ok"):
        cut_orders = co_res.get("data") or []
        citations.append(f"cms:cut_orders ({len(cut_orders)})")

    # 3. EMSVendorRiskAgent synthesis
    wip_res = by_tool.get("ems_get_wip_bundles")
    if wip_res and wip_res.get("ok"):
        bundles = wip_res.get("data") or []
        qc_failed = [b for b in bundles if b.get("status") == "qc_failed"]
        awaiting = [b for b in bundles if b.get("status") == "awaiting_intake"]
        citations.append(f"ems:wip_bundles ({len(bundles)} bundles)")
        if qc_failed:
            risk_level = "critical" if risk_level == "high" else "high"
            findings.append(f"[EMSVendorRiskAgent] {len(qc_failed)} EMS bundle(s) failed QC.")
        if awaiting:
            findings.append(f"[EMSVendorRiskAgent] {len(awaiting)} bundle(s) awaiting EMS intake from Cutting.")

    if degraded_services:
        findings.append(
            f"[Degraded Mode] Could not reach {', '.join(degraded_services)}-service; analysis uses available services only."
        )

    if not findings:
        findings.append("No active cutting or embellishment risk flags detected within your permitted scope.")

    return {
        "risk_level": risk_level,
        "tools_used": allowed_names,
        "citations": citations,
        "degraded": bool(degraded_services),
        "degraded_services": degraded_services,
        "conclusion": f"Question: {question} | Risk: {risk_level.upper()} | " + " ".join(findings),
    }
