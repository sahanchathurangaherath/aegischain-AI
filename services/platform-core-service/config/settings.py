"""Django settings for Platform Core Service (PgBouncer + Schema-per-Service safe)."""

from __future__ import annotations

import os
from pathlib import Path

from aegis_common.logging import configure_structlog

BASE_DIR = Path(__file__).resolve().parent.parent

SERVICE_NAME = "platform-core-service"
DB_SCHEMA = os.getenv("DB_SCHEMA", "core")

DEBUG = os.getenv("DEBUG", "False").lower() == "true"
SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-insecure-key" if DEBUG else "")
if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY must be set when DEBUG=False")

ALLOWED_HOSTS = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "rest_framework",
    "drf_spectacular",
    "apps.identity",
    "apps.order_book",
]

AUTH_USER_MODEL = "identity.CoreUser"

MIDDLEWARE = [
    "aegis_common.logging.CorrelationIDMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

# PgBouncer transaction-pooling + Schema-per-Service database configuration
_search_path = "core,public" if DB_SCHEMA == "core" else f"{DB_SCHEMA},core,public"
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("DB_NAME", "aegis_db"),
        "USER": os.getenv("DB_USER", f"{DB_SCHEMA}_usr"),
        "PASSWORD": os.getenv("DB_PASSWORD", f"{DB_SCHEMA}_usr_dev_pass"),
        "HOST": os.getenv("DB_HOST", "pgbouncer"),
        "PORT": os.getenv("DB_PORT", "6432"),
        "CONN_MAX_AGE": 0,
        "DISABLE_SERVER_SIDE_CURSORS": True,
        "OPTIONS": {
            "options": f"-c search_path={_search_path} -c statement_timeout=10000",
        },
    }
}

from apps.identity.jwt_tokens import get_public_key_pem

AEGIS_JWT_PUBLIC_KEY = get_public_key_pem()
AEGIS_JWT_JWKS_URL = None
AEGIS_JWT_ISSUER = os.getenv("JWT_ISSUER", "aegischain-core")
AEGIS_JWT_AUDIENCE = os.getenv("JWT_AUDIENCE", "aegischain-services")

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "aegis_common.auth.RS256JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
        "aegis_common.rbac.HasModuleEntitlement",
        "aegis_common.rbac.HasBranchDeptPermission",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "AegisChain — Platform Core Service",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_PERMISSIONS": ["rest_framework.permissions.AllowAny"],
    "SERVE_AUTHENTICATION": [],
    "APPEND_COMPONENTS": {
        "securitySchemes": {
            "BearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "JWT",
            }
        }
    },
    "SECURITY": [{"BearerAuth": []}],
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

configure_structlog(SERVICE_NAME)
