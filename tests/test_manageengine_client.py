"""Unit tests for ManageEngineClient (Cloud OAuth2, On-Premises, retries, and requester mapping)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from api_clients.manageengine_client import ManageEngineClient
from config import Settings
from schemas.ticket_schema import TicketRequest


def _make_response(status_code: int, body: dict) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.is_error = status_code >= 400
    resp.headers = {}
    resp.text = json.dumps(body)
    resp.json.return_value = body
    return resp


def test_regional_zoho_token_url_selection() -> None:
    s_in = Settings(manageengine_base_url="https://sdpondemand.manageengine.in", mock_ticketing_enabled=True)
    s_eu = Settings(manageengine_base_url="https://sdpondemand.manageengine.eu", mock_ticketing_enabled=True)
    s_com = Settings(manageengine_base_url="https://sdpondemand.manageengine.com", mock_ticketing_enabled=True)

    assert ManageEngineClient(s_in)._get_zoho_token_url() == "https://accounts.zoho.in/oauth/v2/token"
    assert ManageEngineClient(s_eu)._get_zoho_token_url() == "https://accounts.zoho.eu/oauth/v2/token"
    assert ManageEngineClient(s_com)._get_zoho_token_url() == "https://accounts.zoho.com/oauth/v2/token"


@pytest.mark.asyncio
async def test_cloud_ticket_creation_and_requester_mapping() -> None:
    settings = Settings(
        mock_ticketing_enabled=False,
        manageengine_deployment_type="cloud",
        manageengine_base_url="https://sdpondemand.manageengine.in",
        manageengine_client_id="cid",
        manageengine_client_secret="csec",
        manageengine_refresh_token="rtok",
        manageengine_default_requester="fallback@company.local",
    )
    client = ManageEngineClient(settings)

    oauth_resp = _make_response(200, {"access_token": "acc-123"})
    create_resp = _make_response(
        201,
        {
            "request": {
                "id": "40263000000999001",
                "subject": "Laptop slow",
                "status": {"name": "Open"},
                "priority": {"name": "Medium"},
            }
        },
    )

    mock_http = AsyncMock()
    mock_http.__aenter__.return_value = mock_http
    mock_http.__aexit__.return_value = None
    mock_http.post.side_effect = [oauth_resp, create_resp]

    req = TicketRequest(
        subject="Laptop slow",
        description="Laptop freezes",
        requester="local_employee_01",
        priority="Medium",
    )
    with patch("api_clients.manageengine_client.httpx.AsyncClient", return_value=mock_http):
        res = await client.create_ticket(req)

    assert res.success is True
    assert res.ticket_id == "40263000000999001"
    assert res.is_simulated is False
    # Verify requester was mapped to fallback@company.local
    posted_data = json.loads(mock_http.post.call_args_list[1].kwargs["data"]["input_data"])
    assert posted_data["request"]["requester"]["email_id"] == "fallback@company.local"


@pytest.mark.asyncio
async def test_on_premises_uses_authtoken_and_minimal_retry_on_400() -> None:
    settings = Settings(
        mock_ticketing_enabled=False,
        manageengine_deployment_type="on_premises",
        manageengine_base_url="https://servicedesk.company.local",
        manageengine_api_key="tech-key-999",
    )
    client = ManageEngineClient(settings)

    err_400 = _make_response(
        400,
        {"response_status": {"messages": [{"status_code": 4001, "field": "priority", "type": "failed"}]}},
    )
    ok_201 = _make_response(
        201,
        {"request": {"id": "7788", "subject": "VPN issue", "status": {"name": "Open"}}},
    )

    mock_http = AsyncMock()
    mock_http.__aenter__.return_value = mock_http
    mock_http.__aexit__.return_value = None
    mock_http.post.side_effect = [err_400, ok_201]

    req = TicketRequest(
        subject="VPN issue",
        description="Cannot connect",
        requester="alice@company.local",
        priority="Medium",
    )
    with patch("api_clients.manageengine_client.httpx.AsyncClient", return_value=mock_http):
        res = await client.create_ticket(req)

    assert res.success is True
    assert res.ticket_id == "7788"
    assert mock_http.post.call_args_list[0].kwargs["headers"]["authtoken"] == "tech-key-999"


@pytest.mark.asyncio
async def test_transport_timeout_returns_failure_without_fabricating_id() -> None:
    settings = Settings(
        mock_ticketing_enabled=False,
        manageengine_deployment_type="on_premises",
        manageengine_base_url="https://servicedesk.company.local",
        manageengine_api_key="tech-key-999",
    )
    client = ManageEngineClient(settings, max_retries=0)

    mock_http = AsyncMock()
    mock_http.__aenter__.return_value = mock_http
    mock_http.__aexit__.return_value = None
    mock_http.post.side_effect = httpx.TimeoutException("Timed out")

    req = TicketRequest(subject="Test", description="Test desc", requester="alice@company.local")
    with patch("api_clients.manageengine_client.httpx.AsyncClient", return_value=mock_http):
        res = await client.create_ticket(req)

    assert res.success is False
    assert res.ticket_id is None
