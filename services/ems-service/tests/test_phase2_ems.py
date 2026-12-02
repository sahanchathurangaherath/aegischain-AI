from __future__ import annotations

from datetime import date, timedelta
import uuid

import pytest

pytestmark = pytest.mark.django_db


def test_template_development_artwork_presign_and_approve(auth_client) -> None:
    tpl = auth_client.post(
        "/api/v1/ems/templates/",
        {
            "template_code": "TPL-EMB-01",
            "name": "Chest Logo 8K Stitches",
            "technique": "EMBROIDERY",
            "standard_lead_days": 4,
            "spec_payload": {"stitches": 8000, "colors": 3},
        },
        format="json",
    )
    assert tpl.status_code == 201

    dev = auth_client.post(
        "/api/v1/ems/developments/",
        {
            "dev_code": "DEV-2026-01",
            "order_book_id": str(uuid.uuid4()),
            "sales_order_no": "SO-2026-221",
            "style_code": "ST-POLO-88",
            "template": tpl.json()["id"],
            "technique": "EMBROIDERY",
        },
        format="json",
    )
    assert dev.status_code == 201
    dev_id = dev.json()["id"]

    presign = auth_client.post(
        f"/api/v1/ems/developments/{dev_id}/artwork-upload-url/",
        {"filename": "chest_logo.pdf"},
        format="json",
    )
    assert presign.status_code == 200
    assert "X-Amz-Signature=" in presign.json()["upload_url"]
    assert presign.json()["artwork_s3_key"].endswith("chest_logo.pdf")

    approved = auth_client.post(f"/api/v1/ems/developments/{dev_id}/approve/", format="json")
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"


def test_vendor_sending_plan_idempotent_scan_grn_qc_and_delay_check(auth_client) -> None:
    v = auth_client.post(
        "/api/v1/ems/vendors/",
        {
            "vendor_code": "VND-PRINT-01",
            "name": "PrintCraft Lanka",
            "technique": "PRINT",
            "daily_capacity_pcs": 500,
            "avg_lead_days": 3,
            "reliability_score": 92.5,
        },
        format="json",
    )
    assert v.status_code == 201
    vendor_id = v.json()["id"]

    # Auto-plan + persisted SendingPlan
    ap = auth_client.post(
        "/api/v1/ems/auto-plan/recommend/",
        {"sales_order_no": "SO-2026-221", "technique": "PRINT", "total_qty": 400, "target_days": 2},
        format="json",
    )
    assert ap.status_code == 200
    assert ap.json()["allocated_qty"] == 400

    sp = auth_client.post(
        "/api/v1/ems/sending-plans/",
        {
            "plan_code": "SP-2026-01",
            "sales_order_no": "SO-2026-221",
            "vendor": vendor_id,
            "technique": "PRINT",
            "allocated_qty": 400,
            "target_send_date": date.today().isoformat(),
            "expected_return_date": (date.today() + timedelta(days=3)).isoformat(),
        },
        format="json",
    )
    assert sp.status_code == 201

    # Overdue WIP bundle referencing CMS Global Bundle ID
    yesterday = (date.today() - timedelta(days=2)).isoformat()
    b = auth_client.post(
        "/api/v1/ems/wip-bundles/",
        {
            "bundle_code": "BND-2026-001",
            "cut_order_no": "CO-2026-88",
            "sales_order_no": "SO-2026-221",
            "style_code": "ST-POLO-88",
            "size_code": "M",
            "quantity": 50,
            "vendor": vendor_id,
            "expected_return_date": yesterday,
        },
        format="json",
    )
    assert b.status_code == 201
    bundle_id = b.json()["id"]

    # Idempotent mobile scan (duplicate Idempotency-Key returns 200 with same ID)
    scan1 = auth_client.post(
        "/api/v1/ems/scans/",
        {"bundle": bundle_id, "scan_type": "SEND_TO_VENDOR", "qty_scanned": 50},
        format="json",
        HTTP_IDEMPOTENCY_KEY="scan-key-001",
    )
    assert scan1.status_code == 201
    scan2 = auth_client.post(
        "/api/v1/ems/scans/",
        {"bundle": bundle_id, "scan_type": "SEND_TO_VENDOR", "qty_scanned": 50},
        format="json",
        HTTP_IDEMPOTENCY_KEY="scan-key-001",
    )
    assert scan2.status_code == 200
    assert scan2.json()["id"] == scan1.json()["id"]

    # Delay check flags overdue bundle and emits ems.wip.delayed.v1
    delays = auth_client.post("/api/v1/ems/wip-bundles/check-delays/", format="json")
    assert delays.status_code == 200
    assert delays.json()["delayed_count"] == 1

    # Receive GRN with shortage auto-calculation
    grn = auth_client.post(
        "/api/v1/ems/grns/",
        {"grn_no": "GRN-2026-01", "bundle": bundle_id, "vendor": vendor_id, "qty_sent": 50, "qty_received": 48},
        format="json",
    )
    assert grn.status_code == 201
    assert grn.json()["qty_shortage"] == 2
    assert grn.json()["reconciled"] is False

    # EMS Quality Inspection updates bundle status
    qc = auth_client.post(
        "/api/v1/ems/qc-inspections/",
        {
            "bundle": bundle_id,
            "grn": grn.json()["id"],
            "inspected_qty": 48,
            "defect_qty": 5,
            "defect_type": "Print registration shift",
            "result": "FAILED",
        },
        format="json",
    )
    assert qc.status_code == 201
    assert auth_client.get(f"/api/v1/ems/wip-bundles/{bundle_id}/").json()["status"] == "qc_failed"
