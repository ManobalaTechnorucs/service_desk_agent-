"""FastAPI application entrypoint and dependency factory for the Service Desk Agent."""

from __future__ import annotations

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from agents.issue_understanding import IssueUnderstandingService
from agents.service_desk_agent import ServiceDeskAgent
from api_clients.llm_client import LLMClient
from api_clients.manageengine_client import ManageEngineClient
from api_clients.mock_ticket_client import MockTicketClient
from api_clients.stackexchange_client import StackExchangeClient
from config import Settings, get_settings
from database.conversation_store import ConversationStore
from rag.embeddings import create_embedding_provider
from rag.reranker import DocumentReranker
from rag.retriever import HybridRetriever
from rag.solution_validator import SolutionValidator
from rag.vector_store import ChromaVectorStore
from security.auth import resolve_authorized_groups, verify_api_key
from security.rate_limiter import SlidingWindowRateLimiter
from services.conversation_service import ConversationService
from services.ticket_service import TicketService
from tools.knowledge_search import KnowledgeSearchTool
from tools.ticket_creation import TicketCreationTool


def build_agent(settings: Settings | None = None) -> ServiceDeskAgent:
    """Assemble the ServiceDeskAgent with configured providers and tools."""
    cfg = settings or get_settings()

    llm_client = LLMClient(cfg)
    embedding_provider = create_embedding_provider(cfg)
    vector_store = ChromaVectorStore(
        persist_directory=cfg.chroma_db_path,
        collection_name=cfg.chroma_collection,
        embedding_provider=embedding_provider,
    )
    retriever = HybridRetriever(vector_store=vector_store)
    reranker = DocumentReranker()
    stackexchange_client = (
        StackExchangeClient(
            base_url=cfg.stackexchange_base_url,
            site=cfg.stackexchange_site,
            api_key=cfg.stackexchange_api_key,
        )
        if cfg.stackexchange_enabled
        else None
    )
    knowledge_tool = KnowledgeSearchTool(
        retriever=retriever,
        reranker=reranker,
        stackexchange_client=stackexchange_client,
        top_k=cfg.retrieval_top_k,
        top_n=cfg.rerank_top_n,
        min_local_score=cfg.min_relevance_threshold,
        stackexchange_max_results=cfg.stackexchange_max_results,
    )
    solution_validator = SolutionValidator(
        llm_client=llm_client,
        min_relevance_threshold=cfg.min_relevance_threshold,
    )

    ticket_client = (
        MockTicketClient()
        if cfg.mock_ticketing_enabled
        else ManageEngineClient(cfg)
    )
    ticket_service = TicketService(client=ticket_client)
    ticket_tool = TicketCreationTool(ticket_service=ticket_service)

    conversation_store = ConversationStore(database_url=cfg.database_url)
    conversation_service = ConversationService(store=conversation_store)
    issue_understanding = IssueUnderstandingService(llm_client=llm_client)

    return ServiceDeskAgent(
        issue_understanding=issue_understanding,
        knowledge_tool=knowledge_tool,
        solution_validator=solution_validator,
        ticket_tool=ticket_tool,
        conversation_service=conversation_service,
        llm_client=llm_client,
    )


class ChatRequest(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=128)
    conversation_id: str = Field(..., min_length=1, max_length=128)
    message: str = Field(..., min_length=1, max_length=4000)
    user_access_groups: list[str] = Field(default_factory=lambda: ["all_employees"])


class ChatResponse(BaseModel):
    reply: str
    preferred_language: str
    action_taken: str
    ticket_id: str | None = None
    document_ids: list[str] | None = None


app = FastAPI(title="Bilingual AI Service Desk Agent", version="0.2.0")
_agent_instance: ServiceDeskAgent | None = None
_rate_limiter: SlidingWindowRateLimiter | None = None

_cfg = get_settings()
if _cfg.cors_allowed_origins.strip():
    origins = [o.strip() for o in _cfg.cors_allowed_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key"],
    )


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response: Response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def get_agent() -> ServiceDeskAgent:
    global _agent_instance
    if _agent_instance is None:
        _agent_instance = build_agent()
    return _agent_instance


def get_rate_limiter() -> SlidingWindowRateLimiter:
    global _rate_limiter
    if _rate_limiter is None:
        _rate_limiter = SlidingWindowRateLimiter(
            max_requests=get_settings().rate_limit_requests_per_minute,
            window_seconds=60,
        )
    return _rate_limiter


def require_auth(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> bool:
    return verify_api_key(get_settings(), x_api_key=x_api_key, authorization=authorization)


@app.get("/health")
async def health_check() -> dict[str, str]:
    settings = get_settings()
    return {
        "status": "ok",
        "mock_ticketing": str(settings.mock_ticketing_enabled).lower(),
        "azure_openai_configured": str(settings.has_azure_openai_chat).lower(),
        "auth_enforced": str(bool(settings.api_auth_key.strip())).lower(),
    }


@app.post("/chat", response_model=ChatResponse)
async def chat_endpoint(
    payload: ChatRequest,
    request: Request,
    _auth: bool = Depends(require_auth),
) -> ChatResponse:
    limiter = get_rate_limiter()
    client_ip = request.client.host if request.client else "unknown"
    rate_key = f"{payload.user_id}:{client_ip}"
    if not limiter.allow(rate_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please wait before sending more requests.",
        )

    settings = get_settings()
    safe_groups = resolve_authorized_groups(
        payload.user_access_groups,
        allow_privileged_groups=bool(settings.api_auth_key.strip()),
    )

    agent = get_agent()
    result = await agent.handle_message(
        user_id=payload.user_id,
        conversation_id=payload.conversation_id,
        message=payload.message,
        user_access_groups=safe_groups,
    )
    return ChatResponse(
        reply=result.reply,
        preferred_language=result.preferred_language,
        action_taken=result.action_taken,
        ticket_id=result.ticket.ticket_id if result.ticket else None,
        document_ids=result.document_ids,
    )
