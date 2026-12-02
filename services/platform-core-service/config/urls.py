from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import DefaultRouter

from aegis_common.health import health_live, health_ready
from apps.identity.console_views import (
    CompanyConsoleViewSet,
    EntitlementConsoleViewSet,
    TenantUserCreateView,
)
from apps.identity.views import (
    BranchViewSet,
    DepartmentViewSet,
    JWKSView,
    LoginView,
    MeContextView,
    SwitchContextView,
)
from apps.order_book.views import OrderBookViewSet

console_router = DefaultRouter()
console_router.register("companies", CompanyConsoleViewSet, basename="console-company")
console_router.register("entitlements", EntitlementConsoleViewSet, basename="console-entitlement")

org_router = DefaultRouter()
org_router.register("branches", BranchViewSet, basename="branch")
org_router.register("departments", DepartmentViewSet, basename="department")

order_book_router = DefaultRouter()
order_book_router.register("", OrderBookViewSet, basename="order-book")

urlpatterns = [
    path("health/live/", health_live, name="health-live"),
    path("health/ready/", health_ready, name="health-ready"),
    path("api/v1/core/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/v1/core/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/v1/core/.well-known/jwks.json", JWKSView.as_view(), name="jwks"),
    path("api/v1/core/auth/login/", LoginView.as_view(), name="auth-login"),
    path("api/v1/core/auth/switch-context/", SwitchContextView.as_view(), name="auth-switch-context"),
    path("api/v1/core/me/context/", MeContextView.as_view(), name="me-context"),
    path("api/v1/core/console/", include(console_router.urls)),
    path("api/v1/core/rbac/users/", TenantUserCreateView.as_view(), name="rbac-create-user"),
    path("api/v1/core/org/", include(org_router.urls)),
    path("api/v1/core/order-book/", include(order_book_router.urls)),
]
