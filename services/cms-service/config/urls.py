from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import DefaultRouter

from aegis_common.health import health_live, health_ready
from apps.cutting.views import (
    CMSOrderBookViewSet,
    CutBundleViewSet,
    CutOrderViewSet,
    FabricRollViewSet,
    LayQCInspectionViewSet,
    RSMSRecommendView,
)

router = DefaultRouter()
router.register("order-book", CMSOrderBookViewSet, basename="cms-order-book")
router.register("rolls", FabricRollViewSet, basename="cms-roll")
router.register("cut-orders", CutOrderViewSet, basename="cms-cut-order")
router.register("lay-qc", LayQCInspectionViewSet, basename="cms-lay-qc")
router.register("bundles", CutBundleViewSet, basename="cms-bundle")

urlpatterns = [
    path("health/live/", health_live, name="health-live"),
    path("health/ready/", health_ready, name="health-ready"),
    path("api/v1/cms/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/v1/cms/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/v1/cms/rsms/recommend/", RSMSRecommendView.as_view(), name="cms-rsms-recommend"),
    path("api/v1/cms/", include(router.urls)),
]
