"""API key authentication and RBAC group enforcement for FastAPI endpoints."""

from __future__ import annotations

import hmac

from fastapi import Header, HTTPException, status

from config import Settings


def verify_api_key(
    settings: Settings,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> bool:
    """Validate API key using constant-time comparison when API_AUTH_KEY is configured."""
    expected = settings.api_auth_key.strip()
    if not expected:
        # Local development mode when API_AUTH_KEY is not configured
        return True

    provided = ""
    if x_api_key:
        provided = x_api_key.strip()
    elif authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()

    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API authentication credentials.",
        )
    return True


def resolve_authorized_groups(
    requested_groups: list[str] | None,
    *,
    allow_privileged_groups: bool = False,
) -> list[str]:
    """Prevent untrusted callers from escalating into privileged KB access groups."""
    privileged = {"it_admins", "security_ops", "domain_admins"}
    cleaned = [g.strip() for g in (requested_groups or ["all_employees"]) if g and g.strip()]
    if not allow_privileged_groups:
        cleaned = [g for g in cleaned if g.lower() not in privileged]
    return cleaned or ["all_employees"]
