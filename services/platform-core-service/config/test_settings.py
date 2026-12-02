"""Fast isolated test settings for platform-core-service."""

from __future__ import annotations

import os
from pathlib import Path

_svc_root = Path(__file__).resolve().parent.parent
os.environ.setdefault("DEBUG", "True")
os.environ.setdefault("SECRET_KEY", "test-only-core-secret-key")
os.environ.setdefault("JWT_KEY_DIR", str(_svc_root / ".pytest_cache" / "jwt_keys"))

from config.settings import *

if os.getenv("TEST_WITH_POSTGRES", "0") != "1":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ":memory:",
        }
    }
