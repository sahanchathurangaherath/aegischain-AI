from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import DefaultRouter

from aegis_common.health import health_live, health_ready
from apps.cutting.views import (
    CMSOrderBookViewSet,
    CostComparisonViewSet,
    CutBatchViewSet,
    CutBundleViewSet,
    CutDocketViewSet,
    CutOrderViewSet,
    CutPanelQCViewSet,
    CutToBundleAuditView,
    CuttingTableViewSet,
    CutViewSet,
    FabricReconciliationAnalyticsView,
    FabricRollViewSet,
    LayExecutionViewSet,
    LayQCInspectionViewSet,
    LaySheetViewSet,
    MarkerPointViewSet,
    MarkerViewSet,
    MiniMarkerViewSet,
    RecutMatchingRollsView,
    RecutRequestViewSet,
    ReoptimizationViewSet,
    RollInspectionViewSet,
    RollLedgerViewSet,
    RollReturnView,
    RollScrapView,
    RSMSRecommendView,
    ScrapAnomaliesAnalyticsView,
    VarianceRecordViewSet,
)

router = DefaultRouter()
router.register("order-book", CMSOrderBookViewSet, basename="cms-order-book")
router.register("rolls", FabricRollViewSet, basename="cms-roll")
router.register("roll-inspections", RollInspectionViewSet, basename="cms-roll-inspection")
router.register("roll-ledger", RollLedgerViewSet, basename="cms-roll-ledger")
router.register("markers", MarkerViewSet, basename="cms-marker")
router.register("marker-points", MarkerPointViewSet, basename="cms-marker-point")
router.register("mini-markers", MiniMarkerViewSet, basename="cms-mini-marker")
router.register("cutting-tables", CuttingTableViewSet, basename="cms-cutting-table")
router.register("dockets", CutDocketViewSet, basename="cms-docket")
router.register("cut-orders", CutOrderViewSet, basename="cms-cut-order")
router.register("cuts", CutViewSet, basename="cms-cut")
router.register("lay-sheets", LaySheetViewSet, basename="cms-lay-sheet")
router.register("cost-comparisons", CostComparisonViewSet, basename="cms-cost-comparison")
router.register("lay-qc", LayQCInspectionViewSet, basename="cms-lay-qc")
router.register("lay-executions", LayExecutionViewSet, basename="cms-lay-execution")
router.register("variances", VarianceRecordViewSet, basename="cms-variance")
router.register("reoptimize", ReoptimizationViewSet, basename="cms-reoptimize")
router.register("cut-batches", CutBatchViewSet, basename="cms-cut-batch")
router.register("panel-qc", CutPanelQCViewSet, basename="cms-panel-qc")
router.register("recuts", RecutRequestViewSet, basename="cms-recut")
router.register("bundles", CutBundleViewSet, basename="cms-bundle")

urlpatterns = [
    path("health/live/", health_live, name="health-live"),
    path("health/ready/", health_ready, name="health-ready"),
    path("api/v1/cms/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/v1/cms/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/v1/cms/rsms/recommend/", RSMSRecommendView.as_view(), name="cms-rsms-recommend"),
    path("api/v1/cms/roll-movements/return/", RollReturnView.as_view(), name="cms-roll-return"),
    path("api/v1/cms/roll-movements/scrap/", RollScrapView.as_view(), name="cms-roll-scrap"),
    path(
        "api/v1/cms/analytics/fabric-reconciliation/",
        FabricReconciliationAnalyticsView.as_view(),
        name="cms-analytics-fabric-reconciliation",
    ),
    path(
        "api/v1/cms/analytics/cut-to-bundle-audit/",
        CutToBundleAuditView.as_view(),
        name="cms-analytics-cut-to-bundle-audit",
    ),
    path(
        "api/v1/cms/analytics/recut-matching-rolls/",
        RecutMatchingRollsView.as_view(),
        name="cms-analytics-recut-matching-rolls",
    ),
    path(
        "api/v1/cms/analytics/scrap-anomalies/",
        ScrapAnomaliesAnalyticsView.as_view(),
        name="cms-analytics-scrap-anomalies",
    ),
    path("api/v1/cms/", include(router.urls)),
]
