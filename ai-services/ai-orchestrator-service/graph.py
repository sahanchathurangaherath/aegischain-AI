from __future__ import annotations

import asyncio
import os
import re
from typing import Any, TypedDict

import httpx

from llm_gateway import synthesize_executive_brief
from schemas import (
    AgentSuggestion,
    EvidenceCitation,
    ProposedERPAction,
    SupervisorSynthesis,
)

try:
    from langgraph.graph import END, START, StateGraph

    HAS_LANGGRAPH = True
except ImportError:  # Graceful fallback in minimal offline CI environments
    HAS_LANGGRAPH = False

MCP_GATEWAY_URL = os.getenv("MCP_GATEWAY_URL", "http://mcp-gateway:8004")
_SO_PATTERN = re.compile(r"\bSO-\d{4}-\d+\b", re.IGNORECASE)
_SEVERITY_RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}


def extract_sales_order(question: str) -> str | None:
    match = _SO_PATTERN.search(question or "")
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
        resp = await client.post(
            f"{MCP_GATEWAY_URL}/tools/{tool_name}",
            headers=headers,
            json=arguments or {},
            timeout=5.0,
        )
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


class AegisGraphState(TypedDict, total=False):
    question: str
    raw_token: str
    correlation_id: str | None
    target_so: str | None
    routes: list[str]
    suggestions: list[dict[str, Any]]
    synthesis: dict[str, Any]


def route_intent(state: AegisGraphState) -> dict[str, Any]:
    """Deterministic intent router — avoids wasting an LLM call just to pick specialists."""
    q = (state.get("question") or "").lower()
    target_so = extract_sales_order(state.get("question") or "")
    routes: list[str] = []

    if any(k in q for k in ("leak", "reconcil", "theft", "shrink", "scrap", "end-bit", "bundle", "missing", "audit")):
        routes.append("fabric_reconciliation")
    if any(k in q for k in ("roll", "rsms", "lay", "variance", "reopt", "marker", "sequence", "cost", "save")):
        routes.append("rsms_planning")
    if any(k in q for k in ("qc", "quality", "recut", "defect", "shade", "fail", "hold")):
        routes.append("cutting_quality")

    # General risk / executive questions run all 3 CMS + RMS specialists in parallel
    if not routes:
        routes = ["fabric_reconciliation", "rsms_planning", "cutting_quality"]

    return {"target_so": target_so, "routes": routes, "suggestions": []}


