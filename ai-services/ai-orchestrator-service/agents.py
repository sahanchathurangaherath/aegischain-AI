from __future__ import annotations

import asyncio
import os
import re
from typing import Any

import httpx

MCP_GATEWAY_URL = os.getenv("MCP_GATEWAY_URL", "http://mcp-gateway:8004")
ML_INFERENCE_URL = os.getenv("ML_INFERENCE_URL", "http://ml-inference:8003")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://host.docker.internal:11434")
LLM_MODEL = os.getenv("LLM_MODEL", "qwen2.5:7b")

_SO_PATTERN = re.compile(r"\bSO-\d{4}-\d+\b", re.IGNORECASE)


def extract_sales_order(question: str) -> str | None:
    match = _SO_PATTERN.search(question)
    return match.group(0).upper() if match else None


async def _call_mcp_tool(
    client: httpx.AsyncClient,
    tool_name: str,
    raw_token: str,
    correlation_id: str | None,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {raw_token}"}
    if correlation_id:
        headers["X-Correlation-ID"] = correlation_id
    try:
        resp = await client.post(f"{MCP_GATEWAY_URL}/tools/{tool_name}", headers=headers, json=arguments)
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


async def _call_ml(client: httpx.AsyncClient, path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    try:
        resp = await client.post(f"{ML_INFERENCE_URL}{path}", json=payload, timeout=2.5)
        resp.raise_for_status()
        return resp.json()
    except Exception:
        return None


async def _synthesize_with_ollama(
    client: httpx.AsyncClient,
    *,
    question: str,
    risk_level: str,
    findings: list[str],
    citations: list[str],
) -> tuple[str, str]:
    """Synthesize final conclusion via local Ollama with fast deterministic fallback if offline."""
    fallback = f"Question: {question} | Risk: {risk_level.upper()} | " + " ".join(findings)
    if not LLM_BASE_URL or os.getenv("DISABLE_OLLAMA", "0") == "1":
        return fallback, "aegis-supervisor-deterministic-v2"

    prompt = (
        "You are AegisSupervisor for an apparel ERP. Answer concisely in 2-3 sentences using ONLY these verified facts.\n"
        f"Question: {question}\n"
        f"Risk Level: {risk_level.upper()}\n"
        f"Findings: {' '.join(findings)}\n"
        f"Citations: {', '.join(citations)}\n"
    )
    try:
        resp = await client.post(
            f"{LLM_BASE_URL.rstrip('/')}/api/generate",
            json={"model": LLM_MODEL, "prompt": prompt, "stream": False},
            timeout=3.0,
        )
        if resp.status_code == 200:
            text = (resp.json().get("response") or "").strip()
            if text:
                return text, f"ollama:{LLM_MODEL}"
    except Exception:
        pass
    return fallback, "aegis-supervisor-deterministic-v2"


async def run_cutting_risk_agent(
    client: httpx.AsyncClient,
    by_tool: dict[str, dict[str, Any]],
    target_so: str | None,
) -> dict[str, Any]:
    """CuttingRiskAgent: analyzes CMS Cut Orders + Lay QC failures + ML wastage quantiles."""
    findings: list[str] = []
    citations: list[str] = []
    ml_predictions: dict[str, Any] = {}
    proposed_action: dict[str, Any] | None = None
    risk = "low"

    co_res = by_tool.get("cms_get_cut_orders")
    qc_res = by_tool.get("cms_get_lay_qc")

    cut_orders = (co_res.get("data") or []) if (co_res and co_res.get("ok")) else []
    if target_so:
        scoped_co = [c for c in cut_orders if str(c.get("sales_order_no", "")).upper() == target_so]
        cut_orders = scoped_co or cut_orders
    if co_res and co_res.get("ok"):
        citations.append(f"cms:cut_orders ({len(cut_orders)})")

    if qc_res and qc_res.get("ok"):
        qc_rows = qc_res.get("data") or []
        failed_qc = [q for q in qc_rows if q.get("result") == "FAILED"]
        citations.append(f"cms:lay_qc ({len(failed_qc)} failed / {len(qc_rows)} total)")
        if failed_qc:
            risk = "high"
            total_defects = sum(int(q.get("defect_count", 0)) for q in failed_qc)
            findings.append(
                f"[CuttingRiskAgent] {len(failed_qc)} FAILED Lay QC inspection(s) with {total_defects} total defects."
            )
            first_co = cut_orders[0] if cut_orders else {}
            ml_w = await _call_ml(
                client,
                "/api/v1/ml/predict/cms-wastage",
                {
                    "fabric_code": first_co.get("fabric_code", "FAB-PIQUE-220GSM"),
                    "planned_qty": int(first_co.get("planned_qty", 600)),
                    "marker_efficiency_pct": 82.5,
                    "recent_lay_qc_defects": total_defects,
                    "shade_lot_count": 2,
                },
            )
            if ml_w:
                ml_predictions["cms_wastage"] = ml_w
                citations.append(f"ml:cms-wastage ({ml_w['model_version']})")
                findings.append(
                    f"[ML Wastage] q90 wastage={ml_w['wastage_pct_q90']}%, "
                    f"recommended recut buffer={ml_w['recommended_recut_buffer_pcs']} pcs."
                )
                proposed_action = {
                    "target_service": "cms",
                    "action": "CREATE_RECUT_BUFFER",
                    "cut_order_no": first_co.get("cut_order_no", "CO-2026-01"),
                    "recommended_recut_buffer_pcs": ml_w["recommended_recut_buffer_pcs"],
                    "reason": f"{len(failed_qc)} Lay QC failure(s), q90 wastage {ml_w['wastage_pct_q90']}%",
                }

    return {
        "risk": risk,
        "findings": findings,
        "citations": citations,
        "ml_predictions": ml_predictions,
        "proposed_action": proposed_action,
    }


def run_rsms_advisor_agent(by_tool: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """RSMSAdvisorAgent: evaluates fabric roll balances & ranked RSMS v1 lay scenarios."""
    findings: list[str] = []
    citations: list[str] = []

    rolls_res = by_tool.get("cms_get_rolls")
    if rolls_res and rolls_res.get("ok"):
        rolls = rolls_res.get("data") or []
        citations.append(f"cms:rolls ({len(rolls)} rolls)")
        low_rolls = [r for r in rolls if float(r.get("available_length_m", 0)) < 25.0]
        if low_rolls:
            findings.append(f"[RSMSAdvisorAgent] {len(low_rolls)} fabric roll(s) below 25m remnant threshold.")

    rsms_res = by_tool.get("cms_get_rsms_scenarios")
    if rsms_res and rsms_res.get("ok"):
        rsms_data = rsms_res.get("data") or {}
        scenarios = rsms_data.get("scenarios") or []
        citations.append(f"cms:rsms ({len(scenarios)} scenarios)")
        if scenarios:
            best = scenarios[0]
            findings.append(
                f"[RSMSAdvisorAgent] Best roll plan '{best.get('scenario_name')}' uses "
                f"{best.get('roll_count')} roll(s) with {best.get('expected_end_bit_m')}m expected end-bit."
            )

    return {"findings": findings, "citations": citations}


async def run_ems_vendor_risk_agent(
    client: httpx.AsyncClient,
    by_tool: dict[str, dict[str, Any]],
    target_so: str | None,
) -> dict[str, Any]:
    """EMSVendorRiskAgent: analyzes EMS WIP bundles, overdue returns, QC defects, and ML turnaround."""
    findings: list[str] = []
    citations: list[str] = []
    ml_predictions: dict[str, Any] = {}
    risk = "low"

    wip_res = by_tool.get("ems_get_wip_bundles")
    delayed_res = by_tool.get("ems_get_delayed_bundles")
    qc_defects_res = by_tool.get("ems_get_qc_defects")

    if wip_res and wip_res.get("ok"):
        bundles = wip_res.get("data") or []
        if target_so:
            scoped = [b for b in bundles if str(b.get("sales_order_no", "")).upper() == target_so]
            bundles = scoped or bundles
        qc_failed = [b for b in bundles if b.get("status") == "qc_failed"]
        awaiting = [b for b in bundles if b.get("status") == "awaiting_intake"]
        citations.append(f"ems:wip_bundles ({len(bundles)} bundles)")
        if qc_failed:
            risk = "high"
            findings.append(f"[EMSVendorRiskAgent] {len(qc_failed)} EMS bundle(s) failed QC.")
        if awaiting:
            findings.append(f"[EMSVendorRiskAgent] {len(awaiting)} bundle(s) awaiting EMS intake from Cutting.")
        if bundles:
            total_pcs = sum(int(b.get("quantity", 50)) for b in bundles)
            ml_t = await _call_ml(
                client,
                "/api/v1/ml/predict/ems-turnaround",
                {
                    "vendor_code": "VND-DEFAULT",
                    "technique": "PRINT",
                    "bundle_qty": max(1, total_pcs),
                    "vendor_daily_capacity": 500,
                    "vendor_reliability_score": 88.0,
                    "days_until_ex_factory": 5,
                },
            )
            if ml_t:
                ml_predictions["ems_turnaround"] = ml_t
                citations.append(f"ml:ems-turnaround ({ml_t['model_version']})")
                findings.append(
                    f"[ML EMS Turnaround] q90={ml_t['turnaround_days_q90']}d "
                    f"(late probability={ml_t['late_return_probability']})."
                )

    if delayed_res and delayed_res.get("ok"):
        delayed = delayed_res.get("data") or []
        if delayed:
            risk = "high"
            citations.append(f"ems:delayed_bundles ({len(delayed)})")
            findings.append(f"[EMSVendorRiskAgent] {len(delayed)} overdue EMS bundle(s) past expected return date.")

    if qc_defects_res and qc_defects_res.get("ok"):
        defects = qc_defects_res.get("data") or []
        if defects:
            risk = "high"
            citations.append(f"ems:qc_defects ({len(defects)})")
            findings.append(f"[EMSVendorRiskAgent] {len(defects)} failed EMS quality inspection(s) recorded.")

    return {"risk": risk, "findings": findings, "citations": citations, "ml_predictions": ml_predictions}


async def run_supervisor(
    *,
    question: str,
    raw_token: str,
    correlation_id: str | None,
) -> dict[str, Any]:
    """AegisSupervisor: Order Book -> CuttingRiskAgent -> RSMSAdvisorAgent -> EMSVendorRiskAgent."""
    target_so = extract_sales_order(question)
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
        ml_predictions: dict[str, Any] = {}
        proposed_action: dict[str, Any] | None = None
        risk_level = "low"

        # 1. Order Book context (filtered to target_so when present)
        ob_res = by_tool.get("core_get_order_book")
        if ob_res and ob_res.get("ok"):
            orders = ob_res.get("data") or []
            if target_so:
                matched = [o for o in orders if str(o.get("sales_order_no", "")).upper() == target_so]
                orders = matched or orders
            citations.append(f"core:order_book ({len(orders)} orders)")
            if orders:
                so_list = ", ".join(o.get("sales_order_no", "?") for o in orders[:5])
                findings.append(f"Order Book scope: {so_list}.")

        # 2. CuttingRiskAgent
        cut_out = await run_cutting_risk_agent(client, by_tool, target_so)
        findings.extend(cut_out["findings"])
        citations.extend(cut_out["citations"])
        ml_predictions.update(cut_out["ml_predictions"])
        if cut_out["proposed_action"]:
            proposed_action = cut_out["proposed_action"]
        if cut_out["risk"] == "high":
            risk_level = "high"

        # 3. RSMSAdvisorAgent
        rsms_out = run_rsms_advisor_agent(by_tool)
        findings.extend(rsms_out["findings"])
        citations.extend(rsms_out["citations"])

        # 4. EMSVendorRiskAgent
        ems_out = await run_ems_vendor_risk_agent(client, by_tool, target_so)
        findings.extend(ems_out["findings"])
        citations.extend(ems_out["citations"])
        ml_predictions.update(ems_out["ml_predictions"])
        if ems_out["risk"] == "high":
            risk_level = "critical" if risk_level == "high" else "high"

        if degraded_services:
            findings.append(
                f"[Degraded Mode] Could not reach {', '.join(degraded_services)}-service; analysis uses available services only."
            )
        if not findings:
            findings.append("No active cutting or embellishment risk flags detected within your permitted scope.")

        conclusion, model_used = await _synthesize_with_ollama(
            client,
            question=question,
            risk_level=risk_level,
            findings=findings,
            citations=citations,
        )

        return {
            "target_sales_order": target_so,
            "agents_invoked": ["CuttingRiskAgent", "RSMSAdvisorAgent", "EMSVendorRiskAgent", "AegisSupervisor"],
            "risk_level": risk_level,
            "tools_used": allowed_names,
            "citations": citations,
            "ml_predictions": ml_predictions,
            "proposed_action": proposed_action,
            "degraded": bool(degraded_services),
            "degraded_services": degraded_services,
            "model_used": model_used,
            "conclusion": conclusion,
        }
