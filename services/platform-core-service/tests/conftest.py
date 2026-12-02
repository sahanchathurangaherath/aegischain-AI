from __future__ import annotations

from typing import Any

import pytest
from django.db.backends.signals import connection_created


def _register_sqlite_set_config(sender: Any, connection: Any, **_kwargs: Any) -> None:
    if connection.vendor == "sqlite":
        connection.connection.create_function(
            "set_config", 3, lambda _k, val, _local: val
        )


connection_created.connect(_register_sqlite_set_config)


@pytest.fixture()
def api_client():
    from rest_framework.test import APIClient

    return APIClient()
