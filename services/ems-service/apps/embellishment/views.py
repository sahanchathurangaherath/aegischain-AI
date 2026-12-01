from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from aegis_common.auth import AegisPrincipal
from aegis_common.rbac import rls_scope
from apps.embellishment.autoplan import compute_ems_autoplan
from apps.embellishment.events import emit_ems_event
from apps.embellishment.models import (
    EMSDevelopment,
    EMSMobileScan,
    EMSVendor,
    OrderBookEMSView,
    SupplierWIPBundle,
)
from apps.embellishment.serializers import (
    EMSAutoPlanRequestSerializer,
    EMSDevelopmentSerializer,
    EMSMobileScanSerializer,
    EMSVendorSerializer,
    OrderBookEMSSerializer,
    SupplierWIPBundleSerializer,
)


class RLSMixin:
    def _run_scoped(self, request: Request, fn):
        p: AegisPrincipal = request.user
        with rls_scope(tenant_id=str(p.tenant_id), branch_id=p.active_branch_id):
            return fn()


class EMSOrderBookViewSet(RLSMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = OrderBookEMSSerializer
    module_code = "ems"
    required_permission = "ems.wip.view"
    queryset = OrderBookEMSView.objects.all()

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(EMSOrderBookViewSet, self).list(request, *args, **kwargs))

    def retrieve(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(EMSOrderBookViewSet, self).retrieve(request, *args, **kwargs))


class EMSVendorViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = EMSVendorSerializer
    module_code = "ems"
    action_permissions = {
        "list": "ems.wip.view",
        "retrieve": "ems.wip.view",
        "create": "ems.autoplan.manage",
        "update": "ems.autoplan.manage",
    }
    queryset = EMSVendor.objects.all()

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(EMSVendorViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(EMSVendorViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: EMSVendorSerializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)


class EMSDevelopmentViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = EMSDevelopmentSerializer
    module_code = "ems"
    action_permissions = {
        "list": "ems.wip.view",
        "retrieve": "ems.wip.view",
        "create": "ems.autoplan.manage",
    }
    queryset = EMSDevelopment.objects.all()

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(EMSDevelopmentViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(EMSDevelopmentViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: EMSDevelopmentSerializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)


class SupplierWIPBundleViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = SupplierWIPBundleSerializer
    module_code = "ems"
    action_permissions = {
        "list": "ems.wip.view",
        "retrieve": "ems.wip.view",
        "create": "ems.bundle.receive",
        "partial_update": "ems.autoplan.manage",
    }
    queryset = SupplierWIPBundle.objects.select_related("vendor")

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(SupplierWIPBundleViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(SupplierWIPBundleViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: SupplierWIPBundleSerializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)


class EMSMobileScanViewSet(RLSMixin, viewsets.ModelViewSet):
    """Idempotent shop-floor scan endpoint — duplicate `idempotency_key` safely returns the existing scan."""

    serializer_class = EMSMobileScanSerializer
    module_code = "ems"
    action_permissions = {
        "list": "ems.wip.view",
        "create": "ems.bundle.receive",
    }
    queryset = EMSMobileScan.objects.select_related("bundle")

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(EMSMobileScanViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        def _create() -> Response:
            p: AegisPrincipal = request.user
            idem_key = request.headers.get("Idempotency-Key") or request.data.get("idempotency_key")
            if idem_key:
                existing = EMSMobileScan.objects.filter(idempotency_key=idem_key).first()
                if existing:
                    return Response(EMSMobileScanSerializer(existing).data, status=status.HTTP_200_OK)

            payload_data = dict(request.data)
            if idem_key:
                payload_data["idempotency_key"] = idem_key
            ser = self.get_serializer(data=payload_data)
            ser.is_valid(raise_exception=True)
            scan: EMSMobileScan = ser.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)

            bundle = scan.bundle
            if scan.scan_type == EMSMobileScan.ScanType.SEND_TO_VENDOR:
                bundle.status = SupplierWIPBundle.Status.IN_VENDOR_WIP
                bundle.save(update_fields=["status", "updated_at"])
            elif scan.scan_type == EMSMobileScan.ScanType.QC_PASS:
                bundle.status = SupplierWIPBundle.Status.RETURNED
                bundle.save(update_fields=["status", "updated_at"])
                emit_ems_event(
                    event_type="ems.bundle.returned.v1",
                    tenant_id=str(p.tenant_id),
                    branch_id=p.active_branch_id,
                    correlation_id=getattr(request, "correlation_id", ""),
                    payload={
                        "bundle_code": bundle.bundle_code,
                        "sales_order_no": bundle.sales_order_no,
                        "qty_scanned": scan.qty_scanned,
                    },
                )
            elif scan.scan_type == EMSMobileScan.ScanType.QC_FAIL:
                bundle.status = SupplierWIPBundle.Status.QC_FAILED
                bundle.save(update_fields=["status", "updated_at"])
                emit_ems_event(
                    event_type="ems.qc.defect_spike.v1",
                    tenant_id=str(p.tenant_id),
                    branch_id=p.active_branch_id,
                    correlation_id=getattr(request, "correlation_id", ""),
                    payload={
                        "bundle_code": bundle.bundle_code,
                        "sales_order_no": bundle.sales_order_no,
                        "defect_qty": scan.defect_qty,
                        "notes": scan.notes,
                    },
                )

            return Response(EMSMobileScanSerializer(scan).data, status=status.HTTP_201_CREATED)

        return self._run_scoped(request, _create)


class EMSAutoPlanRecommendView(RLSMixin, APIView):
    """EMS Auto-Plan: allocates embellishment qty across vendors by live WIP & reliability."""

    module_code = "ems"
    required_permission = "ems.autoplan.manage"

    @extend_schema(request=EMSAutoPlanRequestSerializer)
    def post(self, request: Request) -> Response:
        def _plan() -> Response:
            p: AegisPrincipal = request.user
            ser = EMSAutoPlanRequestSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            data = ser.validated_data

            plan = compute_ems_autoplan(
                technique=data["technique"],
                total_qty=data["total_qty"],
                target_days=data["target_days"],
            )
            if plan["capacity_exceeded"]:
                emit_ems_event(
                    event_type="ems.autoplan.capacity_exceeded.v1",
                    tenant_id=str(p.tenant_id),
                    branch_id=p.active_branch_id,
                    correlation_id=getattr(request, "correlation_id", ""),
                    payload={
                        "sales_order_no": data["sales_order_no"],
                        "technique": data["technique"],
                        "requested_qty": data["total_qty"],
                        "unallocated_qty": plan["unallocated_qty"],
                        "target_days": data["target_days"],
                    },
                )
            return Response(plan)

        return self._run_scoped(request, _plan)
