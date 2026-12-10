"""Live semantic E2E tests (without hardcoded keyword reliance) for RAG, memory, and ticketing."""

from __future__ import annotations

from pathlib import Path

import pytest

from agents.issue_understanding import IssueUnderstandingService
from agents.service_desk_agent import ServiceDeskAgent
from api_clients.llm_client import LLMClient
from api_clients.mock_ticket_client import MockTicketClient
from config import get_settings
from database.conversation_store import ConversationStore
from rag.embeddings import create_embedding_provider
from rag.reranker import DocumentReranker
from rag.retriever import HybridRetriever
from rag.solution_validator import SolutionValidator
from rag.vector_store import ChromaVectorStore
from schemas.ticket_schema import TicketRequest
from services.conversation_service import ConversationService
from services.ticket_service import TicketService
from tools.knowledge_search import KnowledgeSearchTool
from tools.ticket_creation import TicketCreationTool


def _build_live_semantic_agent(tmp_path: Path) -> tuple[ServiceDeskAgent, TicketService]:
    cfg = get_settings()
    if not cfg.has_azure_openai_chat:
        pytest.skip("Azure OpenAI chat deployment not configured in .env")

    llm_client = LLMClient(cfg)
    embedding_provider = create_embedding_provider(cfg)
    vector_store = ChromaVectorStore(
        persist_directory=cfg.chroma_db_path,
        collection_name=cfg.chroma_collection,
        embedding_provider=embedding_provider,
    )
    knowledge_tool = KnowledgeSearchTool(
        retriever=HybridRetriever(vector_store=vector_store),
        reranker=DocumentReranker(),
        stackexchange_client=None,
        top_k=cfg.retrieval_top_k,
        top_n=cfg.rerank_top_n,
        min_local_score=cfg.min_relevance_threshold,
    )
    ticket_service = TicketService(MockTicketClient())
    agent = ServiceDeskAgent(
        issue_understanding=IssueUnderstandingService(llm_client=llm_client),
        knowledge_tool=knowledge_tool,
        solution_validator=SolutionValidator(
            llm_client=llm_client,
            min_relevance_threshold=cfg.min_relevance_threshold,
        ),
        ticket_tool=TicketCreationTool(ticket_service=ticket_service),
        conversation_service=ConversationService(
            ConversationStore(f"sqlite:///{(tmp_path / 'semantic_conv.db').as_posix()}")
        ),
        llm_client=llm_client,
    )
    return agent, ticket_service


@pytest.mark.asyncio
async def test_semantic_understanding_without_exact_keywords(tmp_path: Path) -> None:
    agent, _ = _build_live_semantic_agent(tmp_path)

    # Paraphrased English without "slow", "lag", "freeze", or "laptop"
    r1 = await agent.handle_message(
        user_id="sem_u1",
        conversation_id="sem_c1",
        message="My workstation responsiveness is severely degraded whenever launching apps",
    )
    assert r1.action_taken == "provide_solution"
    assert r1.preferred_language == "en"
    assert "KB-001" in (r1.document_ids or [])

    # Paraphrased English -> Arabic KB ("KB-102") without "printer" or "print"
    r2 = await agent.handle_message(
        user_id="sem_u2",
        conversation_id="sem_c2",
        message="Cannot get paper hard copies from the shared office laser device",
    )
    assert r2.action_taken == "provide_solution"
    assert r2.preferred_language == "en"
    assert "KB-102" in (r2.document_ids or [])

    # Paraphrased Arabic -> English KB ("KB-001") without "بطيء" or "يعلق"
    r3 = await agent.handle_message(
        user_id="sem_u3",
        conversation_id="sem_c3",
        message="أداء الحاسب ضعيف جداً ويتوقف عن الاستجابة عند فتح البرامج",
    )
    assert r3.action_taken == "provide_solution"
    assert r3.preferred_language == "ar"
    assert "KB-001" in (r3.document_ids or [])


