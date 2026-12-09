from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx

import graph
import llm_gateway


def test_pseudonymizer_redacts_and_restores_buyer_and_email() -> None:
    p = llm_gateway.Pseudonymizer(sensitive_terms=["Acme Global Apparel", "John Silva"])
    raw = "Buyer Acme Global Apparel (john.silva@acme.local) reported a hold raised by John Silva."
    redacted = p.redact(raw)

    assert "Acme Global Apparel" not in redacted
    assert "John Silva" not in redacted
    assert "john.silva@acme.local" not in redacted

    restored = p.restore(redacted)
    assert restored == raw


def test_route_intent_selects_correct_specialists() -> None:
    r_leak = graph.route_intent({"question": "Audit fabric leakage and missing bundles for SO-2026-221"})
    assert r_leak["target_so"] == "SO-2026-221"
    assert r_leak["routes"] == ["fabric_reconciliation"]

    r_rsms = graph.route_intent({"question": "Check roll variance and reopt savings"})
    assert r_rsms["routes"] == ["rsms_planning"]

    r_qc = graph.route_intent({"question": "Why did lay QC fail and what recut shade roll matches?"})
    assert r_qc["routes"] == ["cutting_quality"]

    r_general = graph.route_intent({"question": "Give me today's executive summary for SO-2026-221"})
    assert r_general["routes"] == ["fabric_reconciliation", "rsms_planning", "cutting_quality"]


