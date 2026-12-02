from __future__ import annotations

import pytest
from apps.identity.models import Branch, Company, Department
from django.core.management import call_command

pytestmark = pytest.mark.django_db


def test_seed_rbac_login_jwks_and_context_switch(api_client) -> None:
    call_command("seed_rbac")

    # 1. JWKS exposes RS256 public key
    jwks_resp = api_client.get("/api/v1/core/.well-known/jwks.json")
    assert jwks_resp.status_code == 200
    assert jwks_resp.json()["keys"][0]["alg"] == "RS256"

    # 2. Login as Acme Cutting Supervisor
    login_resp = api_client.post(
        "/api/v1/core/auth/login/",
        {"email": "cutting.sup@acme.local", "password": "Test@1234"},
        format="json",
    )
    assert login_resp.status_code == 200
    token = login_resp.json()["access_token"]
    ctx = login_resp.json()["context"]
    assert set(ctx["entitled_modules"]) == {"ai", "cms", "core", "ems"}
    assert "cms.cut_order.create" in ctx["permissions"]

    # 3. /me/context returns active assignment
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    me_resp = api_client.get("/api/v1/core/me/context/")
    assert me_resp.status_code == 200
    assert me_resp.json()["active_department"]["code"] == "CUTTING"

    # 4. Cutting Supervisor cannot manage org branches (403)
    org_resp = api_client.get("/api/v1/core/org/branches/")
    assert org_resp.status_code == 403

    # 5. Cannot switch context into unassigned Kandy branch (403)
    acme = Company.objects.get(code="ACME")
    kandy = Branch.objects.get(company=acme, code="KDY-01")
    kandy_cut = Department.objects.get(branch=kandy, code="CUTTING")
    sw_resp = api_client.post(
        "/api/v1/core/auth/switch-context/",
        {"branch_id": str(kandy.id), "department_id": str(kandy_cut.id)},
        format="json",
    )
    assert sw_resp.status_code == 403


def test_beta_entitlement_excludes_ems_and_ai(api_client) -> None:
    call_command("seed_rbac")

    resp = api_client.post(
        "/api/v1/core/auth/login/",
        {"email": "cutting.sup@beta.local", "password": "Test@1234"},
        format="json",
    )
    assert resp.status_code == 200
    ctx = resp.json()["context"]
    assert set(ctx["entitled_modules"]) == {"cms", "core"}
    assert "ai.assistant.ask" not in ctx["permissions"]
