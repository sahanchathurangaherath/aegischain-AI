from __future__ import annotations

import asyncio
import json
import os
import uuid

import aio_pika
import psycopg
import structlog

logger = structlog.get_logger("ai-worker")

RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://aegis_mq:change_me_rabbitmq_pass@rabbitmq:5672/")
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://ai_usr:ai_usr_dev_pass@pgbouncer:6432/aegis_db",
)


async def handle_message(message: aio_pika.IncomingMessage) -> None:
    async with message.process(requeue=False):
        body = json.loads(message.body.decode("utf-8"))
        event_id = str(body.get("event_id") or uuid.uuid4())
        event_type = str(body.get("event_type") or message.routing_key or "unknown.event")
        tenant_id = body.get("tenant_id")
        branch_id = body.get("branch_id")
        payload = body.get("payload") or {}

        if not tenant_id:
            logger.warning("skipping_event_missing_tenant", event_id=event_id, event_type=event_type)
            return

        # Tier-1 deterministic threshold gate ($0 LLM cost)
        high_risk_keywords = ("failed", "delayed", "shortage", "low", "leakage", "anomaly", "scrap")
        risk = "high" if any(k in event_type for k in high_risk_keywords) else "low"
        if "variance" in event_type:
            try:
                if abs(float(payload.get("variance_percent", 0))) >= 3.0:
                    risk = "high"
            except (TypeError, ValueError):
                pass
        escalated = risk in {"high", "critical"}

        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant_id),))
                    await cur.execute(
                        """
                        INSERT INTO ai.processed_events (event_id, event_type)
                        VALUES (%s, %s)
                        ON CONFLICT (event_id) DO NOTHING
                        RETURNING event_id
                        """,
                        (event_id, event_type),
                    )
                    if await cur.fetchone() is None:
                        logger.info("duplicate_event_skipped", event_id=event_id)
                        return

                    await cur.execute(
                        """
                        INSERT INTO ai.assessments (
                            tenant_id, branch_id, event_id, agent_name,
                            risk_level, escalated, findings, recommendations
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
                        """,
                        (
                            tenant_id,
                            branch_id,
                            event_id,
                            "system1_reflex",
                            risk,
                            escalated,
                            json.dumps({"event_type": event_type, "payload": payload}),
                            json.dumps(["Review flagged operational event"] if escalated else []),
                        ),
                    )

                    if escalated:
                        proposed = {
                            "action_type": "HOLD_LAY_QC_REVIEW" if "lay_qc" in event_type else "HOLD_CUT_ORDER_AUDIT",
                            "target_service": "cms",
                            "target_resource_id": str(payload.get("lay_sheet_id") or payload.get("cut_order_id") or ""),
                            "required_approver_role": "cutting_supervisor",
                            "reason": f"Tier-1 automated gate flagged event `{event_type}` for human review.",
                            "suggested_payload": payload,
                        }
                        await cur.execute(
                            """
                            INSERT INTO ai.approval_requests (
                                tenant_id, branch_id, target_service, proposed_action,
                                status, agent_name, severity, target_resource_id, required_approver_role
                            )
                            VALUES (%s, %s, 'cms', %s::jsonb, 'pending', 'system1_reflex', 'HIGH', %s, 'cutting_supervisor')
                            """,
                            (
                                tenant_id,
                                branch_id,
                                json.dumps(proposed),
                                proposed["target_resource_id"] or None,
                            ),
                        )
        logger.info("event_assessed", event_id=event_id, event_type=event_type, risk=risk)


async def main() -> None:
    connection = await aio_pika.connect_robust(RABBITMQ_URL)
    channel = await connection.channel()
    await channel.set_qos(prefetch_count=10)
    queue = await channel.get_queue("ai.events.q")
    await queue.consume(handle_message)
    logger.info("ai_worker_started", queue="ai.events.q")
    await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