def test_fabric_reconciliation_agent_proposes_audit_hold_on_leakage(monkeypatch) -> None:
    monkeypatch.setenv("DISABLE_GEMINI", "1")
    monkeypatch.setenv("DISABLE_OLLAMA", "1")

    async def fake_mcp_tool(
        _client: httpx.AsyncClient,
        tool_name: str,
        _raw_token: str,
        _correlation_id: str | None,
        _arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if tool_name == "cms_get_fabric_reconciliation":
            return {
                "ok": True,
                "degraded": False,
                "data": [
                    {
                        "cut_order_id": "11111111-1111-1111-1111-111111111111",
                        "cut_order_no": "CO-REC-1",
                        "cut_order_version": 3,
                        "sales_order_no": "SO-2026-221",
                        "issued_m": "65.0000",
                        "expected_used_m": "50.2540",
                        "returned_end_bit_m": "5.0000",
                        "scrap_m": "2.0000",
                        "unaccounted_m": "7.7460",
                        "unaccounted_pct": "11.92",
                        "exceeds_threshold": True,
                        "anomalies": ["Unaccounted fabric gap of 7.7460m (11.92%) exceeds 1.50% threshold."],
                    }
                ],
            }
        if tool_name == "cms_get_cut_to_bundle_audit":
            return {
                "ok": True,
                "degraded": False,
                "data": [
                    {
                        "cut_order_id": "11111111-1111-1111-1111-111111111111",
                        "cut_order_no": "CO-REC-1",
                        "cut_order_version": 3,
                        "total_cut_accepted": 80,
                        "total_bundled": 68,
                        "total_missing_pieces": 12,
                        "incomplete_bundles": [{"bundle_code": "BND-M-1", "missing_components": ["sleeve"]}],
                        "has_discrepancy": True,
                    }
                ],
            }
        if tool_name == "cms_get_scrap_anomalies":
            return {"ok": True, "degraded": False, "data": {"anomalies": []}}
        return {"ok": True, "degraded": False, "data": []}

    with patch.object(graph, "_call_mcp_tool", side_effect=fake_mcp_tool):
        result = asyncio.run(
            graph.run_cms_rms_supervisor(
                question="Check fabric leakage and missing bundles for SO-2026-221",
                raw_token="fake-jwt",
                correlation_id="corr-1",
            )
        )

    assert result["risk_level"] == "critical"
    assert result["agents_invoked"] == ["FabricReconciliationAgent"]
    assert result["metrics"]["unaccounted_m"] == "7.7460"
    assert result["metrics"]["missing_bundle_pieces"] == "12"
    assert result["proposed_action"]["action_type"] == "HOLD_CUT_ORDER_AUDIT"
    assert result["proposed_action"]["target_resource_version"] == 3
    assert result["proposed_action"]["required_approver_role"] == "cutting_manager"


def test_cutting_quality_agent_suggests_matching_remnant_roll(monkeypatch) -> None:
    monkeypatch.setenv("DISABLE_GEMINI", "1")
    monkeypatch.setenv("DISABLE_OLLAMA", "1")

    async def fake_mcp_tool(
        _client: httpx.AsyncClient,
        tool_name: str,
        _raw_token: str,
        _correlation_id: str | None,
        _arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if tool_name == "cms_get_lay_qc":
            return {"ok": True, "degraded": False, "data": []}
        if tool_name == "cms_get_panel_qc":
            return {"ok": True, "degraded": False, "data": []}
        if tool_name == "cms_get_recuts":
            return {
                "ok": True,
                "degraded": False,
                "data": [{"id": "22222222-2222-2222-2222-222222222222", "status": "open", "size_code": "M"}],
            }
        if tool_name == "cms_get_recut_matching_rolls":
            return {
                "ok": True,
                "degraded": False,
                "data": {
                    "recut_version": 2,
                    "matching_rolls": [
                        {
                            "roll_id": "33333333-3333-3333-3333-333333333333",
                            "roll_code": "R-REMNANT-A",
                            "shade_group": "A",
                            "available_length_m": "6.5000",
                        }
                    ],
                },
            }
        return {"ok": True, "degraded": False, "data": []}

    with patch.object(graph, "_call_mcp_tool", side_effect=fake_mcp_tool):
        result = asyncio.run(
            graph.run_cms_rms_supervisor(
                question="Find a matching recut roll for our open QC defects",
                raw_token="fake-jwt",
            )
        )

    assert result["risk_level"] == "medium"
    assert result["proposed_action"]["action_type"] == "ASSIGN_RECUT_ROLL"
    assert result["proposed_action"]["target_resource_version"] == 2
    assert result["proposed_action"]["suggested_payload"]["roll_id"] == "33333333-3333-3333-3333-333333333333"


def test_llm_gateway_gemini_and_deterministic_fallback(monkeypatch) -> None:
    # 1. Mocked Gemini API response with token usage + PII restore
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("DISABLE_GEMINI", "0")
    monkeypatch.setenv("DISABLE_OLLAMA", "1")

    fake_gemini_resp = httpx.Response(
        200,
        json={
            "candidates": [
                {"content": {"parts": [{"text": "Order for [ENTITY_01] has 7.7460m unaccounted. Awaiting approval."}]}}
            ],
            "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 25},
        },
    )

    async def _run_gemini():
        async with httpx.AsyncClient() as client:
            with patch.object(client, "post", new=AsyncMock(return_value=fake_gemini_resp)):
                return await llm_gateway.synthesize_executive_brief(
                    client,
                    question="Audit Acme Global Apparel leakage",
                    risk_level="high",
                    findings=["7.7460m unaccounted for Acme Global Apparel"],
                    citations=["cms:fabric_reconciliation:CO-REC-1"],
                    sensitive_terms=["Acme Global Apparel"],
                )

    res = asyncio.run(_run_gemini())
    assert res.model_name.startswith("gemini:")
    assert res.input_tokens == 120
    assert res.output_tokens == 25
    assert "Acme Global Apparel" in res.text

    # 2. Deterministic fallback when Gemini & Ollama are disabled
    monkeypatch.setenv("DISABLE_GEMINI", "1")

    async def _run_fallback():
        async with httpx.AsyncClient() as client:
            return await llm_gateway.synthesize_executive_brief(
                client,
                question="Audit leakage",
                risk_level="low",
                findings=["All within tolerance."],
                citations=[],
            )

    fb = asyncio.run(_run_fallback())
    assert fb.model_name == "aegis-supervisor-deterministic-v3"
    assert "All within tolerance." in fb.text
