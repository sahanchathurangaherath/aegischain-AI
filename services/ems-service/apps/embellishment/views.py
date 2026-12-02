from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import hmac
import os
from urllib.parse import quote, urlencode

from drf_spectacular.utils import extend_schema
import redis
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from aegis_common.auth import AegisPrincipal
from aegis_common.rbac import rls_scope
from apps.embellishment.autoplan import compute_ems_autoplan
from apps.embellishment.events import emit_ems_event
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
from apps.embellishment.serializers import (
    EmbTemplateSerializer,
    EMSAutoPlanRequestSerializer,
    EMSDevelopmentSerializer,
    EMSMobileScanSerializer,
    EMSQualityInspectionSerializer,
    EMSVendorSerializer,
    OrderBookEMSSerializer,
    ReceiveGRNSerializer,
    SendingPlanSerializer,
    SupplierWIPBundleSerializer,
)

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
MINIO_PUBLIC_URL = os.getenv("MINIO_PUBLIC_URL", "http://localhost:9000")
MINIO_BUCKET = os.getenv("MINIO_ARTWORK_BUCKET", "aegis-ems-artwork")
MINIO_ACCESS_KEY = os.getenv("MINIO_ROOT_USER", "aegis_minio")
MINIO_SECRET_KEY = os.getenv("MINIO_ROOT_PASSWORD", "change_me_minio_pass")


def _sign_s3_v4_put_url(object_key: str, expires_seconds: int = 900) -> str:
    """Pure-stdlib AWS SigV4 presigned PUT URL generator compatible with MinIO."""
    now = datetime.now(tz=timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    region = "us-east-1"
    service = "s3"

    host = MINIO_PUBLIC_URL.replace("https://", "").replace("http://", "").rstrip("/")
    canonical_uri = f"/{MINIO_BUCKET}/{quote(object_key, safe='/')}"
    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    query_params = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{MINIO_ACCESS_KEY}/{credential_scope}",
        "X-Amz-Date": amz_date,
        "X-Amz-Expires": str(expires_seconds),
        "X-Amz-SignedHeaders": "host",
    }
    canonical_qs = urlencode(sorted(query_params.items()), quote_via=quote)
    canonical_req = f"PUT\n{canonical_uri}\n{canonical_qs}\nhost:{host}\n\nhost\nUNSIGNED-PAYLOAD"
    string_to_sign = (
        f"AWS4-HMAC-SHA256\n{amz_date}\n{credential_scope}\n"
        f"{hashlib.sha256(canonical_req.encode('utf-8')).hexdigest()}"
    )

    def _hmac(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    signing_key = _hmac(
        _hmac(_hmac(_hmac(f"AWS4{MINIO_SECRET_KEY}".encode("utf-8"), date_stamp), region), service),
        "aws4_request",
    )
    signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{MINIO_PUBLIC_URL.rstrip('/')}{canonical_uri}?{canonical_qs}&X-Amz-Signature={signature}"


def _redis_claim_idempotency(tenant_id: str, idem_key: str) -> bool | None:
    """
    Try atomic Redis `SET NX EX` for `Idempotency-Key`.
    Returns True if newly claimed, False if already seen in Redis, or None if Redis is unavailable.
    """
    try:
        client = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=0.5, socket_timeout=0.5)
        claimed = client.set(f"ems:idem:{tenant_id}:{idem_key}", "1", nx=True, ex=86400)
        return bool(claimed)
    except Exception:
        return None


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


class EmbTemplateViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = EmbTemplateSerializer
    module_code = "ems"
    action_permissions = {
        "list": "ems.wip.view",
        "retrieve": "ems.wip.view",
        "create": "ems.autoplan.manage",
    }
    queryset = EmbTemplate.objects.all()

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(EmbTemplateViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(EmbTemplateViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: EmbTemplateSerializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)


class EMSDevelopmentViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = EMSDevelopmentSerializer
    module_code = "ems"
    action_permissions = {
        "list": "ems.wip.view",
        "retrieve": "ems.wip.view",
        "create": "ems.autoplan.manage",
        "approve": "ems.autoplan.manage",
        "artwork_upload_url": "ems.autoplan.manage",
    }
    queryset = EMSDevelopment.objects.select_related("template")

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(EMSDevelopmentViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(EMSDevelopmentViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: EMSDevelopmentSerializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)

    @action(detail=True, methods=["post"])
    def approve(self, request: Request, pk: str | None = None) -> Response:
        def _approve() -> Response:
            dev = self.get_object()
            dev.status = EMSDevelopment.Status.APPROVED
            dev.updated_by = request.user.user_id
            dev.save(update_fields=["status", "updated_by", "updated_at"])
            return Response(EMSDevelopmentSerializer(dev).data)

        return self._run_scoped(request, _approve)

    @action(detail=True, methods=["post"], url_path="artwork-upload-url")
    def artwork_upload_url(self, request: Request, pk: str | None = None) -> Response:
        """Mint a MinIO SigV4 presigned PUT URL and bind `artwork_s3_key` on the development."""

        def _presign() -> Response:
            p: AegisPrincipal = request.user
            dev = self.get_object()
            filename = str(request.data.get("filename") or "artwork.pdf").replace("..", "").lstrip("/")
            key = f"ems/{p.tenant_id}/developments/{dev.dev_code}/{filename}"
            dev.artwork_s3_key = key
            dev.save(update_fields=["artwork_s3_key", "updated_at"])
            return Response(
                {
                    "development_id": str(dev.id),
                    "bucket": MINIO_BUCKET,
                    "artwork_s3_key": key,
                    "upload_url": _sign_s3_v4_put_url(key),
                    "method": "PUT",
                    "expires_in_seconds": 900,
                }
            )

        return self._run_scoped(request, _presign)


class SendingPlanViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = SendingPlanSerializer
    module_code = "ems"
    action_permissions = {
        "list": "ems.wip.view",
        "retrieve": "ems.wip.view",
        "create": "ems.autoplan.manage",
        "partial_update": "ems.autoplan.manage",
    }
    queryset = SendingPlan.objects.select_related("vendor")

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(SendingPlanViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(SendingPlanViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: SendingPlanSerializer) -> None:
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
        "check_delays": "ems.wip.view",
    }
    queryset = SupplierWIPBundle.objects.select_related("vendor")

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(SupplierWIPBundleViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(SupplierWIPBundleViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: SupplierWIPBundleSerializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)

    @action(detail=False, methods=["post"], url_path="check-delays")
    def check_delays(self, request: Request) -> Response:
        """Scan active WIP bundles past `expected_return_date` and emit `ems.wip.delayed.v1`."""

        def _check() -> Response:
            p: AegisPrincipal = request.user
            today = date.today()
            overdue = list(
                SupplierWIPBundle.objects.filter(
                    status__in=[
                        SupplierWIPBundle.Status.AWAITING_INTAKE,
                        SupplierWIPBundle.Status.IN_VENDOR_WIP,
                    ],
                    expected_return_date__lt=today,
                ).select_related("vendor")
            )
            delayed_payloads = []
            for b in overdue:
                days_late = (today - b.expected_return_date).days if b.expected_return_date else 0
                item = {
                    "bundle_code": b.bundle_code,
                    "sales_order_no": b.sales_order_no,
                    "vendor_code": b.vendor.vendor_code if b.vendor else None,
                    "expected_return_date": b.expected_return_date.isoformat() if b.expected_return_date else None,
                    "days_late": days_late,
                }
                delayed_payloads.append(item)
                emit_ems_event(
                    event_type="ems.wip.delayed.v1",
                    tenant_id=str(p.tenant_id),
                    branch_id=p.active_branch_id,
                    correlation_id=getattr(request, "correlation_id", ""),
                    payload=item,
                )
            return Response({"delayed_count": len(delayed_payloads), "delayed_bundles": delayed_payloads})

        return self._run_scoped(request, _check)


class EMSMobileScanViewSet(RLSMixin, viewsets.ModelViewSet):
    """Idempotent shop-floor scan endpoint (`Idempotency-Key` via Redis fast-path + DB unique guard)."""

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
                _redis_claim_idempotency(str(p.tenant_id), str(idem_key))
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


class ReceiveGRNViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = ReceiveGRNSerializer
    module_code = "ems"
    action_permissions = {
        "list": "ems.wip.view",
        "retrieve": "ems.wip.view",
        "create": "ems.bundle.receive",
    }
    queryset = ReceiveGRN.objects.select_related("bundle", "vendor")

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(ReceiveGRNViewSet, self).list(request, *args, **kwargs))

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(request, lambda: super(ReceiveGRNViewSet, self).create(request, *args, **kwargs))

    def perform_create(self, serializer: ReceiveGRNSerializer) -> None:
        p: AegisPrincipal = self.request.user
        serializer.save(tenant_id=p.tenant_id, branch_id=p.active_branch_id, created_by=p.user_id)


class EMSQualityInspectionViewSet(RLSMixin, viewsets.ModelViewSet):
    serializer_class = EMSQualityInspectionSerializer
    module_code = "ems"
    action_permissions = {
        "list": "ems.qc.view",
        "retrieve": "ems.qc.view",
        "create": "ems.qc.view",
    }
    queryset = EMSQualityInspection.objects.select_related("bundle", "grn")

    def list(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(
            request, lambda: super(EMSQualityInspectionViewSet, self).list(request, *args, **kwargs)
        )

    def create(self, request: Request, *args, **kwargs) -> Response:
        return self._run_scoped(
            request, lambda: super(EMSQualityInspectionViewSet, self).create(request, *args, **kwargs)
        )

    def perform_create(self, serializer: EMSQualityInspectionSerializer) -> None:
        p: AegisPrincipal = self.request.user
        qc: EMSQualityInspection = serializer.save(
            tenant_id=p.tenant_id,
            branch_id=p.active_branch_id,
            created_by=p.user_id,
        )
        bundle = qc.bundle
        if qc.result == EMSQualityInspection.Result.FAILED:
            bundle.status = SupplierWIPBundle.Status.QC_FAILED
            bundle.save(update_fields=["status", "updated_at"])
            emit_ems_event(
                event_type="ems.qc.defect_spike.v1",
                tenant_id=str(p.tenant_id),
                branch_id=p.active_branch_id,
                correlation_id=getattr(self.request, "correlation_id", ""),
                payload={
                    "bundle_code": bundle.bundle_code,
                    "sales_order_no": bundle.sales_order_no,
                    "defect_qty": qc.defect_qty,
                    "defect_type": qc.defect_type,
                },
            )
        else:
            bundle.status = SupplierWIPBundle.Status.RETURNED
            bundle.save(update_fields=["status", "updated_at"])
            emit_ems_event(
                event_type="ems.bundle.returned.v1",
                tenant_id=str(p.tenant_id),
                branch_id=p.active_branch_id,
                correlation_id=getattr(self.request, "correlation_id", ""),
                payload={
                    "bundle_code": bundle.bundle_code,
                    "sales_order_no": bundle.sales_order_no,
                    "inspected_qty": qc.inspected_qty,
                },
            )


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
