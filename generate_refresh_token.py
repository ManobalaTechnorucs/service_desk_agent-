"""Standalone script to exchange a Zoho/ManageEngine authorization code for a refresh token."""

from __future__ import annotations

import getpass
import sys
from pathlib import Path

import requests
from dotenv import dotenv_values, set_key

TOKEN_ENDPOINT = "https://accounts.zoho.in/oauth/v2/token"
ENV_PATH = Path(__file__).resolve().parent / ".env"


def exchange_authorization_code(
    *,
    client_id: str,
    client_secret: str,
    auth_code: str,
    timeout_seconds: float = 15.0,
) -> str:
    """Exchange an authorization code for a Zoho OAuth 2.0 refresh token."""
    payload = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "client_secret": client_secret,
        "code": auth_code,
    }

    try:
        response = requests.post(
            TOKEN_ENDPOINT,
            data=payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=timeout_seconds,
        )
    except requests.Timeout as exc:
        raise RuntimeError("Network timeout while contacting Zoho OAuth token endpoint.") from exc
    except requests.RequestException as exc:
        raise RuntimeError(f"Network error while contacting Zoho OAuth token endpoint: {exc}") from exc

    try:
        body = response.json()
    except ValueError as exc:
        raise RuntimeError(
            f"Unexpected non-JSON response from Zoho OAuth endpoint (HTTP {response.status_code})."
        ) from exc

    if not response.ok:
        err_code = body.get("error", f"http_{response.status_code}")
        raise RuntimeError(f"Zoho OAuth request failed with status {response.status_code}: {err_code}")

    if "error" in body:
        err_code = str(body.get("error"))
        if err_code == "invalid_code":
            raise RuntimeError("The authorization code is invalid or has expired. Generate a new code and retry.")
        if err_code == "invalid_client":
            raise RuntimeError("Invalid MANAGEENGINE_CLIENT_ID or MANAGEENGINE_CLIENT_SECRET in .env.")
        if err_code == "invalid_scope":
            raise RuntimeError("Invalid OAuth scope for ManageEngine ServiceDesk Plus.")
        raise RuntimeError(f"Zoho OAuth error: {err_code}")

    refresh_token = body.get("refresh_token")
    if not refresh_token or not isinstance(refresh_token, str):
        raise RuntimeError(
            "No refresh_token was returned. Ensure the authorization code was generated with offline access."
        )
    return refresh_token


def main() -> int:
    if not ENV_PATH.exists():
        print(f"Error: .env file not found at {ENV_PATH}", file=sys.stderr)
        return 1

    env_values = dotenv_values(ENV_PATH)
    client_id = (env_values.get("MANAGEENGINE_CLIENT_ID") or "").strip()
    client_secret = (env_values.get("MANAGEENGINE_CLIENT_SECRET") or "").strip()

    if not client_id or not client_secret:
        print(
            "Error: MANAGEENGINE_CLIENT_ID and MANAGEENGINE_CLIENT_SECRET must be set in .env.",
            file=sys.stderr,
        )
        return 1

    auth_code = getpass.getpass("Enter Zoho/ManageEngine authorization code: ").strip()
    if not auth_code:
        print("Error: Authorization code cannot be empty.", file=sys.stderr)
        return 1

    try:
        refresh_token = exchange_authorization_code(
            client_id=client_id,
            client_secret=client_secret,
            auth_code=auth_code,
        )
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    set_key(str(ENV_PATH), "MANAGEENGINE_REFRESH_TOKEN", refresh_token, quote_mode="never")
    print("Success: MANAGEENGINE_REFRESH_TOKEN has been generated and saved to .env.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
