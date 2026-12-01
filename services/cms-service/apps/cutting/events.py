from __future__ import annotations

import json
import os
from typing import Any

from django.db import transaction
from django.utils import timezone
import pika
import structlog

from aegis_common.rbac import rls_scope
from apps.cutting.models import CMSOutboxEvent

logger = structlog.get_logger("cms-events")
RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://aegis_mq:change_me_rabbitmq_pass@rabbitmq:5672/")


def _publish_to_rabbitmq(event_id: str, event_type: str, tenant_id: str, body: dict[str, Any]) -> None:
    try:
        params = pika.URLParameters(RABBITMQ_URL)
        connection = pika.BlockingConnection(params)
        channel = connection.channel()
        channel.basic_publish(
            exchange="aegis.events",
            routing_key=event_type,
            body=json.dumps(body).encode("utf-8"),
            properties=pika.BasicProperties(
                content_type="application/json",
                delivery_mode=2,
                message_id=event_id,
            ),
        )
        connection.close()
        with rls_scope(tenant_id=tenant_id):
            CMSOutboxEvent.objects.filter(event_id=event_id).update(published_at=timezone.now())
        logger.info("cms_event_published", event_id=event_id, event_type=event_type)
    except Exception as exc:
        logger.warning("cms_event_publish_failed", event_id=event_id, error=str(exc))


def emit_cms_event(
    *,
    event_type: str,
    tenant_id: str,
    branch_id: str | None,
    correlation_id: str,
    payload: dict[str, Any],
) -> CMSOutboxEvent:
    event = CMSOutboxEvent.objects.create(
        event_type=event_type,
        tenant_id=tenant_id,
        branch_id=branch_id,
        correlation_id=correlation_id,
        payload=payload,
    )
    envelope = {
        "event_id": str(event.event_id),
        "event_type": event_type,
        "tenant_id": str(tenant_id),
        "branch_id": str(branch_id) if branch_id else None,
        "correlation_id": correlation_id,
        "payload": payload,
    }
    transaction.on_commit(
        lambda: _publish_to_rabbitmq(str(event.event_id), event_type, str(tenant_id), envelope)
    )
    return event
