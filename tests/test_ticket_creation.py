"""Tests for mock ticket creation, duplicate prevention, validation, and ManageEngine error handling."""

from __future__ import annotations

import pytest

from api_clients.mock_ticket_client import MockTicketClient
from schemas.ticket_schema import TicketRequest
from services.ticket_service import TicketService


@pytest.mark.asyncio
async def test_mock_ticket_creation_is_clearly_simulated() -> None:
    service = TicketService(MockTicketClient())
    req = TicketRequest(
        subject="SAP ERP error 503",
        description="User cannot access SAP ERP.",
        requester="alice@company.local",
        conversation_reference="conv-1",
    )
    resp = await service.create_support_ticket(req)
    assert resp.success is True
    assert resp.is_simulated is True
    assert resp.ticket_id is not None and resp.ticket_id.startswith("SIM-SD-")
    assert "Simulated" in resp.status


@pytest.mark.asyncio
async def test_duplicate_ticket_prevention_with_idempotency() -> None:
    service = TicketService(MockTicketClient())
    req = TicketRequest(
        subject="Laptop freezing",
        description="Laptop freezes often.",
        requester="bob@company.local",
        conversation_reference="conv-2",
    )
    first = await service.create_support_ticket(req)
    second = await service.create_support_ticket(req)

    assert first.success is True
    assert second.success is True
    assert first.ticket_id == second.ticket_id
    assert second.is_duplicate is True


@pytest.mark.asyncio
async def test_invalid_requester_is_rejected() -> None:
    service = TicketService(MockTicketClient())
    req = TicketRequest(
        subject="Laptop freezing",
        description="Laptop freezes often.",
        requester="anonymous",
        conversation_reference="conv-3",
    )
    resp = await service.create_support_ticket(req)
    assert resp.success is False
    assert resp.ticket_id is None


@pytest.mark.asyncio
async def test_manageengine_failure_does_not_fabricate_ticket_id() -> None:
    service = TicketService(MockTicketClient(simulate_failure=True))
    req = TicketRequest(
        subject="VPN down",
        description="VPN client fails to connect.",
        requester="carol@company.local",
        conversation_reference="conv-4",
    )
    resp = await service.create_support_ticket(req)
    assert resp.success is False
    assert resp.ticket_id is None
