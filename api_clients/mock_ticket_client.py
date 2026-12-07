"""Simulated ManageEngine ServiceDesk Plus ticket client for local development and testing."""

from __future__ import annotations

import itertools
from datetime import datetime, timezone

import structlog

from schemas.ticket_schema import TicketRequest, TicketResponse

logger = structlog.get_logger(__name__)


class MockTicketClient:
    """In-memory mock ticketing service that clearly marks all tickets as simulated."""

    def __init__(self, simulate_failure: bool = False) -> None:
        self._counter = itertools.count(1001)
        self._tickets_by_idempotency: dict[str, TicketResponse] = {}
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

        logger.info(
            "mock_ticket_created",
            ticket_id=ticket_id,
            requester=request.requester,
            category=request.category,
            priority=request.priority,
        )
        return response
