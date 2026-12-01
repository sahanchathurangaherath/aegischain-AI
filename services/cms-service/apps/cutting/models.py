from __future__ import annotations

from decimal import Decimal

from django.db import models

from aegis_common.events import OutboxEventBase
from aegis_common.models import TenantBranchScopedModel


class OrderBookCMSView(models.Model):
    """
    Read-only unmanaged model backed by `core.v_order_book_cms_v1` (security_invoker = true).
    CMS never writes to `core` and never sees commercial `unit_fob_usd` margins.
    """

    id = models.UUIDField(primary_key=True)
    tenant_id = models.UUIDField()
    branch_id = models.UUIDField()
    sales_order_no = models.CharField(max_length=64)
    po_number = models.CharField(max_length=64)
    buyer_name = models.CharField(max_length=150)
    style_code = models.CharField(max_length=64)
    color_name = models.CharField(max_length=64)
    fabric_code = models.CharField(max_length=64)
    size_matrix = models.JSONField()
    total_qty = models.PositiveIntegerField()
    ex_factory_date = models.DateField()

    class Meta:
        managed = False
        db_table = '"core"."v_order_book_cms_v1"'


class FabricRoll(TenantBranchScopedModel):
    """Fabric roll master in schema `cms` (Decimal lengths in metres, width in mm)."""

    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        RESERVED = "reserved", "Reserved"
        ISSUED = "issued", "Issued"
        DEPLETED = "depleted", "Depleted"

    roll_code = models.CharField(max_length=64, db_index=True)
    fabric_code = models.CharField(max_length=64, db_index=True)
    shade_group = models.CharField(max_length=32, default="A")
    cuttable_width_mm = models.PositiveIntegerField(default=1500)
    available_length_m = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.AVAILABLE)

    class Meta:
        db_table = "fabric_rolls"
        unique_together = [("tenant_id", "roll_code")]
        ordering = ["roll_code"]


class CutOrder(TenantBranchScopedModel):
    """Cutting Order linked by UUID to `core.v_order_book_cms_v1` (no cross-schema FK)."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved"
        SPREADING = "spreading", "Spreading"
        COMPLETED = "completed", "Completed"

    cut_order_no = models.CharField(max_length=64, db_index=True)
    order_book_id = models.UUIDField(db_index=True)
    sales_order_no = models.CharField(max_length=64, db_index=True)
    style_code = models.CharField(max_length=64)
    fabric_code = models.CharField(max_length=64)
    planned_qty = models.PositiveIntegerField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)

    class Meta:
        db_table = "cut_orders"
        unique_together = [("tenant_id", "cut_order_no")]
        ordering = ["-created_at"]


class LayQCInspection(TenantBranchScopedModel):
    """Lay QC gate — a FAILED inspection emits `cms.lay_qc.failed.v1` to RabbitMQ / AI Worker."""

    class Result(models.TextChoices):
        PASSED = "PASSED", "Passed"
        FAILED = "FAILED", "Failed"

    cut_order = models.ForeignKey(CutOrder, on_delete=models.CASCADE, related_name="lay_qc_logs")
    roll = models.ForeignKey(FabricRoll, on_delete=models.PROTECT, related_name="lay_qc_logs")
    result = models.CharField(max_length=16, choices=Result.choices)
    defect_count = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "lay_qc_inspections"
        ordering = ["-created_at"]


class CutBundle(TenantBranchScopedModel):
    """
    Global Bundle ID minted by CMS. Other modules (EMS, PMS, QMS) reference `bundle_code`
    and never mint their own bundle IDs.
    """

    class Status(models.TextChoices):
        CUT = "cut", "Cut"
        READY_FOR_EMS = "ready_for_ems", "Ready for EMS"
        SENT_TO_EMS = "sent_to_ems", "Sent to EMS"
        RETURNED = "returned", "Returned from EMS"

    bundle_code = models.CharField(max_length=64, db_index=True)
    cut_order = models.ForeignKey(CutOrder, on_delete=models.CASCADE, related_name="bundles")
    size_code = models.CharField(max_length=16)
    quantity = models.PositiveIntegerField()
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.CUT)

    class Meta:
        db_table = "cut_bundles"
        unique_together = [("tenant_id", "bundle_code")]
        ordering = ["bundle_code"]


class CMSOutboxEvent(OutboxEventBase):
    class Meta:
        db_table = "outbox_events"
        ordering = ["created_at"]
