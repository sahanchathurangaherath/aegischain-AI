from __future__ import annotations

import json
import os
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import psycopg
from pydantic import BaseModel, Field

from agents import run_supervisor as run_legacy_supervisor
from auth import AIPrincipal, require_ai_principal
from graph import run_cms_rms_supervisor

USE_CMS_RMS_GRAPH = os.getenv("USE_CMS_RMS_GRAPH", "1") == "1"

_ASK_REQUESTS_TOTAL = 0

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://ai_usr:ai_usr_dev_pass@pgbouncer:6432/aegis_db",
)

_raw_bearer = HTTPBearer(auto_error=True)

app = FastAPI(
    title="AegisChain — AI Orchestrator Service",
    version="1.0.0",
    openapi_url="/api/v1/ai/openapi.json",
    docs_url="/api/v1/ai/docs",
)


class AskRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=1000)


class ApprovalDecisionRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    decision_notes: str = Field(default="", max_length=1000)
    current_resource_version: int | None = None


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "healthy", "service": "ai-orchestrator-service"}


@app.get("/metrics")
async def metrics() -> Response:
    body = f"# TYPE aegis_ai_ask_requests_total counter\naegis_ai_ask_requests_total {_ASK_REQUESTS_TOTAL}\n"
    return Response(content=body, media_type="text/plain")


@app.get("/api/v1/ai/assessments")
async def list_assessments(
    principal: AIPrincipal = Depends(require_ai_principal),
) -> list[dict[str, Any]]:
    """Return tenant-scoped System 1 reflex assessments from `ai.assessments` (RLS enforced)."""
    if not principal.tenant_id:
        return []

    async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
        async with conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT set_config('app.tenant_id', %s, true)", (principal.tenant_id,))
                await cur.execute(
                    """
                    SELECT id, event_id, agent_name, risk_level, escalated, findings, recommendations, created_at
                    FROM ai.assessments
                    ORDER BY created_at DESC
                    LIMIT 50
                    """
                )
                rows = await cur.fetchall()

    return [
        {
            "id": str(r[0]),
            "event_id": str(r[1]),
            "agent_name": r[2],
            "risk_level": r[3],
            "escalated": r[4],
            "findings": r[5],
            "recommendations": r[6],
            "created_at": r[7].isoformat(),
        }
        for r in rows
    ]


@app.post("/api/v1/ai/ask")
async def ask_assistant(
    req: AskRequest,
    response: Response,
    principal: AIPrincipal = Depends(require_ai_principal),
    creds: HTTPAuthorizationCredentials = Depends(_raw_bearer),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    global _ASK_REQUESTS_TOTAL
    _ASK_REQUESTS_TOTAL += 1
    if x_correlation_id:
        response.headers["X-Correlation-ID"] = x_correlation_id
    """
    Permission-aware multi-agent supervisor endpoint:
    calls `mcp-gateway-service` + `ml-inference-service`, saves deliberations,
    and creates a Human-in-the-Loop draft `ai.approval_requests` row when high risk is detected.
    """
    if not principal.is_super_admin and "ai.assistant.ask" not in principal.permissions:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "PERMISSION_DENIED", "required_permission": "ai.assistant.ask"},
        )

    runner = run_cms_rms_supervisor if USE_CMS_RMS_GRAPH else run_legacy_supervisor
    synthesis = await runner(
        question=req.question,
        raw_token=creds.credentials,
        correlation_id=x_correlation_id,
    )

    deliberation_id: str | None = None
    approval_request_id: str | None = None
    if principal.tenant_id:
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute("SELECT set_config('app.tenant_id', %s, true)", (principal.tenant_id,))
                    await cur.execute(
                        """
                        INSERT INTO ai.deliberations (
                            tenant_id, branch_id, user_id, question, conclusion, citations, model_name
                        )
                        VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)
                        RETURNING id
                        """,
                        (
                            principal.tenant_id,
                            principal.branch_id,
                            principal.user_id,
                            req.question,
                            synthesis["conclusion"],
                            json.dumps(synthesis["citations"]),
                            synthesis.get("model_name", "aegis-supervisor-deterministic-v3"),
                        ),
                    )
                    row = await cur.fetchone()
                    deliberation_id = str(row[0]) if row else None

                    usage = synthesis.get("token_usage") or {}
                    if usage.get("input_tokens") or usage.get("output_tokens"):
                        await cur.execute(
                            """
                            INSERT INTO ai.llm_usage_ledger (
                                tenant_id, branch_id, user_id, model_name, input_tokens, output_tokens, correlation_id
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s)
                            """,
                            (
                                principal.tenant_id,
                                principal.branch_id,
                                principal.user_id,
                                synthesis.get("model_name", "unknown"),
                                int(usage.get("input_tokens") or 0),
                                int(usage.get("output_tokens") or 0),
                                x_correlation_id,
                            ),
                        )

                    proposed = synthesis.get("proposed_action")
                    if proposed and deliberation_id:
                        agents_used = synthesis.get("agents_invoked") or ["aegis_supervisor"]
                        await cur.execute(
                            """
                            INSERT INTO ai.approval_requests (
                                tenant_id, branch_id, deliberation_id, target_service, proposed_action,
                                status, agent_name, severity, target_resource_id, target_resource_version,
                                required_approver_role
                            )
                            VALUES (%s, %s, %s, %s, %s::jsonb, 'pending', %s, %s, %s, %s, %s)
                            RETURNING id
                            """,
                            (
                                principal.tenant_id,
                                principal.branch_id,
                                deliberation_id,
                                proposed.get("target_service", "cms"),
                                json.dumps(proposed),
                                agents_used[0],
                                str(synthesis.get("risk_level", "medium")).upper(),
                                proposed.get("target_resource_id") or None,
                                proposed.get("target_resource_version"),
                                proposed.get("required_approver_role", "cutting_supervisor"),
                            ),
                        )
                        arow = await cur.fetchone()
                        approval_request_id = str(arow[0]) if arow else None

    return {
        "deliberation_id": deliberation_id,
        "approval_request_id": approval_request_id,
        "department": principal.department_code,
        **synthesis,
    }


