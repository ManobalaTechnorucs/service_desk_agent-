"""Tests for OAuth locking, Stack Exchange TTL cache/PII guard, SQLite retention, and /ready /metrics."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import main as app_main
from api_clients.manageengine_client import ManageEngineAuthError, ManageEngineClient
from api_clients.stackexchange_client import StackExchangeClient
from config import Settings
from database.conversation_store import ConversationStore
from schemas.issue_schema import ConversationState
from tests.test_conversation import _build_test_agent


@pytest.mark.asyncio
async def test_manageengine_concurrent_oauth_refresh_uses_single_call() -> None:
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
    oauth_resp.is_error = False
    oauth_resp.json.return_value = {"access_token": "tok-once", "expires_in": 3600}

    mock_http = AsyncMock()
    mock_http.post.return_value = oauth_resp

    tokens = await asyncio.gather(*(client._get_cloud_access_token(mock_http) for _ in range(5)))
    assert all(t == "tok-once" for t in tokens)
    assert mock_http.post.call_count == 1


@pytest.mark.asyncio
async def test_manageengine_invalid_refresh_token_raises_auth_error() -> None:
    settings = Settings(
        mock_ticketing_enabled=False,
        manageengine_deployment_type="cloud",
        manageengine_base_url="https://sdpondemand.manageengine.in",
        manageengine_client_id="cid",
        manageengine_client_secret="csec",
        manageengine_refresh_token="revoked-tok",
    )
    client = ManageEngineClient(settings)

    bad_resp = MagicMock()
    bad_resp.is_error = False
    bad_resp.json.return_value = {"error": "invalid_grant"}

    mock_http = AsyncMock()
    mock_http.post.return_value = bad_resp

    with pytest.raises(ManageEngineAuthError):
        await client._get_cloud_access_token(mock_http)


def test_stackexchange_cache_and_pii_guard() -> None:
    se = StackExchangeClient(cache_ttl_seconds=60)
    # Query containing sensitive secret must be blocked before any network call
    assert se.search_solutions("password=MySecret123 laptop slow") == []

    search_resp = MagicMock()
    search_resp.raise_for_status.return_value = None
    search_resp.json.return_value = {
        "items": [
            {
                "question_id": 111,
                "title": "Fix DNS",
                "link": "https://superuser.com/questions/111",
                "tags": ["dns"],
                "body": "<p>DNS fails</p>",
                "accepted_answer_id": 222,
            }
        ]
    }
    ans_resp = MagicMock()
    ans_resp.raise_for_status.return_value = None
    ans_resp.json.return_value = {
        "items": [{"answer_id": 222, "question_id": 111, "is_accepted": True, "score": 5, "body": "<p>1. Flush DNS</p>"}]
    }
    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.__exit__.return_value = None
    mock_client.get.side_effect = [search_resp, ans_resp]

    with patch("api_clients.stackexchange_client.httpx.Client", return_value=mock_client):
        r1 = se.search_solutions("flush dns cache")
        r2 = se.search_solutions("flush dns cache")

    assert len(r1) == 1 and len(r2) == 1
    # Only 2 GET calls total (search + answers) because r2 hit the TTL cache
    assert mock_client.get.call_count == 2


def test_conversation_store_retention_cleanup(tmp_path: Path) -> None:
    store = ConversationStore(f"sqlite:///{(tmp_path / 'ret.db').as_posix()}")
    assert store.ping() is True

    old_state = ConversationState(
        conversation_id="old_c",
        user_id="u1",
        updated_at=datetime.now(timezone.utc) - timedelta(hours=100),
    )
    fresh_state = ConversationState(
        conversation_id="fresh_c",
        user_id="u1",
        updated_at=datetime.now(timezone.utc),
    )
    store.save(old_state)
    store.save(fresh_state)

    deleted = store.cleanup_expired(ttl_hours=72)
    assert deleted == 1
    assert store.load("u1", "old_c") is None
    assert store.load("u1", "fresh_c") is not None


def test_ready_metrics_and_correlation_id_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = _build_test_agent(tmp_path)
    sec_settings = Settings(api_auth_key="prod-key", rate_limit_requests_per_minute=20)
    monkeypatch.setattr(app_main, "get_agent", lambda: agent)
    monkeypatch.setattr(app_main, "get_settings", lambda: sec_settings)

    client = TestClient(app_main.app)

    r_ready = client.get("/ready", headers={"X-Request-ID": "req-abc-123"})
    assert r_ready.status_code == 200
    assert r_ready.headers["X-Request-ID"] == "req-abc-123"
    assert r_ready.json()["database_ready"] is True

    assert client.get("/metrics").status_code == 401
    r_metrics = client.get("/metrics", headers={"X-API-Key": "prod-key"})
    assert r_metrics.status_code == 200
    assert "requests" in r_metrics.json()
    assert "llm" in r_metrics.json()
