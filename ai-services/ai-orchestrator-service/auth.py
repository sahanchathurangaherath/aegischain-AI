from __future__ import annotations

from dataclasses import dataclass
import os

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from jwt import PyJWKClient

JWKS_URL = os.getenv("JWT_JWKS_URL", "http://platform-core:8000/api/v1/core/.well-known/jwks.json")
JWT_ISSUER = os.getenv("JWT_ISSUER", "aegischain-core")
JWT_AUDIENCE = os.getenv("JWT_AUDIENCE", "aegischain-services")

_bearer = HTTPBearer(auto_error=True)
_jwk_client = PyJWKClient(JWKS_URL, cache_keys=True, lifespan=300)


@dataclass(frozen=True)
class AIPrincipal:
    user_id: str
    email: str
    tenant_id: str | None
    branch_id: str | None
    department_code: str | None
    entitled_modules: frozenset[str]
    permissions: frozenset[str]
    is_super_admin: bool


def require_ai_principal(
    creds: HTTPAuthorizationCredentials = Depends(_bearer),
) -> AIPrincipal:
    try:
        signing_key = _jwk_client.get_signing_key_from_jwt(creds.credentials).key
        payload = jwt.decode(
            creds.credentials,
            signing_key,
            algorithms=["RS256"],
            issuer=JWT_ISSUER,
            audience=JWT_AUDIENCE,
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid authentication token: {exc}",
        ) from exc

    entitled = frozenset(payload.get("entitled_modules", []))
    is_super = bool(payload.get("is_super_admin", False))
    if not is_super and "ai" not in entitled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "MODULE_NOT_ENTITLED", "module": "ai"},
        )

    dept = payload.get("active_department") or {}
    return AIPrincipal(
        user_id=str(payload["sub"]),
        email=str(payload.get("email", "")),
        tenant_id=payload.get("tenant_id"),
        branch_id=payload.get("active_branch_id"),
        department_code=dept.get("code") if isinstance(dept, dict) else None,
        entitled_modules=entitled,
        permissions=frozenset(payload.get("permissions", [])),
        is_super_admin=is_super,
    )
