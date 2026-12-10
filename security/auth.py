"""API key authentication, Entra tenant/domain access control, and RBAC group enforcement."""

from __future__ import annotations

import base64
import hmac
import json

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


def _extract_tenant_from_easy_auth(x_ms_client_principal: str | None) -> str | None:
    """Decode Azure App Service X-MS-CLIENT-PRINCIPAL base64 JSON and extract tenant ID (tid)."""
    if not x_ms_client_principal:
        return None
    try:
        padded = x_ms_client_principal + "=" * (-len(x_ms_client_principal) % 4)
        decoded = json.loads(base64.b64decode(padded).decode("utf-8"))
        for claim in decoded.get("claims") or []:
            typ = str(claim.get("typ") or "")
            if typ in {"tid", "http://schemas.microsoft.com/identity/claims/tenantid"}:
                return str(claim.get("val") or "")
    except Exception:
        return None
    return None


def enforce_org_access(
    settings: Settings,
    *,
    requested_user_id: str,
    x_ms_client_principal_name: str | None = None,
    x_ms_client_principal: str | None = None,
) -> str:
    """Enforce Technorucs tenant/domain access and return the effective authenticated user_id."""
    effective_user = (x_ms_client_principal_name or "").strip() or requested_user_id

    allowed_tid = settings.allowed_tenant_id.strip()
    if allowed_tid:
        header_tid = _extract_tenant_from_easy_auth(x_ms_client_principal)
        if x_ms_client_principal and header_tid != allowed_tid:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access restricted to authorized organization tenant.",
            )

    allowed_domains = {
        d.strip().lower()
        for d in settings.allowed_email_domains.split(",")
        if d.strip()
    }
    if allowed_domains:
        if "@" not in effective_user:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="An authenticated organization email is required.",
            )
        domain = effective_user.rsplit("@", 1)[1].lower()
        if domain not in allowed_domains:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access restricted to authorized organization email domains.",
            )

    return effective_user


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
