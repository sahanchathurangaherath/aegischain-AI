from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import DefaultRouter

from aegis_common.health import health_live, health_ready
from apps.identity.views import (
    BranchViewSet,
    DepartmentViewSet,
    JWKSView,
    LoginView,
    MeContextView,
    SwitchContextView,
)

router = DefaultRouter()
router.register("branches", BranchViewSet, basename="branch")
router.register("departments", DepartmentViewSet, basename="department")

urlpatterns = [
    path("health/live/", health_live, name="health-live"),
    path("health/ready/", health_ready, name="health-ready"),
    path("api/v1/core/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/v1/core/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/v1/core/.well-known/jwks.json", JWKSView.as_view(), name="jwks"),
    path("api/v1/core/auth/login/", LoginView.as_view(), name="auth-login"),
    path("api/v1/core/auth/switch-context/", SwitchContextView.as_view(), name="auth-switch-context"),
    path("api/v1/core/me/context/", MeContextView.as_view(), name="me-context"),
    path("api/v1/core/org/", include(router.urls)),
]
