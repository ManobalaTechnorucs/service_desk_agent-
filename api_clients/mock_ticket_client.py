"""Simulated ManageEngine ServiceDesk Plus ticket client for local development and testing."""

from __future__ import annotations

import itertools
from datetime import datetime, timezone

import structlog

# pyrefly: ignore[missing-import]
from schemas.ticket_schema import TicketRequest, TicketResponse

logger = structlog.get_logger(__name__)


class MockTicketClient:
    """In-memory mock ticketing service that clearly marks all tickets as simulated."""

    def __init__(self, simulate_failure: bool = False) -> None:
        self._counter = itertools.count(1001)
        self._tickets_by_idempotency: dict[str, TicketResponse] = {}
        self._tickets_by_id: dict[str, TicketResponse] = {}
        self.simulate_failure = simulate_failure

    async def create_ticket(self, request: TicketRequest) -> TicketResponse:
        """Create a simulated support ticket or return existing duplicate if idempotency key matches."""
        if self.simulate_failure:
            logger.error("mock_ticketing_simulated_failure", requester=request.requester)
            return TicketResponse(
                success=False,
                subject=request.subject,
                status="Failed",
                priority=request.priority,
                is_simulated=True,
                message="Simulated ManageEngine API outage.",
                error_detail="ManageEngine ServiceDesk Plus API is currently unreachable (simulated).",
            )

        if request.idempotency_key and request.idempotency_key in self._tickets_by_idempotency:
            existing = self._tickets_by_idempotency[request.idempotency_key]
            logger.info(
                "mock_ticket_duplicate_prevented",
                ticket_id=existing.ticket_id,
                idempotency_key=request.idempotency_key,
            )
            return existing.model_copy(update={"is_duplicate": True})

        ticket_num = next(self._counter)
        ticket_id = f"SIM-SD-{ticket_num}"
        response = TicketResponse(
            success=True,
            ticket_id=ticket_id,
            subject=request.subject,
            status="Open (Simulated)",
            priority=request.priority,
            is_simulated=True,
            is_duplicate=False,
            message=f"Simulated support ticket {ticket_id} created successfully.",
            created_at=datetime.now(timezone.utc),
        )
        if request.idempotency_key:
            self._tickets_by_idempotency[request.idempotency_key] = response
        self._tickets_by_id[ticket_id.upper()] = response

        logger.info(
            "mock_ticket_created",
            ticket_id=ticket_id,
            requester=request.requester,
            category=request.category,
            priority=request.priority,
        )
        return response

    async def get_ticket_status(self, ticket_id: str) -> TicketResponse:
        """Look up a simulated ticket by ID."""
        if self.simulate_failure:
            return TicketResponse(
                success=False,
                ticket_id=ticket_id,
                status="Unknown",
                is_simulated=True,
                message="Simulated ManageEngine API outage.",
                error_detail="ManageEngine ServiceDesk Plus API is currently unreachable (simulated).",
            )
        found = self._tickets_by_id.get(ticket_id.strip().upper())
        if found is None:
            return TicketResponse(
                success=False,
                ticket_id=ticket_id,
                status="Not Found",
                is_simulated=True,
                message=f"No simulated ticket found with ID {ticket_id}.",
                error_detail="Ticket ID not found.",
            )
        return found

    async def get_latest_ticket(self, requester: str = "") -> TicketResponse:
        """Return the most recently created simulated ticket."""
        if not self._tickets_by_id:
            return TicketResponse(
                success=False,
                status="Not Found",
                is_simulated=True,
                message="No simulated tickets have been created yet.",
                error_detail="No tickets found.",
            )
        return list(self._tickets_by_id.values())[-1]

    async def find_ticket_by_issue(self, issue_query: str, requester: str = "") -> TicketResponse:
        """Find the best matching simulated ticket by keyword overlap on subject/description."""
        if not self._tickets_by_id:
            return TicketResponse(
                success=False,
                status="Not Found",
                is_simulated=True,
                message="No simulated tickets have been created yet.",
                error_detail="No tickets found.",
            )
        stop = {"what", "happened", "to", "my", "the", "with", "about", "on", "any", "update", "status", "of", "issue", "problem", "ticket", "request", "is", "for", "in"}
        q_tokens = {w for w in issue_query.lower().split() if len(w) > 2 and w not in stop}
        scored: list[tuple[int, int, TicketResponse]] = []
        for idx, t in enumerate(self._tickets_by_id.values()):
            haystack = f"{t.subject} {t.message}".lower()
            score = sum(1 for tok in q_tokens if tok in haystack)
            if score > 0:
                scored.append((score, idx, t))
        if not scored:
            return TicketResponse(
                success=False,
                status="Not Found",
                is_simulated=True,
                message="No matching ticket was found for that issue.",
                error_detail="No matching ticket found.",
            )
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        top_matches = [item[2] for item in scored[:3]]
        primary = top_matches[0]
        if len(top_matches) > 1:
            return primary.model_copy(update={"related_tickets": top_matches})
        return primary
