from __future__ import annotations

from decimal import Decimal

from django.db.models import F, Sum
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from aegis_common.auth import AegisPrincipal
from aegis_common.rbac import rls_scope
from apps.cutting.events import emit_cms_event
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
from apps.cutting.rsms import generate_rsms_scenarios
from apps.cutting.serializers import (
    AtomicRollReserveSerializer,
    CutBundleSerializer,
    CutOrderSerializer,
    CutPanelQCSerializer,
    FabricRollSerializer,
    LayQCInspectionSerializer,
    MarkerSerializer,
    OrderBookCMSSerializer,
    RecutRequestSerializer,
    RollInspectionSerializer,
    RollLedgerSerializer,
    RSMSRecommendRequestSerializer,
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
        "reserve_atomic": "cms.roll.reserve",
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
        roll: FabricRoll = serializer.save(
            tenant_id=p.tenant_id,
            branch_id=p.active_branch_id,
            created_by=p.user_id,
        )
        RollLedger.objects.create(
            tenant_id=p.tenant_id,
            branch_id=p.active_branch_id,
            created_by=p.user_id,
            roll=roll,
            entry_type=RollLedger.EntryType.RECEIPT,
            delta_length_m=roll.available_length_m,
            balance_after_m=roll.available_length_m,
            reference_no=roll.roll_code,
            notes="Initial fabric roll receipt",
        )

    @extend_schema(request=AtomicRollReserveSerializer)
    @action(detail=False, methods=["post"], url_path="reserve-atomic")
    def reserve_atomic(self, request: Request) -> Response:
        """
        Deadlock-free atomic roll reservation:
        locks requested rolls in sorted UUID order (`select_for_update().order_by("id")`),
        blocks negative balances with 422, appends immutable RollLedger ISSUE rows,
        and emits `cms.roll.shortage.v1` if stock drops < 50m.
        """

        def _reserve() -> Response:
            p: AegisPrincipal = request.user
            ser = AtomicRollReserveSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            data = ser.validated_data

            sorted_ids = sorted(data["roll_ids"])
            rolls = list(
                FabricRoll.objects.select_for_update()
                .filter(id__in=sorted_ids, status=FabricRoll.Status.AVAILABLE)
                .order_by("id")
            )
            if len(rolls) != len(sorted_ids):
                return Response(
                    {"code": "ROLL_UNAVAILABLE", "detail": "One or more rolls are not available."},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )

            total_avail = sum((r.available_length_m for r in rolls), Decimal("0.00"))
            remaining_to_issue: Decimal = data["length_to_issue_m"]
            if total_avail < remaining_to_issue:
                return Response(
                    {
                        "code": "INSUFFICIENT_FABRIC",
                        "detail": f"Requested {remaining_to_issue}m but only {total_avail}m available.",
                    },
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )

            updated_rolls: list[dict] = []
            affected_fabrics: set[str] = set()
            for r in rolls:
                if remaining_to_issue <= Decimal("0.00"):
                    break
                take = min(r.available_length_m, remaining_to_issue)
                r.available_length_m = (r.available_length_m - take).quantize(Decimal("0.01"))
                r.status = (
                    FabricRoll.Status.DEPLETED
                    if r.available_length_m == Decimal("0.00")
                    else FabricRoll.Status.AVAILABLE
                )
                r.version += 1
                r.updated_by = p.user_id
                r.save(update_fields=["available_length_m", "status", "version", "updated_by", "updated_at"])

                RollLedger.objects.create(
                    tenant_id=p.tenant_id,
                    branch_id=p.active_branch_id,
                    created_by=p.user_id,
                    roll=r,
                    entry_type=RollLedger.EntryType.ISSUE,
                    delta_length_m=(-take).quantize(Decimal("0.01")),
                    balance_after_m=r.available_length_m,
                    reference_no=data["cut_order_no"],
                    notes=f"Atomic issue to {data['cut_order_no']}",
                )

                remaining_to_issue -= take
                affected_fabrics.add(r.fabric_code)
                updated_rolls.append(
                    {
                        "roll_id": str(r.id),
                        "roll_code": r.roll_code,
                        "issued_m": str(take),
                        "remaining_m": str(r.available_length_m),
                        "status": r.status,
                    }
                )

            for fab in affected_fabrics:
                agg = FabricRoll.objects.filter(
                    fabric_code=fab, status=FabricRoll.Status.AVAILABLE
                ).aggregate(total=Sum("available_length_m"))
                rem = agg["total"] or Decimal("0.00")
                if rem < Decimal("50.00"):
                    emit_cms_event(
                        event_type="cms.roll.shortage.v1",
                        tenant_id=str(p.tenant_id),
                        branch_id=p.active_branch_id,
                        correlation_id=getattr(request, "correlation_id", ""),
                        payload={
                            "fabric_code": fab,
                            "remaining_length_m": str(rem),
                            "triggered_by_cut_order": data["cut_order_no"],
                        },
                    )

            return Response({"cut_order_no": data["cut_order_no"], "issued_rolls": updated_rolls})

        return self._run_scoped(request, _reserve)


class RollInspectionViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = RollInspectionSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.roll.view",
        "retrieve": "cms.roll.view",
        "create": "cms.roll.reserve",
    }
    queryset = RollInspection.objects.select_related("roll")

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(RollInspectionViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(RollInspectionViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: RollInspectionSerializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)


class RollLedgerViewSet(RLSMixin, viewsets.ReadOnlyModelViewSet):
    serializer_class = RollLedgerSerializer
    module_code = "cms"
    required_permission = "cms.roll.view"
    queryset = RollLedger.objects.select_related("roll")

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(RollLedgerViewSet, self).list(request, *args, **kwargs))

    def retrieve(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(RollLedgerViewSet, self).retrieve(request, *args, **kwargs))


class MarkerViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = MarkerSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
    }
    queryset = Marker.objects.all()

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(MarkerViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(MarkerViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: MarkerSerializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)


class RSMSRecommendView(RLSMixin, APIView):
    """RSMS v1: rule-based roll & lay scenario recommender (Decimal math, zero floats)."""

    module_code = "cms"
    required_permission = "cms.roll.view"

    @extend_schema(request=RSMSRecommendRequestSerializer)
    def post(self, request: Request) -> Response:
        def _recommend() -> Response:
            ser = RSMSRecommendRequestSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            data = ser.validated_data
            scenarios = generate_rsms_scenarios(
                fabric_code=data["fabric_code"],
                required_length_m=data["required_length_m"],
                min_width_mm=data["min_width_mm"],
                shade_group=data.get("shade_group") or None,
            )
            return Response(
                {
                    "fabric_code": data["fabric_code"],
                    "required_length_m": str(data["required_length_m"]),
                    "scenario_count": len(scenarios),
                    "scenarios": scenarios,
                }
            )

        return self._run_scoped(request, _recommend)


class CutOrderViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = CutOrderSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.cut_order.view",
        "retrieve": "cms.cut_order.view",
        "create": "cms.cut_order.create",
        "approve": "cms.cut_order.approve",
    }
    queryset = CutOrder.objects.select_related("marker")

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


class CutPanelQCViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = CutPanelQCSerializer
    module_code = "cms"
    required_permission = "cms.qc.view"
    queryset = CutPanelQC.objects.select_related("cut_order", "bundle")

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(CutPanelQCViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(CutPanelQCViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: CutPanelQCSerializer) -> None:
        p: AegisPrincipal = self.request.user
        qc: CutPanelQC = serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)
        if qc.result == CutPanelQC.Result.FAILED and qc.defect_panels > 0:
            RecutRequest.objects.create(
                tenant_id=p.tenant_id,
                branch_id=p.active_branch_id,
                created_by=p.user_id,
                cut_order=qc.cut_order,
                panel_qc=qc,
                size_code=qc.size_code,
                qty_to_recut=qc.defect_panels,
                reason=qc.defect_reason or "Panel QC failure",
            )


class RecutRequestViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = RecutRequestSerializer
    module_code = "cms"
    action_permissions = {
        "list": "cms.qc.view",
        "retrieve": "cms.qc.view",
        "create": "cms.cut_order.create",
        "partial_update": "cms.cut_order.create",
    }
    queryset = RecutRequest.objects.select_related("cut_order", "panel_qc")

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(RecutRequestViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(RecutRequestViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: RecutRequestSerializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)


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
