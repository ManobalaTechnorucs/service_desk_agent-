"""Tests for bilingual ticket status inquiry and ManageEngine/Mock status lookup."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from api_clients.manageengine_client import ManageEngineClient
from config import Settings
from tests.test_conversation import _build_test_agent


@pytest.mark.asyncio
async def test_agent_ticket_status_inquiry_english_and_arabic(tmp_path: Path) -> None:
    agent = _build_test_agent(tmp_path)

    # Create a ticket first (draft -> confirm)
    draft_res = await agent.handle_message(
        user_id="u_stat",
        conversation_id="c_stat",
        message="SAP ERP error 503 cannot login",
    )
    assert draft_res.action_taken == "pending_ticket_confirmation"
    created = await agent.handle_message(
        user_id="u_stat",
        conversation_id="c_stat",
        message="Confirm & Send",
    )
    assert created.ticket is not None
    tid = created.ticket.ticket_id
    assert tid is not None

    # Ask status in English
    en_res = await agent.handle_message(
        user_id="u_stat",
        conversation_id="c_stat_2",
        message=f"What is the status of ticket {tid}?",
    )
    assert en_res.action_taken == "ticket_status_checked"
    assert tid in en_res.reply
    assert "Open (Simulated)" in en_res.reply

    # Ask status in Arabic
    ar_res = await agent.handle_message(
        user_id="u_stat",
        conversation_id="c_stat_3",
        message=f"ما هي حالة التذكرة رقم {tid}؟",
    )
    assert ar_res.action_taken == "ticket_status_checked"
    assert ar_res.preferred_language == "ar"
    assert tid in ar_res.reply

    # Ask "show my latest ticket" from a fresh conversation
    latest_res = await agent.handle_message(
        user_id="u_stat",
        conversation_id="c_stat_latest",
        message="show my latest ticket",
    )
    assert latest_res.action_taken == "ticket_status_checked"
    assert tid in latest_res.reply

    # Ask by mentioning the issue ("what happened to my SAP ERP issue?")
    by_issue_res = await agent.handle_message(
        user_id="u_stat",
        conversation_id="c_stat_by_issue",
        message="what happened to my SAP ERP issue?",
    )
    assert by_issue_res.action_taken == "ticket_status_checked"
    assert tid in by_issue_res.reply

    # Create a second similar ticket and verify both are listed
    await agent.handle_message(
        user_id="u_stat",
        conversation_id="c_stat_second",
        message="SAP ERP finance module error 403",
    )
    await agent.handle_message(
        user_id="u_stat",
        conversation_id="c_stat_second",
        message="Confirm & Send",
    )
    multi_res = await agent.handle_message(
        user_id="u_stat",
        conversation_id="c_stat_multi",
        message="what happened to my SAP ERP issue?",
    )
    assert multi_res.action_taken == "ticket_status_checked"
    assert multi_res.ticket is not None and len(multi_res.ticket.related_tickets) == 2
    assert "SIM-SD-1001" in multi_res.reply and "SIM-SD-1002" in multi_res.reply

    # Unknown ticket ID
    missing_res = await agent.handle_message(
        user_id="u_stat",
        conversation_id="c_stat_4",
        message="Check status of ticket SIM-SD-9999",
    )
    assert missing_res.action_taken == "ticket_status_checked"
    assert missing_res.ticket is not None and missing_res.ticket.success is False


@pytest.mark.asyncio
async def test_manageengine_get_ticket_status_by_display_id_fallback() -> None:
    settings = Settings(
        mock_ticketing_enabled=False,
        manageengine_deployment_type="cloud",
        manageengine_base_url="https://sdpondemand.manageengine.in",
        manageengine_client_id="cid",
        manageengine_client_secret="csec",
        manageengine_refresh_token="rtok",
    )
    client = ManageEngineClient(settings)

    oauth_resp = MagicMock()
    oauth_resp.status_code = 200
    oauth_resp.is_error = False
    oauth_resp.json.return_value = {"access_token": "tok"}

    direct_404 = MagicMock()
    direct_404.status_code = 404
    direct_404.is_error = True

    list_200 = MagicMock()
    list_200.status_code = 200
    list_200.is_error = False
    list_200.json.return_value = {
        "requests": [
            {
                "id": "40263000000343001",
                "display_id": "3",
                "subject": "System is slow at startup",
                "status": {"name": "Open"},
                "priority": {"name": "Medium"},
                "technician": {"name": "IT Support"},
            }
        ]
    }

    mock_http = AsyncMock()
    mock_http.__aenter__.return_value = mock_http
    mock_http.__aexit__.return_value = None
    mock_http.post.return_value = oauth_resp
    mock_http.get.side_effect = [direct_404, list_200]

    with patch("api_clients.manageengine_client.httpx.AsyncClient", return_value=mock_http):
        res = await client.get_ticket_status("#3")

    assert res.success is True
    assert res.ticket_id == "40263000000343001"
    assert res.status == "Open"
    assert res.technician == "IT Support"
