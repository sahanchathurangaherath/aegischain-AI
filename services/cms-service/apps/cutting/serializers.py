from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers

from apps.cutting.models import (
    CutBundle,
    CutOrder,
    CutPanelQC,
    FabricRoll,
    LayQCInspection,
    Marker,
    OrderBookCMSView,
    RecutRequest,
    RollInspection,
    RollLedger,
)


class OrderBookCMSSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderBookCMSView
        fields = [
            "id",
            "sales_order_no",
            "po_number",
            "buyer_name",
            "style_code",
            "color_name",
            "fabric_code",
            "size_matrix",
            "total_qty",
            "ex_factory_date",
        ]


class FabricRollSerializer(serializers.ModelSerializer):
    class Meta:
        model = FabricRoll
        fields = [
            "id",
            "roll_code",
            "fabric_code",
            "shade_group",
            "cuttable_width_mm",
            "available_length_m",
            "status",
            "version",
            "created_at",
        ]
        read_only_fields = ["id", "version", "created_at"]


class RollInspectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = RollInspection
        fields = [
            "id",
            "roll",
            "actual_width_mm",
            "defect_points",
            "shade_verified",
            "result",
            "notes",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class RollLedgerSerializer(serializers.ModelSerializer):
    class Meta:
        model = RollLedger
        fields = [
            "id",
            "roll",
            "entry_type",
            "delta_length_m",
            "balance_after_m",
            "reference_no",
            "notes",
            "created_at",
        ]
        read_only_fields = fields


class MarkerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Marker
        fields = [
            "id",
            "marker_code",
            "style_code",
            "fabric_code",
            "size_ratios",
            "efficiency_pct",
            "marker_length_m",
            "marker_width_mm",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class CutOrderSerializer(serializers.ModelSerializer):
    class Meta:
        model = CutOrder
        fields = [
            "id",
            "cut_order_no",
            "order_book_id",
            "sales_order_no",
            "style_code",
            "fabric_code",
            "marker",
            "planned_qty",
            "status",
            "version",
            "created_at",
        ]
        read_only_fields = ["id", "status", "version", "created_at"]


class LayQCInspectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = LayQCInspection
        fields = ["id", "cut_order", "roll", "result", "defect_count", "notes", "created_at"]
        read_only_fields = ["id", "created_at"]


class CutPanelQCSerializer(serializers.ModelSerializer):
    class Meta:
        model = CutPanelQC
        fields = [
            "id",
            "cut_order",
            "bundle",
            "size_code",
            "panels_inspected",
            "defect_panels",
            "defect_reason",
            "result",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class RecutRequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = RecutRequest
        fields = [
            "id",
            "cut_order",
            "panel_qc",
            "size_code",
            "qty_to_recut",
            "reason",
            "status",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class CutBundleSerializer(serializers.ModelSerializer):
    class Meta:
        model = CutBundle
        fields = [
            "id",
            "bundle_code",
            "cut_order",
            "size_code",
            "quantity",
            "barcode_value",
            "qr_payload",
            "status",
            "created_at",
        ]
        read_only_fields = ["id", "barcode_value", "qr_payload", "status", "created_at"]


class RSMSRecommendRequestSerializer(serializers.Serializer):
    fabric_code = serializers.CharField(max_length=64)
    required_length_m = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.10"))
    min_width_mm = serializers.IntegerField(default=1450, min_value=500)
    shade_group = serializers.CharField(max_length=32, required=False, allow_blank=True)


class AtomicRollReserveSerializer(serializers.Serializer):
    roll_ids = serializers.ListField(child=serializers.UUIDField(), min_length=1)
    length_to_issue_m = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.10"))
    cut_order_no = serializers.CharField(max_length=64)