async def run_fabric_reconciliation_agent(
    client: httpx.AsyncClient,
    *,
    raw_token: str,
    correlation_id: str | None,
    target_so: str | None,
) -> AgentSuggestion:
    """FabricReconciliationAgent: audits Issued vs Expected vs End-Bits vs Scrap and Cut-to-Bundle pieces."""
    args = {"sales_order_no": target_so} if target_so else {}
    fab_res, bnd_res, scrap_res = await asyncio.gather(
        _call_mcp_tool(client, "cms_get_fabric_reconciliation", raw_token, correlation_id, args),
        _call_mcp_tool(client, "cms_get_cut_to_bundle_audit", raw_token, correlation_id, args),
        _call_mcp_tool(client, "cms_get_scrap_anomalies", raw_token, correlation_id, {"days": 30}),
    )

    degraded = any(r.get("degraded") for r in (fab_res, bnd_res, scrap_res))
    findings: list[str] = []
    metrics: dict[str, str] = {}
    citations: list[EvidenceCitation] = []
    severity = "LOW"
    proposed: ProposedERPAction | None = None

    # 1. Fabric reconciliation math (already computed in Decimal by cms-service)
    fab_rows = (fab_res.get("data") or []) if fab_res.get("ok") else []
    flagged_fab = [r for r in fab_rows if r.get("exceeds_threshold")]
    if flagged_fab:
        top = flagged_fab[0]
        severity = "CRITICAL" if abs(float(top.get("unaccounted_pct", 0))) >= 5.0 else "HIGH"
        metrics["unaccounted_m"] = str(top.get("unaccounted_m", "0.0000"))
        metrics["unaccounted_pct"] = f"{top.get('unaccounted_pct', '0.00')}%"
        findings.append(
            f"Fabric leakage alert on {top['cut_order_no']} ({top['sales_order_no']}): "
            f"{top['unaccounted_m']}m ({top['unaccounted_pct']}%) unaccounted "
            f"[Issued {top['issued_m']}m, Expected {top['expected_used_m']}m, "
            f"Returned {top['returned_end_bit_m']}m, Scrap {top['scrap_m']}m]."
        )
        citations.append(
            EvidenceCitation(
                source="cms:fabric_reconciliation",
                reference_id=top["cut_order_no"],
                fact=f"unaccounted={top['unaccounted_m']}m ({top['unaccounted_pct']}%)",
            )
        )
        proposed = ProposedERPAction(
            action_type="HOLD_CUT_ORDER_AUDIT",
            target_resource_id=str(top["cut_order_id"]),
            target_resource_version=top.get("cut_order_version"),
            required_approver_role="cutting_manager",
            reason=f"Unaccounted fabric gap of {top['unaccounted_m']}m ({top['unaccounted_pct']}%) on {top['cut_order_no']}.",
            suggested_payload={"cut_order_no": top["cut_order_no"], "recommended_status": "audit_hold"},
        )

    # 2. Cut-to-bundle piece reconciliation
    bnd_rows = (bnd_res.get("data") or []) if bnd_res.get("ok") else []
    flagged_bnd = [r for r in bnd_rows if r.get("has_discrepancy")]
    if flagged_bnd:
        top_b = flagged_bnd[0]
        if _SEVERITY_RANK[severity] < _SEVERITY_RANK["HIGH"]:
            severity = "HIGH"
        metrics["missing_bundle_pieces"] = str(top_b.get("total_missing_pieces", 0))
        findings.append(
            f"Bundle piece mismatch on {top_b['cut_order_no']}: "
            f"{top_b['total_cut_accepted']} cut accepted vs {top_b['total_bundled']} bundled "
            f"({top_b['total_missing_pieces']} missing pieces; {len(top_b.get('incomplete_bundles', []))} incomplete bundles)."
        )
        citations.append(
            EvidenceCitation(
                source="cms:cut_to_bundle_audit",
                reference_id=top_b["cut_order_no"],
                fact=f"missing_pieces={top_b['total_missing_pieces']}",
            )
        )
        if proposed is None:
            proposed = ProposedERPAction(
                action_type="FLAG_BUNDLE_DISCREPANCY",
                target_resource_id=str(top_b["cut_order_id"]),
                target_resource_version=top_b.get("cut_order_version"),
                required_approver_role="cutting_supervisor",
                reason=f"{top_b['total_missing_pieces']} cut pieces not accounted for in bundles on {top_b['cut_order_no']}.",
                suggested_payload={"cut_order_no": top_b["cut_order_no"]},
            )

    # 3. Suspicious scrap write-offs
    scrap_data = (scrap_res.get("data") or {}) if scrap_res.get("ok") else {}
    scrap_anomalies = scrap_data.get("anomalies") or []
    if scrap_anomalies:
        if _SEVERITY_RANK[severity] < _SEVERITY_RANK["MEDIUM"]:
            severity = "MEDIUM"
        metrics["scrap_anomalies_30d"] = str(len(scrap_anomalies))
        sample = scrap_anomalies[0]
        findings.append(
            f"{len(scrap_anomalies)} suspicious scrap entry(s) in last 30d (e.g., Roll {sample['roll_code']}: "
            f"{sample['scrap_length_m']}m — {sample['reasons'][0]})."
        )
        citations.append(
            EvidenceCitation(
                source="cms:scrap_anomalies",
                reference_id=sample["roll_code"],
                fact=f"scrap={sample['scrap_length_m']}m",
            )
        )

    if not findings and not degraded:
        findings.append("Fabric ledger reconciliation and cut-to-bundle counts are within normal tolerance.")

    return AgentSuggestion(
        agent_name="FabricReconciliationAgent",
        severity=severity,  # type: ignore[arg-type]
        findings=findings,
        metrics=metrics,
        citations=citations,
        proposed_action=proposed,
        degraded=degraded,
    )


