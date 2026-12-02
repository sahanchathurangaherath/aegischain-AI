from __future__ import annotations

from rest_framework import serializers

from apps.embellishment.models import (
    EmbTemplate,
    EMSDevelopment,
    EMSMobileScan,
    EMSQualityInspection,
    EMSVendor,
    OrderBookEMSView,
    ReceiveGRN,
    SendingPlan,
    SupplierWIPBundle,
)


class OrderBookEMSSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderBookEMSView
        fields = [
            "id",
            "sales_order_no",
            "po_number",
            "buyer_name",
            "style_code",
            "color_name",
            "total_qty",
            "has_graphic",
            "ex_factory_date",
        ]


class EMSVendorSerializer(serializers.ModelSerializer):
    class Meta:
        model = EMSVendor
        fields = [
            "id",
            "vendor_code",
            "name",
            "technique",
            "daily_capacity_pcs",
            "avg_lead_days",
            "reliability_score",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class EmbTemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmbTemplate
        fields = [
            "id",
            "template_code",
            "name",
            "technique",
            "standard_lead_days",
            "spec_payload",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class EMSDevelopmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = EMSDevelopment
        fields = [
            "id",
            "dev_code",
            "order_book_id",
            "sales_order_no",
            "style_code",
            "template",
            "technique",
            "artwork_s3_key",
            "status",
            "created_at",
        ]
        read_only_fields = ["id", "status", "created_at"]


class SendingPlanSerializer(serializers.ModelSerializer):
    class Meta:
        model = SendingPlan
        fields = [
            "id",
            "plan_code",
            "sales_order_no",
            "vendor",
            "technique",
            "allocated_qty",
            "target_send_date",
            "expected_return_date",
            "status",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class SupplierWIPBundleSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupplierWIPBundle
        fields = [
            "id",
            "bundle_code",
            "cut_order_no",
            "sales_order_no",
            "style_code",
            "size_code",
            "quantity",
            "vendor",
            "expected_return_date",
            "status",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class EMSMobileScanSerializer(serializers.ModelSerializer):
    class Meta:
        model = EMSMobileScan
        fields = [
            "id",
            "idempotency_key",
            "bundle",
            "scan_type",
            "qty_scanned",
            "defect_qty",
            "notes",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class ReceiveGRNSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReceiveGRN
        fields = [
            "id",
            "grn_no",
            "bundle",
            "vendor",
            "qty_sent",
            "qty_received",
            "qty_shortage",
            "reconciled",
            "notes",
            "created_at",
        ]
        read_only_fields = ["id", "qty_shortage", "reconciled", "created_at"]


class EMSQualityInspectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = EMSQualityInspection
        fields = [
            "id",
            "bundle",
            "grn",
            "inspected_qty",
            "defect_qty",
            "defect_type",
            "result",
            "notes",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class EMSAutoPlanRequestSerializer(serializers.Serializer):
    sales_order_no = serializers.CharField(max_length=64, default="SO-2026-221")
    technique = serializers.ChoiceField(choices=EMSVendor.Technique.choices, default=EMSVendor.Technique.PRINT)
    total_qty = serializers.IntegerField(min_value=1)
    target_days = serializers.IntegerField(min_value=1, max_value=60, default=4)
