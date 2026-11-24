from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import django
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
import jwt
import pytest
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

if not settings.configured:
    settings.configure(
        SECRET_KEY="test-only-key",
        INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.auth"],
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
    )
    django.setup()

from aegis_common.auth import AegisPrincipal, decode_aegis_jwt
from aegis_common.logging import CorrelationIDMiddleware
from aegis_common.rbac import HasBranchDeptPermission, HasModuleEntitlement, ModuleNotEntitled


@pytest.fixture(scope="module")
def rsa_keypair() -> tuple[str, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return priv_pem, pub_pem


def _mint_token(priv_pem: str, overrides: dict | None = None) -> str:
    payload = {
        "sub": "u-cutting-01",
        "email": "cutting.sup@acme.local",
        "tenant_id": "11111111-1111-1111-1111-111111111111",
        "active_branch_id": "22222222-2222-2222-2222-222222222222",
        "active_department": {"id": "33333333-3333-3333-3333-333333333333", "code": "CUTTING"},
        "entitled_modules": ["core", "cms"],
        "roles": ["cutting_supervisor"],
        "permissions": ["cms.cut_order.view", "cms.cut_order.approve"],
        "is_super_admin": False,
        "iss": "aegischain-core",
        "aud": "aegischain-services",
        "exp": datetime.now(tz=timezone.utc) + timedelta(minutes=15),
    }
    if overrides:
        payload.update(overrides)
    return jwt.encode(payload, priv_pem, algorithm="RS256")


def test_decode_valid_rs256_jwt(rsa_keypair: tuple[str, str]) -> None:
    priv_pem, pub_pem = rsa_keypair
    token = _mint_token(priv_pem)
    principal = decode_aegis_jwt(
        token,
        public_key=pub_pem,
        issuer="aegischain-core",
        audience="aegischain-services",
    )
    assert principal.user_id == "u-cutting-01"
    assert principal.tenant_id == "11111111-1111-1111-1111-111111111111"
    assert principal.active_department_code == "CUTTING"
    assert principal.has_module("cms")
    assert not principal.has_module("ems")
    assert principal.has_perm_code("cms.cut_order.approve")


def test_decode_expired_jwt_fails(rsa_keypair: tuple[str, str]) -> None:
    priv_pem, pub_pem = rsa_keypair
    token = _mint_token(
        priv_pem,
        {"exp": datetime.now(tz=timezone.utc) - timedelta(seconds=5)},
    )
    with pytest.raises(AuthenticationFailed):
        decode_aegis_jwt(
            token,
            public_key=pub_pem,
            issuer="aegischain-core",
            audience="aegischain-services",
        )


def test_module_entitlement_permission() -> None:
    principal = AegisPrincipal(
        user_id="u-1",
        email="user@beta.local",
        entitled_modules=frozenset({"core", "cms"}),
        permissions=frozenset({"cms.cut_order.view"}),
    )
    req = SimpleNamespace(user=principal)

    cms_view = SimpleNamespace(module_code="cms")
    ems_view = SimpleNamespace(module_code="ems")

    checker = HasModuleEntitlement()
    assert checker.has_permission(req, cms_view) is True
    with pytest.raises(ModuleNotEntitled):
        checker.has_permission(req, ems_view)


def test_branch_dept_action_permission() -> None:
    principal = AegisPrincipal(
        user_id="u-2",
        email="sewing.op@acme.local",
        entitled_modules=frozenset({"core", "cms"}),
        permissions=frozenset({"cms.cut_order.view"}),
    )
    req = SimpleNamespace(user=principal)
    view_list = SimpleNamespace(
        action="list",
        action_permissions={"list": "cms.cut_order.view", "approve": "cms.cut_order.approve"},
    )
    view_approve = SimpleNamespace(
        action="approve",
        action_permissions={"list": "cms.cut_order.view", "approve": "cms.cut_order.approve"},
    )

    checker = HasBranchDeptPermission()
    assert checker.has_permission(req, view_list) is True
    with pytest.raises(PermissionDenied):
        checker.has_permission(req, view_approve)


def test_correlation_id_middleware_preserves_header() -> None:
    class DummyResponse(dict):
        pass

    mw = CorrelationIDMiddleware(lambda _req: DummyResponse())
    req = SimpleNamespace(META={"HTTP_X_CORRELATION_ID": "corr-123"})
    resp = mw(req)
    assert req.correlation_id == "corr-123"
    assert resp["X-Correlation-ID"] == "corr-123"