async def run_rsms_planning_agent(
    client: httpx.AsyncClient,
    *,
    raw_token: str,
    correlation_id: str | None,
) -> AgentSuggestion:
    """RSMSPlanningAgent: checks roll variances, cost comparisons, and recommends re-optimization."""
    var_res, cost_res, rolls_res = await asyncio.gather(
        _call_mcp_tool(client, "cms_get_variances", raw_token, correlation_id),
        _call_mcp_tool(client, "cms_get_cost_comparisons", raw_token, correlation_id),
        _call_mcp_tool(client, "cms_get_rolls", raw_token, correlation_id),
    )
    degraded = any(r.get("degraded") for r in (var_res, cost_res, rolls_res))
    findings: list[str] = []
    metrics: dict[str, str] = {}
    citations: list[EvidenceCitation] = []
    severity = "LOW"
    proposed: ProposedERPAction | None = None

    variances = (var_res.get("data") or []) if var_res.get("ok") else []
    high_var = [v for v in variances if abs(float(v.get("variance_percent", 0))) >= 3.0]
    if high_var:
        top_v = high_var[0]
        severity = "HIGH"
        metrics["max_roll_variance_pct"] = f"{top_v.get('variance_percent')}%"
        findings.append(
            f"{len(high_var)} roll variance record(s) exceed 3% (worst: {top_v.get('variance_percent')}%). "
            "Recommend running RSMS re-optimization preview for remaining unissued lays."
        )
        citations.append(
            EvidenceCitation(
                source="cms:variances",
                reference_id=str(top_v.get("id", "variance")),
                fact=f"variance={top_v.get('variance_percent')}%",
            )
        )
        proposed = ProposedERPAction(
            action_type="APPROVE_REOPTIMIZATION",
            target_resource_id=str(top_v.get("lay_sheet", "")),
            required_approver_role="cutting_planner",
            reason=f"High roll length variance ({top_v.get('variance_percent')}%) detected; review draft re-optimization.",
            suggested_payload={"variance_id": str(top_v.get("id", ""))},
        )

    costs = (cost_res.get("data") or []) if cost_res.get("ok") else []
    if costs:
        latest = costs[0]
        metrics["rsms_saving_pct"] = f"{latest.get('saving_percent', '0.00')}%"
        findings.append(
            f"Latest RSMS cost comparison shows {latest.get('saving_percent')}% saving "
            f"({latest.get('saving_amount')} {latest.get('currency', 'USD')})."
        )
        citations.append(
            EvidenceCitation(
                source="cms:cost_comparisons",
                reference_id=str(latest.get("id", "cost")),
                fact=f"saving={latest.get('saving_percent')}%",
            )
        )

    if not findings and not degraded:
        findings.append("No high-variance roll alerts requiring RSMS re-optimization.")

    return AgentSuggestion(
        agent_name="RSMSPlanningAgent",
        severity=severity,  # type: ignore[arg-type]
        findings=findings,
        metrics=metrics,
        citations=citations,
        proposed_action=proposed,
        degraded=degraded,
    )


