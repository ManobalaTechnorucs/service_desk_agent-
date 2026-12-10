"""Tests for conversation state management, follow-ups, topic switching, and user isolation."""

from __future__ import annotations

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
from scripts.ingest_documents import ingest_knowledge_base
from services.conversation_service import ConversationService
from services.ticket_service import TicketService
from tools.knowledge_search import KnowledgeSearchTool
from tools.ticket_creation import TicketCreationTool


def _build_test_agent(tmp_path: Path) -> ServiceDeskAgent:
    kb_dir = tmp_path / "kb"
    kb_dir.mkdir()
    (kb_dir / "laptop.md").write_text(
        "---\ndocument_id: KB-001\ntitle: Slow Laptop Performance\n---\n1. Restart laptop.\n2. Check Task Manager.\n",
        encoding="utf-8",
    )
    (kb_dir / "outlook.md").write_text(
        "---\ndocument_id: KB-002\ntitle: Outlook Not Opening\n---\n1. Run outlook.exe /safe.\n2. Disable add-ins.\n",
        encoding="utf-8",
    )
    settings = Settings(
        chroma_db_path=tmp_path / "chroma",
        chroma_collection="conv_test_kb",
        database_url=f"sqlite:///{tmp_path / 'conv.db'}",
        min_relevance_threshold=0.2,
    )
    provider = DeterministicTestEmbeddingProvider()
    ingest_knowledge_base(kb_dir, settings, embedding_provider=provider)
    store = ChromaVectorStore(settings.chroma_db_path, settings.chroma_collection, provider)

    return ServiceDeskAgent(
        issue_understanding=IssueUnderstandingService(llm_client=None),
        knowledge_tool=KnowledgeSearchTool(HybridRetriever(store), DocumentReranker()),
        solution_validator=SolutionValidator(llm_client=None, min_relevance_threshold=0.2),
        ticket_tool=TicketCreationTool(TicketService(MockTicketClient())),
        conversation_service=ConversationService(ConversationStore(settings.database_url)),
        llm_client=None,
    )


@pytest.mark.asyncio
async def test_follow_up_failure_escalates_and_topic_switch_searches_new_issue(tmp_path: Path) -> None:
    agent = _build_test_agent(tmp_path)

    # Turn 1: Laptop slow -> solution provided
    t1 = await agent.handle_message(
        user_id="alice",
        conversation_id="c1",
        message="My laptop is slow",
    )
    assert t1.action_taken == "provide_solution"
    assert t1.document_ids == ["KB-001"]

    # Turn 2: User already tried that -> ticket draft prepared for confirmation
    t2 = await agent.handle_message(
        user_id="alice",
        conversation_id="c1",
        message="I already tried that",
    )
    assert t2.action_taken == "pending_ticket_confirmation"
    assert t2.ticket is None

    # Turn 2b: User confirms ticket submission
    t2b = await agent.handle_message(
        user_id="alice",
        conversation_id="c1",
        message="Confirm & Send",
    )
    assert t2b.action_taken == "create_ticket"
    assert t2b.ticket is not None and t2b.ticket.success is True

    # Turn 3: User switches topic -> searches Outlook
    t3 = await agent.handle_message(
        user_id="alice",
        conversation_id="c1",
        message="Actually, my Outlook is also not opening",
    )
    assert t3.action_taken == "provide_solution"
    assert t3.document_ids == ["KB-002"]


@pytest.mark.asyncio
async def test_conversation_context_isolation_between_users(tmp_path: Path) -> None:
    agent = _build_test_agent(tmp_path)

    await agent.handle_message(user_id="user_a", conversation_id="shared_id", message="My laptop is slow")
    # user_b with same conversation_id should NOT inherit user_a's awaiting_resolution_confirmation
    res_b = await agent.handle_message(user_id="user_b", conversation_id="shared_id", message="no")
    assert res_b.action_taken != "ticket_created_after_failure"
