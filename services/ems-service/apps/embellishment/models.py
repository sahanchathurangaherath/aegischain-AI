from __future__ import annotations

from django.db import models

from aegis_common.events import OutboxEventBase
from aegis_common.models import TenantBranchScopedModel


class OrderBookEMSView(models.Model):
    """Read-only unmanaged model backed by `core.v_order_book_ems_v1` (security_invoker = true)."""

    id = models.UUIDField(primary_key=True)
    tenant_id = models.UUIDField()
    branch_id = models.UUIDField()
    sales_order_no = models.CharField(max_length=64)
    po_number = models.CharField(max_length=64)
    buyer_name = models.CharField(max_length=150)
    style_code = models.CharField(max_length=64)
    color_name = models.CharField(max_length=64)
    total_qty = models.PositiveIntegerField()
    has_graphic = models.BooleanField()
    ex_factory_date = models.DateField()

    class Meta:
        managed = False
        db_table = '"core"."v_order_book_ems_v1"'


class EMSVendor(TenantBranchScopedModel):
    """Embellishment vendor master (capacity, technique, reliability)."""

    class Technique(models.TextChoices):
        PRINT = "PRINT", "Screen / Digital Print"
        EMBROIDERY = "EMBROIDERY", "Embroidery"
        WASH = "WASH", "Garment Wash"
        HEAT_TRANSFER = "HEAT_TRANSFER", "Heat Transfer"

    vendor_code = models.CharField(max_length=64, db_index=True)
    name = models.CharField(max_length=150)
    technique = models.CharField(max_length=24, choices=Technique.choices, default=Technique.PRINT)
    daily_capacity_pcs = models.PositiveIntegerField(default=1000)
    avg_lead_days = models.PositiveIntegerField(default=3)
    reliability_score = models.FloatField(default=95.0)

    class Meta:
        db_table = "ems_vendors"
        unique_together = [("tenant_id", "vendor_code")]
        ordering = ["vendor_code"]


class EMSDevelopment(TenantBranchScopedModel):
    """Embellishment development & approval record linked to Order Book UUID."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Submitted"
        APPROVED = "approved", "Approved"

    dev_code = models.CharField(max_length=64, db_index=True)
    order_book_id = models.UUIDField(db_index=True)
    sales_order_no = models.CharField(max_length=64, db_index=True)
    style_code = models.CharField(max_length=64)
    technique = models.CharField(max_length=24, choices=EMSVendor.Technique.choices, default=EMSVendor.Technique.PRINT)
    artwork_s3_key = models.CharField(max_length=255, blank=True, default="")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)

    class Meta:
        db_table = "ems_developments"
        unique_together = [("tenant_id", "dev_code")]
        ordering = ["-created_at"]


class SupplierWIPBundle(TenantBranchScopedModel):
    """
    Tracks a CMS Global Bundle inside Embellishment WIP.
    Auto-created when `ems-worker` consumes `cms.bundle.ready_for_ems.v1` from RabbitMQ.
    """

    class Status(models.TextChoices):
        AWAITING_INTAKE = "awaiting_intake", "Awaiting EMS Intake"
        IN_VENDOR_WIP = "in_vendor_wip", "In Vendor WIP"
        QC_PASSED = "qc_passed", "QC Passed"
        QC_FAILED = "qc_failed", "QC Failed"
        RETURNED = "returned_to_cms", "Returned to CMS/Sewing"

    bundle_code = models.CharField(max_length=64, db_index=True)
    cut_order_no = models.CharField(max_length=64, blank=True, default="")
    sales_order_no = models.CharField(max_length=64, db_index=True)
    style_code = models.CharField(max_length=64, blank=True, default="")
    size_code = models.CharField(max_length=16, blank=True, default="")
    quantity = models.PositiveIntegerField(default=0)
    vendor = models.ForeignKey(EMSVendor, on_delete=models.SET_NULL, null=True, blank=True, related_name="wip_bundles")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.AWAITING_INTAKE)

    class Meta:
        db_table = "supplier_wip_bundles"
        unique_together = [("tenant_id", "bundle_code")]
        ordering = ["-created_at"]


class EMSMobileScan(TenantBranchScopedModel):
    """Idempotent shop-floor scan log (`Idempotency-Key` prevents duplicate posts on Wi-Fi retry)."""

    class ScanType(models.TextChoices):
        SEND_TO_VENDOR = "SEND_TO_VENDOR", "Send to Vendor"
        RECEIVE_GRN = "RECEIVE_GRN", "Receive GRN"
        QC_PASS = "QC_PASS", "EMS QC Pass"
        QC_FAIL = "QC_FAIL", "EMS QC Fail"

    idempotency_key = models.CharField(max_length=128, db_index=True)
    bundle = models.ForeignKey(SupplierWIPBundle, on_delete=models.CASCADE, related_name="scans")
    scan_type = models.CharField(max_length=24, choices=ScanType.choices)
    qty_scanned = models.PositiveIntegerField()
    defect_qty = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "ems_mobile_scans"
        unique_together = [("tenant_id", "idempotency_key")]
        ordering = ["-created_at"]


class EMSOutboxEvent(OutboxEventBase):
    class Meta:
        db_table = "outbox_events"
        ordering = ["created_at"]