async def run_cutting_quality_agent(
    client: httpx.AsyncClient,
    *,
    raw_token: str,
    correlation_id: str | None,
) -> AgentSuggestion:
    """CuttingQualityAgent: triages Lay QC holds, Panel QC failures, and matches shade/shrinkage rolls for recuts."""
    lay_qc_res, panel_qc_res, recuts_res = await asyncio.gather(
        _call_mcp_tool(client, "cms_get_lay_qc", raw_token, correlation_id),
        _call_mcp_tool(client, "cms_get_panel_qc", raw_token, correlation_id),
        _call_mcp_tool(client, "cms_get_recuts", raw_token, correlation_id),
    )
    degraded = any(r.get("degraded") for r in (lay_qc_res, panel_qc_res, recuts_res))
    findings: list[str] = []
    metrics: dict[str, str] = {}
    citations: list[EvidenceCitation] = []
    severity = "LOW"
    proposed: ProposedERPAction | None = None

    lay_qc_rows = (lay_qc_res.get("data") or []) if lay_qc_res.get("ok") else []
    failed_lay_qc = [q for q in lay_qc_rows if q.get("result") == "FAILED"]
    if failed_lay_qc:
        severity = "HIGH"
        metrics["failed_lay_qc"] = str(len(failed_lay_qc))
        findings.append(f"{len(failed_lay_qc)} FAILED First-Lay QC inspection(s) holding cutting execution.")
        citations.append(
            EvidenceCitation(
                source="cms:lay_qc",
                reference_id=str(failed_lay_qc[0].get("id", "lay_qc")),
                fact=f"failed_count={len(failed_lay_qc)}",
            )
        )
        proposed = ProposedERPAction(
            action_type="HOLD_LAY_QC_REVIEW",
            target_resource_id=str(failed_lay_qc[0].get("lay_sheet") or failed_lay_qc[0].get("id", "")),
            required_approver_role="cutting_supervisor",
            reason="Failed Lay QC requires supervisor re-spread or authorized QC exception.",
            suggested_payload={"lay_qc_id": str(failed_lay_qc[0].get("id", ""))},
        )

    recuts = (recuts_res.get("data") or []) if recuts_res.get("ok") else []
    open_recuts = [r for r in recuts if r.get("status") in {"open", "raised"}]
    if open_recuts:
        top_r = open_recuts[0]
        if _SEVERITY_RANK[severity] < _SEVERITY_RANK["MEDIUM"]:
            severity = "MEDIUM"
        metrics["open_recuts"] = str(len(open_recuts))
        match_res = await _call_mcp_tool(
            client,
            "cms_get_recut_matching_rolls",
            raw_token,
            correlation_id,
            {"recut_request_id": str(top_r["id"])},
        )
        matching_rolls = ((match_res.get("data") or {}).get("matching_rolls") or []) if match_res.get("ok") else []
        if matching_rolls:
            best = matching_rolls[0]
            findings.append(
                f"{len(open_recuts)} open recut(s); best shade/shrinkage remnant for size {top_r.get('size_code')} "
                f"is Roll {best['roll_code']} ({best['available_length_m']}m available, Shade {best['shade_group']})."
            )
            citations.append(
                EvidenceCitation(
                    source="cms:recut_matching_rolls",
                    reference_id=best["roll_code"],
                    fact=f"available={best['available_length_m']}m shade={best['shade_group']}",
                )
            )
            if proposed is None:
                proposed = ProposedERPAction(
                    action_type="ASSIGN_RECUT_ROLL",
                    target_resource_id=str(top_r["id"]),
                    target_resource_version=(match_res.get("data") or {}).get("recut_version"),
                    required_approver_role="cutting_supervisor",
                    reason=f"Assign matching remnant Roll {best['roll_code']} to RecutRequest {top_r['id']}.",
                    suggested_payload={"recut_request_id": str(top_r["id"]), "roll_id": best["roll_id"]},
                )
        else:
            findings.append(
                f"{len(open_recuts)} open recut(s) with no matching shade/shrinkage remnant roll available."
            )

    if not findings and not degraded:
        findings.append("Lay QC, Panel QC, and Recut queues show no active blockers.")

    return AgentSuggestion(
        agent_name="CuttingQualityAgent",
        severity=severity,  # type: ignore[arg-type]
        findings=findings,
        metrics=metrics,
        citations=citations,
        proposed_action=proposed,
        degraded=degraded,
    )


