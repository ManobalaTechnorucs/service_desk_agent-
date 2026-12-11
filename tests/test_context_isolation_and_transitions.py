"""Regression tests for conversation transition detection, context isolation, and retrieval relevance."""

from __future__ import annotations

from pathlib import Path

import pytest

from agents.issue_understanding import IssueUnderstandingService
from agents.service_desk_agent import ServiceDeskAgent
from api_clients.mock_ticket_client import MockTicketClient
from config import Settings
from database.conversation_store import ConversationStore
from rag.azure_search_store import InMemoryVectorStore
from rag.embeddings import DeterministicTestEmbeddingProvider
from rag.reranker import DocumentReranker
from rag.retriever import HybridRetriever
from rag.solution_validator import SolutionValidator
from schemas.issue_schema import ExtractedIssue, MessageIntent
from schemas.retrieval_schema import DocumentMetadata, KnowledgeSearchResult, RetrievedChunk
from scripts.ingest_documents import ingest_knowledge_base
from services.conversation_service import ConversationService
from services.ticket_service import TicketService
from tools.knowledge_search import KnowledgeSearchTool
from tools.ticket_creation import TicketCreationTool


def _build_multi_category_agent(tmp_path: Path) -> ServiceDeskAgent:
    kb_dir = tmp_path / "kb"
    kb_dir.mkdir(exist_ok=True)
    (kb_dir / "wifi.md").write_text(
        "---\ndocument_id: KB-WIFI\ntitle: Wi-Fi Connectivity Troubleshooting\n---\n"
        "1. Toggle Wi-Fi off and on.\n2. Run ipconfig /release and ipconfig /renew.\n",
        encoding="utf-8",
    )
    (kb_dir / "outlook.md").write_text(
        "---\ndocument_id: KB-OUTLOOK\ntitle: Microsoft Outlook Not Opening\n---\n"
        "1. Run outlook.exe /safe.\n2. Disable conflicting add-ins.\n",
        encoding="utf-8",
    )
    (kb_dir / "printer.md").write_text(
        "---\ndocument_id: KB-PRINTER\ntitle: Office Printer Not Printing\n---\n"
        "1. Check printer power and network cable.\n2. Clear stuck print queue jobs.\n",
        encoding="utf-8",
    )
    (kb_dir / "vpn.md").write_text(
        "---\ndocument_id: KB-VPN\ntitle: Corporate VPN Connection Failure\n---\n"
        "1. Verify internet access before connecting VPN.\n2. Restart VPN client and re-authenticate.\n",
        encoding="utf-8",
    )
    (kb_dir / "laptop.md").write_text(
        "---\ndocument_id: KB-LAPTOP\ntitle: Slow Laptop Performance\n---\n"
        "1. Restart the laptop.\n2. Close high-CPU apps in Task Manager.\n",
        encoding="utf-8",
    )
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'conv.db'}",
        min_relevance_threshold=0.2,
    )
    provider = DeterministicTestEmbeddingProvider()
    store = InMemoryVectorStore(provider)
    ingest_knowledge_base(kb_dir, settings, embedding_provider=provider, vector_store=store)

    return ServiceDeskAgent(
        issue_understanding=IssueUnderstandingService(llm_client=None),
        knowledge_tool=KnowledgeSearchTool(HybridRetriever(store), DocumentReranker()),
        solution_validator=SolutionValidator(llm_client=None, min_relevance_threshold=0.2),
        ticket_tool=TicketCreationTool(TicketService(MockTicketClient())),
        conversation_service=ConversationService(ConversationStore(settings.database_url)),
        llm_client=None,
    )


@pytest.mark.asyncio
async def test_wifi_followed_by_ambiguous_system_is_broken_asks_clarification_not_wifi(tmp_path: Path) -> None:
    agent = _build_multi_category_agent(tmp_path)

    r1 = await agent.handle_message(user_id="u1", conversation_id="c1", message="my wifi not working")
    assert r1.action_taken == "provide_solution"
    assert "KB-WIFI" in (r1.document_ids or [])

    r2 = await agent.handle_message(user_id="u1", conversation_id="c1", message="my system is broken")
    assert r2.action_taken == "ask_clarification"
    assert "wi-fi" not in r2.reply.lower()
    assert r2.reply.count("?") <= 1

    state = agent.conversation_service.get_or_create(user_id="u1", conversation_id="c1")
    assert state.application is None
    assert state.awaiting_resolution_confirmation is False


@pytest.mark.asyncio
async def test_wifi_followed_by_outlook_during_unresolved_state_switches_cleanly(tmp_path: Path) -> None:
    agent = _build_multi_category_agent(tmp_path)

    r1 = await agent.handle_message(user_id="u2", conversation_id="c2", message="my wifi is disconnecting")
    assert r1.action_taken == "provide_solution"
    assert "KB-WIFI" in (r1.document_ids or [])

    # Clear new issue while awaiting_resolution_confirmation=True (must NOT escalate Wi-Fi)
    r2 = await agent.handle_message(user_id="u2", conversation_id="c2", message="Outlook not working")
    assert r2.action_taken == "provide_solution"
    assert "KB-OUTLOOK" in (r2.document_ids or [])
    assert "KB-WIFI" not in (r2.document_ids or [])


