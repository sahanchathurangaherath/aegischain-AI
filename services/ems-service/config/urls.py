from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import DefaultRouter

from aegis_common.health import health_live, health_ready
from apps.embellishment.views import (
    EmbTemplateViewSet,
    EMSAutoPlanRecommendView,
    EMSDevelopmentViewSet,
    EMSMobileScanViewSet,
    EMSOrderBookViewSet,
    EMSQualityInspectionViewSet,
    EMSVendorViewSet,
    ReceiveGRNViewSet,
    SendingPlanViewSet,
    SupplierWIPBundleViewSet,
)

router = DefaultRouter()
router.register("order-book", EMSOrderBookViewSet, basename="ems-order-book")
router.register("vendors", EMSVendorViewSet, basename="ems-vendor")
router.register("templates", EmbTemplateViewSet, basename="ems-template")
router.register("developments", EMSDevelopmentViewSet, basename="ems-development")
router.register("sending-plans", SendingPlanViewSet, basename="ems-sending-plan")
router.register("wip-bundles", SupplierWIPBundleViewSet, basename="ems-wip-bundle")
router.register("scans", EMSMobileScanViewSet, basename="ems-scan")
router.register("grns", ReceiveGRNViewSet, basename="ems-grn")
router.register("qc-inspections", EMSQualityInspectionViewSet, basename="ems-qc-inspection")

urlpatterns = [
    path("health/live/", health_live, name="health-live"),
    path("health/ready/", health_ready, name="health-ready"),
    path("api/v1/ems/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/v1/ems/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/v1/ems/auto-plan/recommend/", EMSAutoPlanRecommendView.as_view(), name="ems-autoplan-recommend"),
    path("api/v1/ems/", include(router.urls)),
]
