"""ManageEngine ServiceDesk Plus API client supporting Cloud and On-Premises deployments."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import structlog

from config import Settings
from schemas.ticket_schema import TicketRequest, TicketResponse

logger = structlog.get_logger(__name__)

_PRIORITY_MAP = {
    "Low": "Low",
    "Medium": "Medium",
    "High": "High",
    "Urgent": "Urgent",
}


class ManageEngineAPIError(RuntimeError):
    """Raised when ManageEngine ServiceDesk Plus returns an error or invalid response."""


class ManageEngineClient:
    """Dedicated ManageEngine ServiceDesk Plus REST v3 API client."""

    def __init__(
        self,
        settings: Settings,
        *,
        timeout_seconds: float = 15.0,
        max_retries: int = 2,
    ) -> None:
        self.settings = settings
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._cached_access_token: str | None = None

    def _get_zoho_token_url(self) -> str:
        """Select the regional Zoho OAuth token endpoint matching MANAGEENGINE_BASE_URL."""
        base = self.settings.manageengine_base_url.lower()
        if ".manageengine.in" in base or ".zoho.in" in base:
            return "https://accounts.zoho.in/oauth/v2/token"
        if ".manageengine.eu" in base or ".zoho.eu" in base:
            return "https://accounts.zoho.eu/oauth/v2/token"
        if ".manageengine.com.au" in base or ".zoho.com.au" in base:
            return "https://accounts.zoho.com.au/oauth/v2/token"
        if ".manageengine.jp" in base or ".zoho.jp" in base:
            return "https://accounts.zoho.jp/oauth/v2/token"
        return "https://accounts.zoho.com/oauth/v2/token"

    async def _get_cloud_access_token(self, client: httpx.AsyncClient) -> str:
        """Exchange refresh token for a Zoho/ManageEngine Cloud OAuth2 access token."""
        if self._cached_access_token:
            return self._cached_access_token

        token_url = self._get_zoho_token_url()
        resp = await client.post(
            token_url,
            data={
                "refresh_token": self.settings.manageengine_refresh_token,
                "client_id": self.settings.manageengine_client_id,
                "client_secret": self.settings.manageengine_client_secret,
                "grant_type": "refresh_token",
            },
        )
        resp.raise_for_status()
        payload = resp.json()
        token = payload.get("access_token")
        if not token:
            raise ManageEngineAPIError("ManageEngine Cloud OAuth response missing access_token.")
        self._cached_access_token = str(token)
        return self._cached_access_token

    def _build_payload(self, request: TicketRequest, *, minimal: bool = False) -> dict[str, Any]:
        """Map canonical TicketRequest to ManageEngine ServiceDesk Plus v3 schema."""
        steps_text = (
            "\n".join(f"- {step}" for step in request.attempted_troubleshooting_steps)
            if request.attempted_troubleshooting_steps
            else "None"
        )
        full_description = (
            f"{request.description}\n\n"
            f"Requester: {request.requester}\n"
            f"Requested Category/Priority: {request.category} / {request.subcategory} ({request.priority})\n\n"
            f"Original User Message:\n{request.original_user_message}\n\n"
            f"Attempted Troubleshooting Steps:\n{steps_text}\n\n"
            f"Conversation Reference: {request.conversation_reference}"
        ).strip()

        req_body: dict[str, Any] = {
            "subject": request.subject,
            "description": full_description,
        }
        if not minimal:
            requester_id = request.requester
            if "@" not in requester_id and self.settings.manageengine_default_requester:
                requester_id = self.settings.manageengine_default_requester
            if requester_id and "@" in requester_id:
                req_body["requester"] = {"email_id": requester_id}
            if request.priority in _PRIORITY_MAP:
                req_body["priority"] = {"name": _PRIORITY_MAP[request.priority]}

        return {"request": req_body}

    async def create_ticket(self, request: TicketRequest) -> TicketResponse:
        """Create a support ticket in ManageEngine ServiceDesk Plus (Cloud or On-Premises)."""
        base_url = self.settings.manageengine_base_url.rstrip("/")
        endpoint = f"{base_url}/api/v3/requests"
        minimal_mode = False

        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            for attempt in range(self.max_retries + 1):
                try:
                    input_data = json.dumps(
                        self._build_payload(request, minimal=minimal_mode),
                        ensure_ascii=False,
                    )
                    headers: dict[str, str] = {"Accept": "application/vnd.manageengine.sdp.v3+json"}
                    if self.settings.manageengine_deployment_type == "cloud":
                        token = await self._get_cloud_access_token(client)
                        headers["Authorization"] = f"Zoho-oauthtoken {token}"
                    else:
                        headers["authtoken"] = self.settings.manageengine_api_key

                    resp = await client.post(
                        endpoint,
                        headers=headers,
                        data={"input_data": input_data},
                    )

                    if resp.status_code == 401 and self.settings.manageengine_deployment_type == "cloud":
                        self._cached_access_token = None
                        if attempt < self.max_retries:
                            continue

                    if resp.status_code == 429 and attempt < self.max_retries:
                        retry_after = int(resp.headers.get("Retry-After", "2"))
                        await asyncio.sleep(min(retry_after, 5))
                        continue

                    if resp.status_code == 400 and not minimal_mode and attempt < self.max_retries:
                        # Optional picklist/requester fields may not exist in the portal; retry with minimal payload
                        minimal_mode = True
                        continue

                    if resp.is_error:
                        err_detail = resp.text
                        try:
                            err_json = resp.json()
                            msgs = (err_json.get("response_status") or {}).get("messages")
                            if msgs:
                                err_detail = json.dumps(msgs, ensure_ascii=False)
                        except Exception:
                            pass
                        raise ManageEngineAPIError(f"HTTP {resp.status_code}: {err_detail}")

                    body = resp.json()
                    req_obj = body.get("request") or {}
                    ticket_id = req_obj.get("id")
                    if not ticket_id:
                        raise ManageEngineAPIError(
                            "ManageEngine response succeeded but did not contain a valid ticket ID."
                        )

                    status_name = (req_obj.get("status") or {}).get("name", "Open")
                    priority_name = (req_obj.get("priority") or {}).get("name", request.priority)
                    return TicketResponse(
                        success=True,
                        ticket_id=str(ticket_id),
                        subject=str(req_obj.get("subject") or request.subject),
                        status=str(status_name),
                        priority=str(priority_name),
                        is_simulated=False,
                        message=f"ManageEngine ticket {ticket_id} created successfully.",
                    )
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    if attempt < self.max_retries:
                        await asyncio.sleep(0.5 * (attempt + 1))
                        continue
                    logger.error("manageengine_transport_error", error=str(exc))
                    return TicketResponse(
                        success=False,
                        subject=request.subject,
                        status="Failed",
                        priority=request.priority,
                        is_simulated=False,
                        message="ManageEngine ServiceDesk Plus API is currently unreachable.",
                        error_detail=str(exc),
                    )
                except Exception as exc:
                    logger.error("manageengine_api_error", error=str(exc))
                    return TicketResponse(
                        success=False,
                        subject=request.subject,
                        status="Failed",
                        priority=request.priority,
                        is_simulated=False,
                        message="Failed to create ticket in ManageEngine ServiceDesk Plus.",
                        error_detail=str(exc),
                    )

        return TicketResponse(
            success=False,
            subject=request.subject,
            status="Failed",
            priority=request.priority,
            is_simulated=False,
            message="ManageEngine ticket creation exhausted retries.",
            error_detail="Max retries reached.",
        )
