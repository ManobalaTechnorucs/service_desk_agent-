"""Ticket creation service enforcing validation, duplicate prevention, and audit logging."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timezone
from typing import Protocol

import structlog

from observability.metrics import metrics_collector
from schemas.ticket_schema import (
    TicketDraft,
    TicketLifecycleState,
    TicketRequest,
    TicketResponse,
)
from security.sanitizer import redact_sensitive_data

logger = structlog.get_logger(__name__)


class TicketClientProtocol(Protocol):
    async def create_ticket(self, request: TicketRequest) -> TicketResponse: ...
    async def get_ticket_status(self, ticket_id: str) -> TicketResponse: ...
    async def get_latest_ticket(self, requester: str = "") -> TicketResponse: ...
    async def find_ticket_by_issue(self, issue_query: str, requester: str = "") -> TicketResponse: ...


def compute_issue_idempotency_key(
    requester: str,
    conversation_reference: str,
    subject: str,
) -> str:
    """Compute a deterministic idempotency key to prevent duplicate tickets."""
    raw = f"{requester.strip().lower()}::{conversation_reference.strip()}::{subject.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class TicketService:
    """Business layer for validated, confirmation-gated, idempotent support ticket creation."""

    def __init__(self, client: TicketClientProtocol) -> None:
        self.client = client
        self._recent_tickets: dict[str, TicketResponse] = {}
        self._submission_locks: dict[str, asyncio.Lock] = {}

    def _get_lock(self, key: str) -> asyncio.Lock:
        lock = self._submission_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._submission_locks[key] = lock
        return lock

    async def create_support_ticket(
        self,
        request: TicketRequest,
        *,
        confirmed_draft: TicketDraft | None = None,
    ) -> TicketResponse:
        """Enforce mandatory user confirmation, requester validation, and idempotency."""
        if confirmed_draft is None:
            logger.warning("audit_ticket_blocked_no_confirmation", requester=request.requester)
            return TicketResponse(
                success=False,
                subject=request.subject,
                status="Rejected",
                priority=request.priority,
                message="Ticket creation blocked: explicit user confirmation is required.",
                error_detail="Missing confirmed ticket draft.",
            )

        if confirmed_draft.lifecycle_state != TicketLifecycleState.CONFIRMED:
            logger.warning(
                "audit_ticket_blocked_invalid_state",
                state=confirmed_draft.lifecycle_state.value,
                requester=request.requester,
            )
            return TicketResponse(
                success=False,
                subject=request.subject,
                status="Rejected",
                priority=request.priority,
                message="Ticket creation blocked: draft is not in CONFIRMED state.",
                error_detail=f"Invalid lifecycle state: {confirmed_draft.lifecycle_state.value}",
            )

        if confirmed_draft.confirmed_version != confirmed_draft.version:
            logger.warning("audit_ticket_blocked_stale_version", requester=request.requester)
            return TicketResponse(
                success=False,
                subject=request.subject,
                status="Rejected",
                priority=request.priority,
                message="Ticket creation blocked: draft was modified after confirmation.",
                error_detail="Confirmation version mismatch.",
            )

        if confirmed_draft.expires_at < datetime.now(timezone.utc):
            logger.warning("audit_ticket_blocked_expired", requester=request.requester)
            return TicketResponse(
                success=False,
                subject=request.subject,
                status="Expired",
                priority=request.priority,
                message="Ticket confirmation expired. Please review and confirm again.",
                error_detail="Confirmation expired.",
            )

        if not request.requester or request.requester.strip().lower() in {"", "anonymous", "unknown"}:
            return TicketResponse(
                success=False,
                subject=request.subject,
                status="Rejected",
                priority=request.priority,
                message="Authenticated requester identity is required before creating a ticket.",
                error_detail="Invalid or missing requester identity.",
            )

        idem_key = request.idempotency_key or compute_issue_idempotency_key(
            request.requester,
            request.conversation_reference,
            f"{confirmed_draft.draft_id}:v{confirmed_draft.version}",
        )
        enriched_request = request.model_copy(
            update={
                "idempotency_key": idem_key,
                "subject": redact_sensitive_data(request.subject),
                "description": redact_sensitive_data(request.description),
                "original_user_message": redact_sensitive_data(request.original_user_message),
            }
        )

        lock = self._get_lock(idem_key)
        async with lock:
            if idem_key in self._recent_tickets:
                existing = self._recent_tickets[idem_key]
                metrics_collector.record_ticket_outcome(success=True, duplicate=True)
                logger.info(
                    "audit_ticket_duplicate_blocked",
                    requester=request.requester,
                    ticket_id=existing.ticket_id,
                    idempotency_key=idem_key,
                )
                return existing.model_copy(update={"is_duplicate": True})

            confirmed_draft.lifecycle_state = TicketLifecycleState.SUBMITTING
            response = await self.client.create_ticket(enriched_request)

            # Never fabricate a ticket ID or report success if ticket_id is missing
            if response.success and not response.ticket_id:
                confirmed_draft.lifecycle_state = TicketLifecycleState.FAILED
                logger.error("audit_ticket_missing_id", requester=request.requester)
                return TicketResponse(
                    success=False,
                    subject=request.subject,
                    status="Failed",
                    priority=request.priority,
                    is_simulated=response.is_simulated,
                    message="Ticketing backend did not return a valid ticket ID.",
                    error_detail="Missing ticket_id in backend response.",
                )

            if response.success:
                confirmed_draft.lifecycle_state = TicketLifecycleState.CREATED
                self._recent_tickets[idem_key] = response
                metrics_collector.record_ticket_outcome(success=True)
                logger.info(
                    "audit_ticket_created",
                    ticket_id=response.ticket_id,
                    requester=request.requester,
                    is_simulated=response.is_simulated,
                    category=request.category,
                    priority=request.priority,
                )
            else:
                confirmed_draft.lifecycle_state = TicketLifecycleState.FAILED
                metrics_collector.record_ticket_outcome(success=False)
                logger.error(
                    "audit_ticket_creation_failed",
                    requester=request.requester,
                    error=response.error_detail,
                )

            return response

    async def get_ticket_status(self, ticket_id: str) -> TicketResponse:
        """Retrieve ticket status from the configured ticketing backend."""
        clean_id = ticket_id.strip()
        if not clean_id:
            return TicketResponse(
                success=False,
                status="Invalid",
                message="Ticket ID cannot be empty.",
                error_detail="Missing ticket_id.",
            )
        return await self.client.get_ticket_status(clean_id)

    async def get_latest_ticket(self, requester: str = "") -> TicketResponse:
        """Retrieve the user's most recent ticket from the configured ticketing backend."""
        return await self.client.get_latest_ticket(requester)

    async def find_ticket_by_issue(self, issue_query: str, requester: str = "") -> TicketResponse:
        """Find a matching ticket by issue keywords."""
        return await self.client.find_ticket_by_issue(issue_query, requester)
