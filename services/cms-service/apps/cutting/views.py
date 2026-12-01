from __future__ import annotations

from django.db.models import F
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response

from aegis_common.auth import AegisPrincipal
from aegis_common.rbac import rls_scope
from apps.cutting.events import emit_cms_event
from apps.cutting.models import CutBundle, CutOrder, FabricRoll, LayQCInspection, OrderBookCMSView
from apps.cutting.serializers import (
    CutBundleSerializer,
    CutOrderSerializer,
    FabricRollSerializer,
    LayQCInspectionSerializer,
    OrderBookCMSSerializer,
)


class RLSMixin:
    """Wraps DRF ViewSet actions in PgBouncer-safe `SET LOCAL app.tenant_id`."""

    def _run_scoped(self, request: Request, fn):
        principal: AegisPrincipal = request.user
        with rls_scope(tenant_id=str(principal.tenant_id), branch_id=principal.active_branch_id):
            return fn()


class CMSOrderBookViewSet(RLSMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = OrderBookCMSSerializer
    module_code = "cms"
    required_permission = "cms.cut_order.view"
    queryset = OrderBookCMSView.objects.all()

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(CMSOrderBookViewSet, self).list(request, *args, **kwargs))

    def retrieve(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(CMSOrderBookViewSet, self).retrieve(request, *args, **kwargs))


class FabricRollViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = FabricRollSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.roll.view",
        "retrieve": "cms.roll.view",
        "create": "cms.roll.reserve",
        "update": "cms.roll.reserve",
        "partial_update": "cms.roll.reserve",
    }
    queryset = FabricRoll.objects.all()

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(FabricRollViewSet, self).list(request, *args, **kwargs))

    def retrieve(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(FabricRollViewSet, self).retrieve(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(FabricRollViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: FabricRollSerializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)


class CutOrderViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = CutOrderSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
        "approve": "cms.cut_order.approve",
    }
    queryset = CutOrder.objects.all()

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(CutOrderViewSet, self).list(request, *args, **kwargs))

    def retrieve(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(CutOrderViewSet, self).retrieve(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(CutOrderViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: CutOrderSerializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)

    @action(detail=True, methods=["post"])
    def approve(self, request: Request, pk: str | None = None) -> Response:
        def _approve() -> Response:
            expected_version = request.data.get("version")
            order = self.get_object()
            if expected_version is not None and int(expected_version) != order.version:
                return Response(
                    {"code": "VERSION_CONFLICT", "detail": "Cut order was modified by another user."},
                    status=status.HTTP_409_CONFLICT,
                )
            CutOrder.objects.filter(id=order.id, version=order.version).update(
                status=CutOrder.Status.APPROVED,
                version=F("version") + 1,
                updated_by=request.user.user_id,
            )
            order.refresh_from_db()
            return Response(CutOrderSerializer(order).data)

        return self._run_scoped(request, _approve)


class LayQCInspectionViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = LayQCInspectionSerializer
    module_code = "cms"
    required_permission = "cms.qc.view"
    queryset = LayQCInspection.objects.select_related("cut_order", "roll")

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(LayQCInspectionViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(LayQCInspectionViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: LayQCInspectionSerializer) -> None:
        p: AegisPrincipal = self.request.user
        qc = serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)
        if qc.result == LayQCInspection.Result.FAILED:
            emit_cms_event(
                event_type="cms.lay_qc.failed.v1",
                tenant_id=str(p.tenant_id),
                branch_id=p.active_branch_id,
                correlation_id=getattr(self.request, "correlation_id", ""),
                payload={
                    "lay_qc_id": str(qc.id),
                    "cut_order_no": qc.cut_order.cut_order_no,
                    "sales_order_no": qc.cut_order.sales_order_no,
                    "roll_code": qc.roll.roll_code,
                    "defect_count": qc.defect_count,
                    "notes": qc.notes,
                },
            )


class CutBundleViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = CutBundleSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.bundle.create",
        "dispatch_ems": "cms.bundle.create",
    }
    queryset = CutBundle.objects.select_related("cut_order")

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(CutBundleViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(CutBundleViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: CutBundleSerializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)

    @action(detail=True, methods=["post"], url_path="dispatch-ems")
    def dispatch_ems(self, request: Request, pk: str | None = None) -> Response:
        def _dispatch() -> Response:
            p: AegisPrincipal = request.user
            bundle = self.get_object()
            bundle.status = CutBundle.Status.READY_FOR_EMS
            bundle.save(update_fields=["status", "updated_at"])
            emit_cms_event(
                event_type="cms.bundle.ready_for_ems.v1",
                tenant_id=str(p.tenant_id),
                branch_id=p.active_branch_id,
                correlation_id=getattr(request, "correlation_id", ""),
                payload={
                    "bundle_id": str(bundle.id),
                    "bundle_code": bundle.bundle_code,
                    "cut_order_no": bundle.cut_order.cut_order_no,
                    "sales_order_no": bundle.cut_order.sales_order_no,
                    "style_code": bundle.cut_order.style_code,
                    "size_code": bundle.size_code,
                    "quantity": bundle.quantity,
                },
            )
            return Response(CutBundleSerializer(bundle).data)

        return self._run_scoped(request, _dispatch)