@pytest.mark.asyncio
async def test_printer_followed_by_vpn_and_consecutive_unrelated_issues(tmp_path: Path) -> None:
    agent = _build_multi_category_agent(tmp_path)

    r1 = await agent.handle_message(user_id="u3", conversation_id="c3", message="Office printer is not printing")
    assert r1.action_taken == "provide_solution"
    assert "KB-PRINTER" in (r1.document_ids or [])

    r2 = await agent.handle_message(user_id="u3", conversation_id="c3", message="Cannot connect to corporate VPN")
    assert r2.action_taken == "provide_solution"
    assert "KB-VPN" in (r2.document_ids or [])
    state = agent.conversation_service.get_or_create(user_id="u3", conversation_id="c3")
    assert state.device is None
    assert state.application == "VPN"

    r3 = await agent.handle_message(user_id="u3", conversation_id="c3", message="My laptop is very slow")
    assert r3.action_taken == "provide_solution"
    assert "KB-LAPTOP" in (r3.document_ids or [])


@pytest.mark.asyncio
async def test_followup_still_not_working_escalates_active_issue(tmp_path: Path) -> None:
    agent = _build_multi_category_agent(tmp_path)

    r1 = await agent.handle_message(user_id="u4", conversation_id="c4", message="VPN not connecting")
    assert r1.action_taken == "provide_solution"

    r2 = await agent.handle_message(user_id="u4", conversation_id="c4", message="still not working")
    assert r2.action_taken == "pending_ticket_confirmation"
    assert r2.ticket_draft is not None


@pytest.mark.asyncio
async def test_bilingual_switch_and_arabic_ambiguous_handling(tmp_path: Path) -> None:
    agent = _build_multi_category_agent(tmp_path)

    r1 = await agent.handle_message(user_id="u5", conversation_id="c5", message="My wifi is disconnecting")
    assert r1.action_taken == "provide_solution"
    assert r1.preferred_language == "en"

    # Switch to Arabic ambiguous message -> must not inherit Wi-Fi
    r2 = await agent.handle_message(user_id="u5", conversation_id="c5", message="النظام معطل")
    assert r2.action_taken == "ask_clarification"
    assert r2.preferred_language == "ar"

    # Switch to Arabic clear issue -> Laptop slow
    r3 = await agent.handle_message(user_id="u5", conversation_id="c5", message="اللابتوب بطيء ويعلق")
    assert r3.action_taken == "provide_solution"
    assert r3.preferred_language == "ar"
    assert "KB-LAPTOP" in (r3.document_ids or [])


@pytest.mark.asyncio
async def test_unrelated_retrieval_results_and_empty_results_do_not_force_answer() -> None:
    validator = SolutionValidator(llm_client=None, min_relevance_threshold=0.2)
    issue = ExtractedIssue(
        intent=MessageIntent.IT_ISSUE,
        normalized_issue="Blue screen kernel panic BSOD",
        english_search_query="Blue screen kernel panic BSOD",
    )
    unrelated_chunk = RetrievedChunk(
        chunk_id="KB-WIFI::0",
        content="1. Toggle Wi-Fi off and on.",
        metadata=DocumentMetadata(document_id="KB-WIFI", title="Wi-Fi Guide", approved=True),
        rerank_score=0.28,
    )
    val_unrelated = await validator.validate(
        issue,
        KnowledgeSearchResult(status="success", query_used=issue.english_search_query, chunks=[unrelated_chunk], top_score=0.28),
    )
    assert val_unrelated.solution_available is False
    assert val_unrelated.next_action == "create_ticket"

    val_empty = await validator.validate(
        issue,
        KnowledgeSearchResult(status="no_results", query_used=issue.english_search_query, chunks=[], top_score=0.0),
    )
    assert val_empty.solution_available is False
    assert val_empty.next_action == "create_ticket"


@pytest.mark.asyncio
async def test_stale_resolution_buttons_and_multi_user_isolation(tmp_path: Path) -> None:
    agent = _build_multi_category_agent(tmp_path)

    # Stale "Still Not Working" when no active issue exists
    r_stale = await agent.handle_message(user_id="u_stale", conversation_id="c_stale", message="Still Not Working")
    assert r_stale.action_taken == "ask_clarification"

    # Multi-user isolation: user A has Wi-Fi, user B has Outlook
    r_a = await agent.handle_message(user_id="user_a", conversation_id="shared", message="my wifi not working")
    r_b = await agent.handle_message(user_id="user_b", conversation_id="shared", message="Outlook not opening")
    assert "KB-WIFI" in (r_a.document_ids or [])
    assert "KB-OUTLOOK" in (r_b.document_ids or [])
    assert agent.conversation_service.get_or_create(user_id="user_a", conversation_id="shared").application == "Wi-Fi"
    assert agent.conversation_service.get_or_create(user_id="user_b", conversation_id="shared").application == "Outlook"
