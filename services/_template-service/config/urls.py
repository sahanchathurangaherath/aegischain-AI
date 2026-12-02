from django.urls import path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from aegis_common.health import health_live, health_ready

urlpatterns = [
    path("health/live/", health_live, name="health-live"),
    path("health/ready/", health_ready, name="health-ready"),
    path("api/v1/__URL_PREFIX__/schema/", SpectacularAPIView.as_view(), name="schema"),
    path(
        "api/v1/__URL_PREFIX__/docs/",
        SpectacularSwaggerView.as_view(url_name="schema"),
        name="swagger-ui",
    ),
]