@app.get("/api/v1/ai/approvals")
async def list_approvals(
    principal: AIPrincipal = Depends(require_ai_principal),
) -> list[dict[str, Any]]:
    """List tenant-scoped Human-in-the-Loop AI draft actions (RLS enforced)."""
    if not principal.tenant_id:
        return []

    async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
        async with conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT set_config('app.tenant_id', %s, true)", (principal.tenant_id,))
                await cur.execute(
                    """
                    SELECT id, deliberation_id, target_service, proposed_action, status, decided_by, decided_at, created_at
                    FROM ai.approval_requests
                    ORDER BY created_at DESC
                    LIMIT 50
                    """
                )
                rows = await cur.fetchall()

    return [
        {
            "id": str(r[0]),
            "deliberation_id": str(r[1]) if r[1] else None,
            "target_service": r[2],
            "proposed_action": r[3],
            "status": r[4],
            "decided_by": str(r[5]) if r[5] else None,
            "decided_at": r[6].isoformat() if r[6] else None,
            "created_at": r[7].isoformat(),
        }
        for r in rows
    ]


@app.post("/api/v1/ai/approvals/{approval_id}/decide")
async def decide_approval(
    approval_id: str,
    req: ApprovalDecisionRequest,
    principal: AIPrincipal = Depends(require_ai_principal),
) -> dict[str, Any]:
    """Approve or reject an AI-drafted action (requires `ai.approval.decide` permission)."""
    if not principal.is_super_admin and "ai.approval.decide" not in principal.permissions:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "PERMISSION_DENIED", "required_permission": "ai.approval.decide"},
        )
    if not principal.tenant_id:
        raise HTTPException(status_code=400, detail="Tenant context required.")

    async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
        async with conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT set_config('app.tenant_id', %s, true)", (principal.tenant_id,))
                await cur.execute(
                    """
                    SELECT target_resource_version
                    FROM ai.approval_requests
                    WHERE id = %s AND status = 'pending'
                    FOR UPDATE
                    """,
                    (approval_id,),
                )
                existing = await cur.fetchone()
                if not existing:
                    raise HTTPException(
                        status_code=404, detail="Pending approval request not found for your tenant."
                    )

                expected_version = existing[0]
                if (
                    req.decision == "approved"
                    and expected_version is not None
                    and req.current_resource_version is not None
                    and int(expected_version) != int(req.current_resource_version)
                ):
                    await cur.execute(
                        """
                        UPDATE ai.approval_requests
                        SET status = 'stale', decided_by = %s, decided_at = NOW(), decision_notes = %s
                        WHERE id = %s
                        """,
                        (
                            principal.user_id,
                            f"Stale state: expected version {expected_version}, live version {req.current_resource_version}.",
                            approval_id,
                        ),
                    )
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={
                            "code": "APPROVAL_STALE",
                            "expected_version": expected_version,
                            "current_resource_version": req.current_resource_version,
                            "message": "ERP record changed since AI suggestion was created. Re-run analysis.",
                        },
                    )

                await cur.execute(
                    """
                    UPDATE ai.approval_requests
                    SET status = %s, decided_by = %s, decided_at = NOW(), decision_notes = %s
                    WHERE id = %s AND status = 'pending'
                    RETURNING id, target_service, proposed_action, status, decided_by, decided_at, decision_notes
                    """,
                    (req.decision, principal.user_id, req.decision_notes, approval_id),
                )
                row = await cur.fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Pending approval request not found for your tenant.")

    return {
        "id": str(row[0]),
        "target_service": row[1],
        "proposed_action": row[2],
        "status": row[3],
        "decided_by": str(row[4]),
        "decided_at": row[5].isoformat(),
        "decision_notes": row[6],
    }
