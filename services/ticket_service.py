"""Ticket creation service enforcing validation, duplicate prevention, and audit logging."""

from __future__ import annotations

import hashlib
from typing import Protocol

import structlog

from schemas.ticket_schema import TicketRequest, TicketResponse
from security.sanitizer import redact_sensitive_data

logger = structlog.get_logger(__name__)


class TicketClientProtocol(Protocol):
    async def create_ticket(self, request: TicketRequest) -> TicketResponse: ...


def compute_issue_idempotency_key(
    requester: str,
    conversation_reference: str,
    subject: str,
) -> str:
    """Compute a deterministic idempotency key to prevent duplicate tickets."""
    raw = f"{requester.strip().lower()}::{conversation_reference.strip()}::{subject.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class TicketService:
    """Business layer for validated, idempotent support ticket creation."""

    def __init__(self, client: TicketClientProtocol) -> None:
        self.client = client
        self._recent_tickets: dict[str, TicketResponse] = {}

    async def create_support_ticket(self, request: TicketRequest) -> TicketResponse:
        """Validate requester, mandatory fields, and duplicates before calling ticketing client."""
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
            request.subject,
        )
        enriched_request = request.model_copy(
            update={
                "idempotency_key": idem_key,
                "subject": redact_sensitive_data(request.subject),
                "description": redact_sensitive_data(request.description),
                "original_user_message": redact_sensitive_data(request.original_user_message),
            }
        )

        if idem_key in self._recent_tickets:
            existing = self._recent_tickets[idem_key]
            logger.info(
                "audit_ticket_duplicate_blocked",
                requester=request.requester,
                ticket_id=existing.ticket_id,
                idempotency_key=idem_key,
            )
            return existing.model_copy(update={"is_duplicate": True})

        response = await self.client.create_ticket(enriched_request)

        # Never fabricate a ticket ID or report success if ticket_id is missing
        if response.success and not response.ticket_id:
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
            self._recent_tickets[idem_key] = response
            logger.info(
                "audit_ticket_created",
                ticket_id=response.ticket_id,
                requester=request.requester,
                is_simulated=response.is_simulated,
                category=request.category,
                priority=request.priority,
            )
        else:
            logger.error(
                "audit_ticket_creation_failed",
                requester=request.requester,
                error=response.error_detail,
            )

        return response
