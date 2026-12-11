"""ManageEngine ServiceDesk Plus API client supporting Cloud and On-Premises deployments."""

from __future__ import annotations

import asyncio
import json
import random
import time
from typing import Any

import httpx
import structlog

from config import Settings
from observability.metrics import metrics_collector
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


class ManageEngineAuthError(ManageEngineAPIError):
    """Raised when OAuth refresh token or API key authentication fails."""


class ManageEngineClient:
    """Dedicated ManageEngine ServiceDesk Plus REST v3 API client with locked OAuth caching."""

    def __init__(
        self,
        settings: Settings,
        *,
        timeout_seconds: float | None = None,
        max_retries: int = 2,
    ) -> None:
        self.settings = settings
        self.timeout_seconds = timeout_seconds or settings.http_timeout_seconds
        self.max_retries = max_retries
        self._cached_access_token: str | None = None
        self._token_expires_at: float = 0.0
        self._token_lock = asyncio.Lock()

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
        """Exchange refresh token for a Zoho/ManageEngine Cloud OAuth2 access token with expiry & lock."""
        now = time.monotonic()
        if self._cached_access_token and now < self._token_expires_at:
            return self._cached_access_token

        async with self._token_lock:
            now = time.monotonic()
            if self._cached_access_token and now < self._token_expires_at:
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
            if resp.is_error:
                raise ManageEngineAuthError(f"OAuth token refresh failed (HTTP {resp.status_code}).")
            payload = resp.json()
            if "error" in payload:
                raise ManageEngineAuthError(f"OAuth token refresh error: {payload.get('error')}")
            token = payload.get("access_token")
            if not token:
                raise ManageEngineAuthError("ManageEngine Cloud OAuth response missing access_token.")
            expires_in = int(payload.get("expires_in", 3600) or 3600)
            # Refresh 60s before actual expiration
            self._token_expires_at = time.monotonic() + max(60, expires_in - 60)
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

    async def _find_existing_ticket_by_subject(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        subject: str,
    ) -> TicketResponse | None:
        """Check ManageEngine after a timeout to prevent duplicate creation if the request succeeded."""
        try:
            base_url = self.settings.manageengine_base_url.rstrip("/")
            resp = await client.get(f"{base_url}/api/v3/requests", headers=headers)
            if resp.is_error:
                return None
            for req_obj in resp.json().get("requests") or []:
                if str(req_obj.get("subject") or "").strip().lower() == subject.strip().lower():
                    status_name = (req_obj.get("status") or {}).get("name", "Open")
                    priority_name = (req_obj.get("priority") or {}).get("name") or "Medium"
                    return TicketResponse(
                        success=True,
                        ticket_id=str(req_obj["id"]),
                        subject=str(req_obj.get("subject") or subject),
                        status=str(status_name),
                        priority=str(priority_name),
                        is_simulated=False,
                        is_duplicate=True,
                        message=f"Verified existing ManageEngine ticket {req_obj['id']} after timeout.",
                    )
        except Exception:
            return None
        return None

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
                        self._token_expires_at = 0.0
                        if attempt < self.max_retries:
                            continue

                    if resp.status_code in {429, 502, 503, 504} and attempt < self.max_retries:
                        retry_after = int(resp.headers.get("Retry-After", "0") or 0)
                        backoff = retry_after if retry_after > 0 else (0.5 * (2**attempt) + random.uniform(0.05, 0.3))
                        await asyncio.sleep(min(backoff, 5.0))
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
                    metrics_collector.record_external_api(success=True)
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
                    # Verify whether the ticket was already created before retrying
                    existing = await self._find_existing_ticket_by_subject(client, headers, request.subject)
                    if existing is not None:
                        metrics_collector.record_external_api(success=True)
                        return existing
                    if attempt < self.max_retries:
                        await asyncio.sleep(0.5 * (2**attempt) + random.uniform(0.05, 0.25))
                        continue
                    metrics_collector.record_external_api(success=False)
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
                    metrics_collector.record_external_api(success=False)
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

    async def get_ticket_status(self, ticket_id: str) -> TicketResponse:
        """Fetch live ticket status from ManageEngine ServiceDesk Plus by request ID or display_id."""
        clean_id = ticket_id.strip().lstrip("#")
        base_url = self.settings.manageengine_base_url.rstrip("/")

        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            for attempt in range(self.max_retries + 1):
                try:
                    headers: dict[str, str] = {"Accept": "application/vnd.manageengine.sdp.v3+json"}
                    if self.settings.manageengine_deployment_type == "cloud":
                        token = await self._get_cloud_access_token(client)
                        headers["Authorization"] = f"Zoho-oauthtoken {token}"
                    else:
                        headers["authtoken"] = self.settings.manageengine_api_key

                    # 1. Try direct lookup by internal request ID
                    resp = await client.get(f"{base_url}/api/v3/requests/{clean_id}", headers=headers)
                    if resp.status_code == 401 and self.settings.manageengine_deployment_type == "cloud":
                        self._cached_access_token = None
                        if attempt < self.max_retries:
                            continue
                                
                    req_obj: dict[str, Any] | None = None
                    if not resp.is_error:
                        req_obj = resp.json().get("request")
                    else:
                        # 2. Fallback: look up by short display_id (e.g., "3" or "4") in requests list
                        list_resp = await client.get(f"{base_url}/api/v3/requests", headers=headers)
                        if not list_resp.is_error:
                            for item in list_resp.json().get("requests") or []:
                                if str(item.get("display_id", "")) == clean_id or str(item.get("id", "")) == clean_id:
                                    req_obj = item
                                    break

                    if not req_obj:
                        return TicketResponse(
                            success=False,
                            ticket_id=clean_id,
                            status="Not Found",
                            is_simulated=False,
                            message=f"Ticket {clean_id} was not found in ManageEngine ServiceDesk Plus.",
                            error_detail="Ticket not found.",
                        )

                    status_name = (req_obj.get("status") or {}).get("name", "Open")
                    priority_name = (req_obj.get("priority") or {}).get("name") or "Unassigned"
                    tech_name = (req_obj.get("technician") or {}).get("name") or "Unassigned"
                    return TicketResponse(
                        success=True,
                        ticket_id=str(req_obj.get("id") or clean_id),
                        subject=str(req_obj.get("subject") or ""),
                        status=str(status_name),
                        priority=str(priority_name),
                        technician=str(tech_name),
                        is_simulated=False,
                        message=f"Ticket {clean_id} status is {status_name}.",
                    )
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    # Verify whether the ticket was already created before retrying
                    existing = await self._find_existing_ticket_by_subject(client, headers, request.subject)
                    if existing is not None:
                        return existing
                    if attempt < self.max_retries:
                        await asyncio.sleep(0.5 * (attempt + 1))
                        continue
                    return TicketResponse(
                        success=False,
                        ticket_id=clean_id,
                        status="Unavailable",
                        is_simulated=False,
                        message="ManageEngine ServiceDesk Plus API is currently unreachable.",
                        error_detail=str(exc),
                    )
                except Exception as exc:
                    return TicketResponse(
                        success=False,
                        ticket_id=clean_id,
                        status="Error",
                        is_simulated=False,
                        message="Failed to retrieve ticket status from ManageEngine.",
                        error_detail=str(exc),
                    )

        return TicketResponse(
            success=False,
            ticket_id=clean_id,
            status="Error",
            is_simulated=False,
            message="Failed to retrieve ticket status after retries.",
            error_detail="Max retries reached.",
        )

    async def get_latest_ticket(self, requester: str = "") -> TicketResponse:
        """Fetch the most recent ticket from ManageEngine ServiceDesk Plus."""
        base_url = self.settings.manageengine_base_url.rstrip("/")
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            try:
                headers: dict[str, str] = {"Accept": "application/vnd.manageengine.sdp.v3+json"}
                if self.settings.manageengine_deployment_type == "cloud":
                    token = await self._get_cloud_access_token(client)
                    headers["Authorization"] = f"Zoho-oauthtoken {token}"
                else:
                    headers["authtoken"] = self.settings.manageengine_api_key

                list_resp = await client.get(f"{base_url}/api/v3/requests", headers=headers)
                if list_resp.is_error:
                    return TicketResponse(
                        success=False,
                        status="Error",
                        is_simulated=False,
                        message="Could not retrieve recent tickets from ManageEngine.",
                        error_detail=f"HTTP {list_resp.status_code}",
                    )
                reqs = list_resp.json().get("requests") or []
                if not reqs:
                    return TicketResponse(
                        success=False,
                        status="Not Found",
                        is_simulated=False,
                        message="No tickets were found in ManageEngine ServiceDesk Plus.",
                        error_detail="No tickets found.",
                    )
                if requester and "@" in requester:
                    matching = [
                        r
                        for r in reqs
                        if str((r.get("requester") or {}).get("email_id") or "").lower() == requester.lower()
                    ]
                    if matching:
                        reqs = matching
                # Requests are returned newest-first or by highest ID
                latest = sorted(reqs, key=lambda r: int(r.get("id") or 0), reverse=True)[0]
                status_name = (latest.get("status") or {}).get("name", "Open")
                priority_name = (latest.get("priority") or {}).get("name") or "Unassigned"
                tech_name = (latest.get("technician") or {}).get("name") or "Unassigned"
                return TicketResponse(
                    success=True,
                    ticket_id=str(latest.get("id") or ""),
                    subject=str(latest.get("subject") or ""),
                    status=str(status_name),
                    priority=str(priority_name),
                    technician=str(tech_name),
                    is_simulated=False,
                    message=f"Latest ticket {latest.get('id')} status is {status_name}.",
                )
            except Exception as exc:
                return TicketResponse(
                    success=False,
                    status="Error",
                    is_simulated=False,
                    message="Failed to retrieve latest ticket from ManageEngine.",
                    error_detail=str(exc),
                )

    async def find_ticket_by_issue(self, issue_query: str, requester: str = "") -> TicketResponse:
        """Find the best matching ManageEngine ticket by matching issue keywords against subject/description."""
        import re as _re

        stop = {
            "what", "happened", "to", "my", "the", "with", "about", "on", "any",
            "update", "status", "of", "issue", "problem", "ticket", "request",
            "is", "for", "in", "show", "check", "tell", "me",
            "ماذا", "حدث", "في", "مشكلة", "حالة", "تذكرة", "التذكرة", "شو", "صار",
        }
        q_tokens = {
            t for t in _re.findall(r"[A-Za-z0-9]+|[\u0600-\u06FF]+", issue_query.lower())
            if len(t) > 2 and t not in stop
        }
        if not q_tokens:
            return await self.get_latest_ticket(requester)

        base_url = self.settings.manageengine_base_url.rstrip("/")
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            try:
                headers: dict[str, str] = {"Accept": "application/vnd.manageengine.sdp.v3+json"}
                if self.settings.manageengine_deployment_type == "cloud":
                    token = await self._get_cloud_access_token(client)
                    headers["Authorization"] = f"Zoho-oauthtoken {token}"
                else:
                    headers["authtoken"] = self.settings.manageengine_api_key

                list_resp = await client.get(f"{base_url}/api/v3/requests", headers=headers)
                if list_resp.is_error:
                    return TicketResponse(
                        success=False,
                        status="Error",
                        is_simulated=False,
                        message="Could not search tickets in ManageEngine.",
                        error_detail=f"HTTP {list_resp.status_code}",
                    )
                reqs = list_resp.json().get("requests") or []
                if requester and "@" in requester:
                    matching = [
                        r for r in reqs
                        if str((r.get("requester") or {}).get("email_id") or "").lower() == requester.lower()
                    ]
                    if matching:
                        reqs = matching

                scored: list[tuple[int, int, dict[str, Any]]] = []
                for r in sorted(reqs, key=lambda item: int(item.get("id") or 0), reverse=True):
                    text = f"{r.get('subject') or ''} {r.get('short_description') or ''}".lower()
                    score = sum(1 for tok in q_tokens if tok in text)
                    if score > 0:
                        scored.append((score, int(r.get("id") or 0), r))

                if not scored:
                    return TicketResponse(
                        success=False,
                        status="Not Found",
                        is_simulated=False,
                        message="No matching ticket was found for that issue in ManageEngine.",
                        error_detail="No matching ticket found.",
                    )

                scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
                matches: list[TicketResponse] = []
                for _, _, req_item in scored[:3]:
                    status_name = (req_item.get("status") or {}).get("name", "Open")
                    priority_name = (req_item.get("priority") or {}).get("name") or "Unassigned"
                    tech_name = (req_item.get("technician") or {}).get("name") or "Unassigned"
                    matches.append(
                        TicketResponse(
                            success=True,
                            ticket_id=str(req_item.get("id") or ""),
                            subject=str(req_item.get("subject") or ""),
                            status=str(status_name),
                            priority=str(priority_name),
                            technician=str(tech_name),
                            is_simulated=False,
                            message=f"Ticket {req_item.get('id')} status is {status_name}.",
                        )
                    )

                primary = matches[0]
                if len(matches) > 1:
                    return primary.model_copy(update={"related_tickets": matches})
                return primary
            except Exception as exc:
                return TicketResponse(
                    success=False,
                    status="Error",
                    is_simulated=False,
                    message="Failed to search tickets in ManageEngine.",
                    error_detail=str(exc),
                )
