from __future__ import annotations

from decimal import Decimal
import json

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


class RollInspection(TenantBranchScopedModel):
    """4-point fabric roll inspection log prior to spreading."""

    class Result(models.TextChoices):
        PASSED = "PASSED", "Passed"
        FAILED = "FAILED", "Failed"

    roll = models.ForeignKey(FabricRoll, on_delete=models.CASCADE, related_name="inspections")
    actual_width_mm = models.PositiveIntegerField(default=1500)
    defect_points = models.PositiveIntegerField(default=0)
    shade_verified = models.BooleanField(default=True)
    result = models.CharField(max_length=16, choices=Result.choices, default=Result.PASSED)
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "roll_inspections"
        ordering = ["-created_at"]


class RollLedger(TenantBranchScopedModel):
    """Append-only immutable fabric roll ledger (Decimal math, zero in-place deletes)."""

    class EntryType(models.TextChoices):
        RECEIPT = "RECEIPT", "Initial Roll Receipt"
        ISSUE = "ISSUE", "Atomic Issue to Cut Order"
        ADJUSTMENT = "ADJUSTMENT", "Inventory Adjustment"

    roll = models.ForeignKey(FabricRoll, on_delete=models.PROTECT, related_name="ledger_entries")
    entry_type = models.CharField(max_length=16, choices=EntryType.choices)
    delta_length_m = models.DecimalField(max_digits=10, decimal_places=2)
    balance_after_m = models.DecimalField(max_digits=10, decimal_places=2)
    reference_no = models.CharField(max_length=64, blank=True, default="")
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "roll_ledger"
        ordering = ["-created_at"]

    def delete(self, *args, **kwargs):  # type: ignore[override]
        raise ValueError("RollLedger entries are immutable and cannot be deleted.")


class Marker(TenantBranchScopedModel):
    """CAD marker library with size ratios and efficiency % for RSMS & Cut Planning."""

    marker_code = models.CharField(max_length=64, db_index=True)
    style_code = models.CharField(max_length=64, db_index=True)
    fabric_code = models.CharField(max_length=64, db_index=True)
    size_ratios = models.JSONField(default=dict)
    efficiency_pct = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("85.00"))
    marker_length_m = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("6.50"))
    marker_width_mm = models.PositiveIntegerField(default=1480)

    class Meta:
        db_table = "markers"
        unique_together = [("tenant_id", "marker_code")]
        ordering = ["marker_code"]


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
    marker = models.ForeignKey(Marker, on_delete=models.SET_NULL, null=True, blank=True, related_name="cut_orders")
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
    Global Bundle ID minted by CMS with auto-generated QR & barcode payloads.
    Other modules (EMS, PMS, QMS) reference `bundle_code` and never mint their own bundle IDs.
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
    barcode_value = models.CharField(max_length=96, blank=True, default="")
    qr_payload = models.TextField(blank=True, default="")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.CUT)

    class Meta:
        db_table = "cut_bundles"
        unique_together = [("tenant_id", "bundle_code")]
        ordering = ["bundle_code"]

    def save(self, *args, **kwargs) -> None:
        if not self.barcode_value:
            self.barcode_value = f"AEGIS-{self.bundle_code}"
        if not self.qr_payload:
            self.qr_payload = json.dumps(
                {
                    "bundle_code": self.bundle_code,
                    "cut_order_no": self.cut_order.cut_order_no,
                    "sales_order_no": self.cut_order.sales_order_no,
                    "size_code": self.size_code,
                    "quantity": self.quantity,
                },
                sort_keys=True,
            )
        super().save(*args, **kwargs)


class CutPanelQC(TenantBranchScopedModel):
    """Post-cutting panel QC inspection; failed panels automatically trigger RecutRequest tracking."""

    class Result(models.TextChoices):
        PASSED = "PASSED", "Passed"
        FAILED = "FAILED", "Failed"

    cut_order = models.ForeignKey(CutOrder, on_delete=models.CASCADE, related_name="panel_qc_logs")
    bundle = models.ForeignKey(CutBundle, on_delete=models.SET_NULL, null=True, blank=True, related_name="panel_qc_logs")
    size_code = models.CharField(max_length=16, default="M")
    panels_inspected = models.PositiveIntegerField(default=0)
    defect_panels = models.PositiveIntegerField(default=0)
    defect_reason = models.CharField(max_length=120, blank=True, default="")
    result = models.CharField(max_length=16, choices=Result.choices, default=Result.PASSED)

    class Meta:
        db_table = "cut_panel_qc"
        ordering = ["-created_at"]


class RecutRequest(TenantBranchScopedModel):
    """Defect-linked recut tracker spawned from CutPanelQC failures or manual supervisor entries."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        IN_PROGRESS = "in_progress", "In Progress"
        COMPLETED = "completed", "Completed"

    cut_order = models.ForeignKey(CutOrder, on_delete=models.CASCADE, related_name="recut_requests")
    panel_qc = models.ForeignKey(
        CutPanelQC, on_delete=models.SET_NULL, null=True, blank=True, related_name="recut_requests"
    )
    size_code = models.CharField(max_length=16)
    qty_to_recut = models.PositiveIntegerField()
    reason = models.CharField(max_length=255, blank=True, default="")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.OPEN)

    class Meta:
        db_table = "recut_requests"
        ordering = ["-created_at"]


class CMSOutboxEvent(OutboxEventBase):
    class Meta:
        db_table = "outbox_events"
        ordering = ["created_at"]