@pytest.mark.asyncio
async def test_conversation_memory_topic_switch_and_isolation(tmp_path: Path) -> None:
    agent, _ = _build_live_semantic_agent(tmp_path)

    # Turn 1: Initial issue
    t1 = await agent.handle_message(
        user_id="mem_user_a",
        conversation_id="shared_conv",
        message="My workstation responsiveness is severely degraded",
    )
    assert t1.action_taken == "provide_solution"

    # Turn 2: Solution failed -> prepares confirmation draft
    t2 = await agent.handle_message(
        user_id="mem_user_a",
        conversation_id="shared_conv",
        message="I already tried those steps and it is still not working",
    )
    assert t2.action_taken == "pending_ticket_confirmation"
    t2_confirm = await agent.handle_message(
        user_id="mem_user_a",
        conversation_id="shared_conv",
        message="Yes, please submit it",
    )
    assert t2_confirm.action_taken == "create_ticket"
    assert t2_confirm.ticket is not None and t2_confirm.ticket.success is True
    assert t2_confirm.ticket.ticket_id is not None

    # Turn 3: Topic switch to Outlook
    t3 = await agent.handle_message(
        user_id="mem_user_a",
        conversation_id="shared_conv",
        message="Actually, my Outlook email client is also stuck on loading profile",
    )
    assert t3.action_taken == "provide_solution"
    assert "KB-002" in (t3.document_ids or [])

    # Turn 4: Different user with same conversation_id must NOT inherit mem_user_a's state
    other = await agent.handle_message(
        user_id="mem_user_b",
        conversation_id="shared_conv",
        message="no",
    )
    assert other.action_taken != "ticket_created_after_failure"


@pytest.mark.asyncio
async def test_solution_relevance_ticket_accuracy_and_duplicate_prevention(tmp_path: Path) -> None:
    agent, ticket_service = _build_live_semantic_agent(tmp_path)

    # Issue not in KB -> must NOT hallucinate a solution; must prepare ticket draft for confirmation
    res = await agent.handle_message(
        user_id="tkt_user",
        conversation_id="tkt_c1",
        message="SAP ERP throws authorization error 403 on the finance module",
    )
    assert res.action_taken == "pending_ticket_confirmation"
    assert res.ticket is None
    assert res.ticket_draft is not None
    assert "SAP" in res.ticket_draft.subject or "403" in res.ticket_draft.subject or "finance" in res.ticket_draft.subject.lower()

    confirmed = await agent.handle_message(
        user_id="tkt_user",
        conversation_id="tkt_c1",
        message="Confirm & Send",
    )
    assert confirmed.action_taken == "create_ticket"
    assert confirmed.ticket is not None
    assert confirmed.ticket.success is True
    assert confirmed.ticket.ticket_id is not None

    # Duplicate ticket prevention via TicketService idempotency
    from datetime import datetime, timedelta, timezone
    from schemas.ticket_schema import TicketDraft, TicketLifecycleState

    now = datetime.now(timezone.utc)
    dup_draft = TicketDraft(
        draft_id="DRAFT-SEM-DUP",
        version=1,
        lifecycle_state=TicketLifecycleState.CONFIRMED,
        subject="SAP ERP authorization error 403",
        description="Cannot access finance module.",
        requester="tkt_user@company.local",
        conversation_reference="tkt_dup_conv",
        confirmed_version=1,
        created_at=now,
        expires_at=now + timedelta(minutes=15),
    )
    dup_req = TicketRequest(
        subject="SAP ERP authorization error 403",
        description="Cannot access finance module.",
        requester="tkt_user@company.local",
        conversation_reference="tkt_dup_conv",
    )
    first = await ticket_service.create_support_ticket(dup_req, confirmed_draft=dup_draft)
    dup_draft.lifecycle_state = TicketLifecycleState.CONFIRMED
    second = await ticket_service.create_support_ticket(dup_req, confirmed_draft=dup_draft)
    assert first.success is True
    assert second.success is True
    assert first.ticket_id == second.ticket_id
    assert second.is_duplicate is True
