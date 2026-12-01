from __future__ import annotations

import json
import os
import time

import django
import pika
import structlog

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from aegis_common.rbac import rls_scope
from apps.embellishment.models import SupplierWIPBundle

logger = structlog.get_logger("ems-worker")
RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://aegis_mq:change_me_rabbitmq_pass@rabbitmq:5672/")


def on_message(ch, method, _properties, body: bytes) -> None:
    try:
        envelope = json.loads(body.decode("utf-8"))
        event_type = envelope.get("event_type", "")
        tenant_id = envelope.get("tenant_id")
        branch_id = envelope.get("branch_id")
        payload = envelope.get("payload") or {}

        if event_type == "cms.bundle.ready_for_ems.v1" and tenant_id and branch_id:
            with rls_scope(tenant_id=str(tenant_id), branch_id=str(branch_id)):
                SupplierWIPBundle.objects.get_or_create(
                    tenant_id=tenant_id,
                    bundle_code=payload["bundle_code"],
                    defaults={
                        "branch_id": branch_id,
                        "cut_order_no": payload.get("cut_order_no", ""),
                        "sales_order_no": payload.get("sales_order_no", ""),
                        "style_code": payload.get("style_code", ""),
                        "size_code": payload.get("size_code", ""),
                        "quantity": int(payload.get("quantity", 0)),
                        "status": SupplierWIPBundle.Status.AWAITING_INTAKE,
                    },
                )
            logger.info("ems_bundle_intake_created", bundle_code=payload.get("bundle_code"), tenant_id=tenant_id)
        ch.basic_ack(delivery_tag=method.delivery_tag)
    except Exception as exc:
        logger.error("ems_worker_failed", error=str(exc))
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)


def main() -> None:
    while True:
        try:
            connection = pika.BlockingConnection(pika.URLParameters(RABBITMQ_URL))
            channel = connection.channel()
            channel.basic_qos(prefetch_count=10)
            channel.basic_consume(queue="ems.events.q", on_message_callback=on_message)
            logger.info("ems_worker_started", queue="ems.events.q")
            channel.start_consuming()
        except Exception as exc:
            logger.warning("ems_worker_reconnecting", error=str(exc))
            time.sleep(3)


if __name__ == "__main__":
    main()