async def run_specialists_node(state: AegisGraphState) -> dict[str, Any]:
    routes = state.get("routes") or ["fabric_reconciliation"]
    raw_token = state["raw_token"]
    correlation_id = state.get("correlation_id")
    target_so = state.get("target_so")

    async with httpx.AsyncClient() as client:
        tasks = []
        if "fabric_reconciliation" in routes:
            tasks.append(
                run_fabric_reconciliation_agent(
                    client, raw_token=raw_token, correlation_id=correlation_id, target_so=target_so
                )
            )
        if "rsms_planning" in routes:
            tasks.append(run_rsms_planning_agent(client, raw_token=raw_token, correlation_id=correlation_id))
        if "cutting_quality" in routes:
            tasks.append(run_cutting_quality_agent(client, raw_token=raw_token, correlation_id=correlation_id))

        results: list[AgentSuggestion] = await asyncio.gather(*tasks)

    return {"suggestions": [r.model_dump() for r in results]}


async def synthesize_hitl_node(state: AegisGraphState) -> dict[str, Any]:
    suggestions = [AgentSuggestion.model_validate(s) for s in (state.get("suggestions") or [])]
    all_findings: list[str] = []
    all_metrics: dict[str, str] = {}
    all_structured_citations: list[EvidenceCitation] = []
    flat_citations: list[str] = []
    agents_invoked: list[str] = []
    degraded = False
    top_severity = "LOW"
    top_proposal: ProposedERPAction | None = None

    for s in suggestions:
        agents_invoked.append(s.agent_name)
        degraded = degraded or s.degraded
        all_findings.extend(s.findings)
        all_metrics.update(s.metrics)
        all_structured_citations.extend(s.citations)
        for c in s.citations:
            flat_citations.append(f"{c.source}:{c.reference_id} ({c.fact})")
        if _SEVERITY_RANK[s.severity] > _SEVERITY_RANK[top_severity]:
            top_severity = s.severity
            if s.proposed_action is not None:
                top_proposal = s.proposed_action
        elif top_proposal is None and s.proposed_action is not None:
            top_proposal = s.proposed_action

    risk_level = top_severity.lower()
    async with httpx.AsyncClient() as client:
        llm_res = await synthesize_executive_brief(
            client,
            question=state["question"],
            risk_level=risk_level,
            findings=all_findings,
            citations=flat_citations,
            use_pro_tier=(top_severity == "CRITICAL"),
        )

    synthesis = SupervisorSynthesis(
        question=state["question"],
        target_sales_order=state.get("target_so"),
        risk_level=risk_level,  # type: ignore[arg-type]
        degraded=degraded,
        model_name=llm_res.model_name,
        agents_invoked=agents_invoked,
        conclusion=llm_res.text,
        findings=all_findings,
        metrics=all_metrics,
        citations=flat_citations,
        structured_citations=all_structured_citations,
        proposed_action=top_proposal.model_dump() if top_proposal else None,
        token_usage={"input_tokens": llm_res.input_tokens, "output_tokens": llm_res.output_tokens},
    )
    return {"synthesis": synthesis.model_dump()}


def _build_graph():
    if not HAS_LANGGRAPH:
        return None
    builder = StateGraph(AegisGraphState)
    builder.add_node("route_intent", route_intent)
    builder.add_node("run_specialists", run_specialists_node)
    builder.add_node("synthesize_hitl", synthesize_hitl_node)
    builder.add_edge(START, "route_intent")
    builder.add_edge("route_intent", "run_specialists")
    builder.add_edge("run_specialists", "synthesize_hitl")
    builder.add_edge("synthesize_hitl", END)
    return builder.compile()


_COMPILED_GRAPH = _build_graph()


async def run_cms_rms_supervisor(
    *,
    question: str,
    raw_token: str,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    initial_state: AegisGraphState = {
        "question": question,
        "raw_token": raw_token,
        "correlation_id": correlation_id,
    }
    if _COMPILED_GRAPH is not None:
        final_state = await _COMPILED_GRAPH.ainvoke(initial_state, config={"recursion_limit": 6})
        return final_state["synthesis"]

    # Fallback sequential execution if langgraph package is not installed in a minimal env
    s1 = {**initial_state, **route_intent(initial_state)}
    s2 = {**s1, **(await run_specialists_node(s1))}
    s3 = {**s2, **(await synthesize_hitl_node(s2))}
    return s3["synthesis"]
