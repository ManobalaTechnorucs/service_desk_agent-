"""Comprehensive tests for mandatory ticket confirmation, lifecycle, and multilingual flows."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agents.issue_understanding import IssueUnderstandingService
from agents.service_desk_agent import ServiceDeskAgent
from api_clients.mock_ticket_client import MockTicketClient
from config import Settings
from database.conversation_store import ConversationStore
from rag.embeddings import DeterministicTestEmbeddingProvider
from rag.reranker import DocumentReranker
from rag.retriever import HybridRetriever
from rag.solution_validator import SolutionValidator
from rag.vector_store import ChromaVectorStore
from schemas.ticket_schema import TicketLifecycleState
from services.conversation_service import ConversationService
from services.ticket_service import TicketService
from tools.knowledge_search import KnowledgeSearchTool
from tools.ticket_creation import TicketCreationTool


def _build_confirmation_agent(tmp_path: Path, *, simulate_failure: bool = False) -> tuple[ServiceDeskAgent, MockTicketClient]:
    settings = Settings(
        chroma_db_path=tmp_path / "chroma",
        chroma_collection="confirm_kb",
        database_url=f"sqlite:///{(tmp_path / 'confirm.db').as_posix()}",
        min_relevance_threshold=0.35,
    )
    provider = DeterministicTestEmbeddingProvider()
    store = ChromaVectorStore(settings.chroma_db_path, settings.chroma_collection, provider)
    mock_client = MockTicketClient(simulate_failure=simulate_failure)

    agent = ServiceDeskAgent(
        issue_understanding=IssueUnderstandingService(llm_client=None),
        knowledge_tool=KnowledgeSearchTool(HybridRetriever(store), DocumentReranker()),
        solution_validator=SolutionValidator(llm_client=None, min_relevance_threshold=0.35),
        ticket_tool=TicketCreationTool(TicketService(mock_client)),
        conversation_service=ConversationService(ConversationStore(settings.database_url)),
        llm_client=None,
    )
    return agent, mock_client


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "confirm_phrase",
    [
        "Confirm & Send",
        "yes",
        "go ahead",
        "1",
        "نعم",
        "موافق",
        "تمام ابعتها",
    ],
)
async def test_multilingual_confirmations_submit_ticket(tmp_path: Path, confirm_phrase: str) -> None:
    agent, _ = _build_confirmation_agent(tmp_path)
    r1 = await agent.handle_message(
        user_id="u_conf",
        conversation_id=f"c_{confirm_phrase}",
        message="SAP ERP error 503 cannot login",
    )
    assert r1.action_taken == "pending_ticket_confirmation"
    assert r1.ticket is None
    assert r1.actions is not None and len(r1.actions) == 3
    assert "Would you like me to submit this ticket to the IT support team?" in r1.reply

    r2 = await agent.handle_message(
        user_id="u_conf",
        conversation_id=f"c_{confirm_phrase}",
        message=confirm_phrase,
    )
    assert r2.action_taken == "create_ticket"
    assert r2.ticket is not None and r2.ticket.success is True
    assert r2.ticket.ticket_id is not None


@pytest.mark.asyncio
async def test_arabic_preview_has_rtl_and_arabic_buttons(tmp_path: Path) -> None:
    agent, _ = _build_confirmation_agent(tmp_path)
    res = await agent.handle_message(
        user_id="u_ar",
        conversation_id="c_ar",
        message="نظام SAP يظهر خطأ 503",
    )
    assert res.action_taken == "pending_ticket_confirmation"
    assert res.preferred_language == "ar"
    assert "\u200F" in res.reply
    assert res.actions == [
        {"id": "confirm", "label": "تأكيد وإرسال"},
        {"id": "edit", "label": "تعديل"},
        {"id": "cancel", "label": "إلغاء"},
    ]


@pytest.mark.asyncio
async def test_cancel_and_resolved_prevent_ticket_submission(tmp_path: Path) -> None:
    agent, mock_client = _build_confirmation_agent(tmp_path)

    await agent.handle_message(user_id="u1", conversation_id="c_cancel", message="SAP ERP error 503")
    cancelled = await agent.handle_message(user_id="u1", conversation_id="c_cancel", message="Cancel")
    assert cancelled.action_taken == "ticket_cancelled"
    assert len(mock_client._tickets_by_id) == 0

    await agent.handle_message(user_id="u1", conversation_id="c_res", message="SAP ERP error 503")
    resolved = await agent.handle_message(user_id="u1", conversation_id="c_res", message="It works now, fixed")
    assert resolved.action_taken == "resolved"
    assert len(mock_client._tickets_by_id) == 0


@pytest.mark.asyncio
async def test_edit_increments_version_and_requires_fresh_confirmation(tmp_path: Path) -> None:
    agent, _ = _build_confirmation_agent(tmp_path)
    r1 = await agent.handle_message(user_id="u_ed", conversation_id="c_ed", message="SAP ERP error 503")
    assert r1.ticket_draft is not None and r1.ticket_draft.version == 1

    r2 = await agent.handle_message(
        user_id="u_ed",
        conversation_id="c_ed",
        message="change priority to High",
    )
    assert r2.action_taken == "pending_ticket_confirmation"
    assert r2.ticket_draft is not None
    assert r2.ticket_draft.version == 2
    assert r2.ticket_draft.priority == "High"
    assert r2.ticket_draft.confirmed_version is None

    r3 = await agent.handle_message(user_id="u_ed", conversation_id="c_ed", message="Confirm & Send")
    assert r3.action_taken == "create_ticket"
    assert r3.ticket is not None and r3.ticket.priority == "High"


@pytest.mark.asyncio
async def test_ambiguity_and_unrelated_question_do_not_create_ticket(tmp_path: Path) -> None:
    agent, mock_client = _build_confirmation_agent(tmp_path)
    await agent.handle_message(user_id="u_amb", conversation_id="c_amb", message="SAP ERP error 503")

    r_amb = await agent.handle_message(user_id="u_amb", conversation_id="c_amb", message="maybe")
    assert r_amb.action_taken == "ask_confirmation_clarification"
    assert len(mock_client._tickets_by_id) == 0

    r_unrel = await agent.handle_message(
        user_id="u_amb",
        conversation_id="c_amb",
        message="What is the weather tomorrow?",
    )
    assert r_unrel.action_taken == "non_it_redirect"
    assert len(mock_client._tickets_by_id) == 0


@pytest.mark.asyncio
async def test_expired_confirmation_and_api_failure_handling(tmp_path: Path) -> None:
    # 1. Expired draft
    agent, mock_client = _build_confirmation_agent(tmp_path)
    await agent.handle_message(user_id="u_exp", conversation_id="c_exp", message="SAP ERP error 503")
    state = agent.conversation_service.get_or_create(user_id="u_exp", conversation_id="c_exp")
    assert state.pending_ticket_draft is not None
    state.pending_ticket_draft.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    agent.conversation_service.save(state)

    r_exp = await agent.handle_message(user_id="u_exp", conversation_id="c_exp", message="Confirm & Send")
    assert r_exp.action_taken == "ticket_submission_failed"
    assert len(mock_client._tickets_by_id) == 0

    # 2. API failure
    fail_agent, _ = _build_confirmation_agent(tmp_path / "fail", simulate_failure=True)
    await fail_agent.handle_message(user_id="u_f", conversation_id="c_f", message="SAP ERP error 503")
    r_fail = await fail_agent.handle_message(user_id="u_f", conversation_id="c_f", message="Confirm & Send")
    assert r_fail.action_taken == "ticket_submission_failed"
    assert r_fail.ticket is not None and r_fail.ticket.success is False
    assert r_fail.ticket.ticket_id is None


@pytest.mark.asyncio
async def test_concurrent_double_click_confirmations_create_single_ticket(tmp_path: Path) -> None:
    agent, mock_client = _build_confirmation_agent(tmp_path)
    await agent.handle_message(user_id="u_cc", conversation_id="c_cc", message="SAP ERP error 503")
    state = agent.conversation_service.get_or_create(user_id="u_cc", conversation_id="c_cc")

    # Simulate two concurrent confirmation submissions (double-click)
    r1, r2 = await asyncio.gather(
        agent.ticket_tool.submit_confirmed_ticket(state),
        agent.ticket_tool.submit_confirmed_ticket(state),
    )
    assert r1.success is True and r2.success is True
    assert r1.ticket_id == r2.ticket_id
    assert len(mock_client._tickets_by_id) == 1
