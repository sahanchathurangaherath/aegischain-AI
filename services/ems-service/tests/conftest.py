from __future__ import annotations

from typing import Any
import uuid

from django.db.backends.signals import connection_created
import pytest

from aegis_common.auth import AegisPrincipal


def _register_sqlite_set_config(sender: Any, connection: Any, **_kwargs: Any) -> None:
    if connection.vendor == "sqlite":
        connection.connection.create_function("set_config", 3, lambda _k, val, _local: val)


connection_created.connect(_register_sqlite_set_config)


@pytest.fixture()
def ems_principal() -> AegisPrincipal:
    return AegisPrincipal(
        user_id=str(uuid.uuid4()),
        email="ems.plan@acme.local",
        is_super_admin=False,
        tenant_id=str(uuid.uuid4()),
        active_branch_id=str(uuid.uuid4()),
        active_department_id=str(uuid.uuid4()),
        active_department_code="EMBELLISHMENT",
        entitled_modules=frozenset({"core", "cms", "ems", "ai"}),
        roles=frozenset({"ems_planner"}),
        permissions=frozenset(
            {
                "core.order_book.view",
                "ems.wip.view",
                "ems.autoplan.manage",
                "ems.bundle.receive",
                "ems.qc.view",
            }
        ),
    )


@pytest.fixture()
def auth_client(ems_principal: AegisPrincipal):
    from rest_framework.test import APIClient

    client = APIClient()
    client.force_authenticate(user=ems_principal)
    return client
