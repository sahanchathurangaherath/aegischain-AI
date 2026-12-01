from __future__ import annotations

import json
import os
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import psycopg
from pydantic import BaseModel, Field

from agents import run_supervisor
from auth import AIPrincipal, require_ai_principal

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


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "healthy", "service": "ai-orchestrator-service"}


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
    principal: AIPrincipal = Depends(require_ai_principal),
    creds: HTTPAuthorizationCredentials = Depends(_raw_bearer),
    x_correlation_id: str | None = Header(default=None),
) -> dict[str, Any]:
    """
    Permission-aware multi-agent supervisor endpoint:
    calls `mcp-gateway-service` with the caller's exact RS256 JWT so RBAC & RLS
    are enforced end-to-end across Core, CMS, and EMS.
    """
    if not principal.is_super_admin and "ai.assistant.ask" not in principal.permissions:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "PERMISSION_DENIED", "required_permission": "ai.assistant.ask"},
        )

    synthesis = await run_supervisor(
        question=req.question,
        raw_token=creds.credentials,
        correlation_id=x_correlation_id,
    )

    deliberation_id: str | None = None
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
                            "aegis-supervisor-v1",
                        ),
                    )
                    row = await cur.fetchone()
                    deliberation_id = str(row[0]) if row else None

    return {
        "deliberation_id": deliberation_id,
        "department": principal.department_code,
        **synthesis,
    }
