"""FastAPI application entrypoint and dependency factory for the Service Desk Agent."""

from __future__ import annotations

import asyncio
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agents.issue_understanding import IssueUnderstandingService
from agents.service_desk_agent import ServiceDeskAgent
from api_clients.llm_client import LLMClient
from api_clients.manageengine_client import ManageEngineClient
from api_clients.mock_ticket_client import MockTicketClient
from api_clients.stackexchange_client import StackExchangeClient
from config import Settings, get_settings
from database.conversation_store import ConversationStore
from observability.metrics import configure_logging, metrics_collector
from rag.embeddings import create_embedding_provider
from rag.reranker import DocumentReranker
from rag.retriever import HybridRetriever
from rag.solution_validator import SolutionValidator
from rag.vector_store import ChromaVectorStore
from security.auth import enforce_org_access, resolve_authorized_groups, verify_api_key
from security.rate_limiter import SlidingWindowRateLimiter
from services.conversation_service import ConversationService
from services.ticket_service import TicketService
from tools.knowledge_search import KnowledgeSearchTool
from tools.ticket_creation import TicketCreationTool

logger = structlog.get_logger(__name__)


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
            timeout_seconds=cfg.http_timeout_seconds,
            cache_ttl_seconds=cfg.superuser_cache_ttl_seconds,
            cache_max_entries=cfg.superuser_cache_max_entries,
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
    preferred_language: str | None = Field(default=None, pattern="^(en|ar)$")


class ChatResponse(BaseModel):
    reply: str
    preferred_language: str
    action_taken: str
    ticket_id: str | None = None
    ticket: dict | None = None
    document_ids: list[str] | None = None
    sources: list[dict[str, str]] | None = None
    actions: list[dict[str, str]] | None = None
    ticket_draft: dict | None = None


_agent_instance: ServiceDeskAgent | None = None
_rate_limiter: SlidingWindowRateLimiter | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    cfg = get_settings()
    configure_logging(cfg.log_level)
    logger.info("service_desk_startup", mock_ticketing=cfg.mock_ticketing_enabled)
    agent = get_agent()
    deleted = await asyncio.to_thread(
        agent.conversation_service.store.cleanup_expired,
        cfg.conversation_ttl_hours,
    )
    if deleted:
        logger.info("expired_conversations_cleaned", count=deleted)
    try:
        yield
    finally:
        if agent.llm_client is not None:
            await agent.llm_client.aclose()
        logger.info("service_desk_shutdown")


app = FastAPI(title="Bilingual AI Service Desk Agent", version="0.3.0", lifespan=lifespan)

_cfg = get_settings()
_cors_origins = (
    [o.strip() for o in _cfg.cors_allowed_origins.split(",") if o.strip()]
    if _cfg.cors_allowed_origins.strip()
    else ["http://localhost:5173", "http://127.0.0.1:5173"]
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
)


@app.middleware("http")
async def request_context_and_security_headers(request: Request, call_next):
    correlation_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(correlation_id=correlation_id, path=request.url.path)
    t0 = time.perf_counter()
    try:
        response: Response = await call_next(request)
        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        if request.url.path == "/chat":
            metrics_collector.record_request(latency_ms, success=response.status_code < 500)
        response.headers["X-Request-ID"] = correlation_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith(("/chat", "/api/", "/health", "/ready", "/metrics")):
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Cache-Control"] = "no-store"
        else:
            response.headers["Content-Security-Policy"] = (
                "frame-ancestors 'self' https://teams.microsoft.com https://*.teams.microsoft.com https://*.skype.com"
            )
        response.headers["Referrer-Policy"] = "no-referrer"
        return response
    except Exception:
        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        if request.url.path == "/chat":
            metrics_collector.record_request(latency_ms, success=False)
        raise
    finally:
        structlog.contextvars.clear_contextvars()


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
@app.get("/api/health")
async def health_check() -> dict[str, str]:
    settings = get_settings()
    return {
        "status": "ok",
        "mock_ticketing": str(settings.mock_ticketing_enabled).lower(),
        "azure_openai_configured": str(settings.has_azure_openai_chat).lower(),
        "auth_enforced": str(bool(settings.api_auth_key.strip())).lower(),
    }


@app.get("/ready")
@app.get("/api/ready")
async def readiness_check() -> dict[str, object]:
    agent = get_agent()
    db_ok = await asyncio.to_thread(agent.conversation_service.store.ping)
    kb_chunks = -1
    kb_ok = False
    try:
        kb_chunks = await asyncio.to_thread(
            agent.knowledge_tool.retriever.vector_store.count_chunks
        )
        kb_ok = True
    except Exception:
        kb_ok = False

    if not (db_ok and kb_ok):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"database_ready": db_ok, "vector_store_ready": kb_ok},
        )
    return {"status": "ready", "database_ready": True, "vector_store_chunks": kb_chunks}


@app.get("/metrics")
@app.get("/api/metrics")
async def get_metrics(_auth: bool = Depends(require_auth)) -> dict[str, object]:
    return metrics_collector.snapshot()


@app.post("/chat", response_model=ChatResponse)
@app.post("/api/chat", response_model=ChatResponse)
async def chat_endpoint(
    payload: ChatRequest,
    request: Request,
    _auth: bool = Depends(require_auth),
    x_ms_client_principal_name: str | None = Header(default=None, alias="X-MS-Client-Principal-Name"),
    x_ms_client_principal: str | None = Header(default=None, alias="X-MS-Client-Principal"),
) -> ChatResponse:
    settings = get_settings()
    effective_user_id = enforce_org_access(
        settings,
        requested_user_id=payload.user_id,
        x_ms_client_principal_name=x_ms_client_principal_name,
        x_ms_client_principal=x_ms_client_principal,
    )

    limiter = get_rate_limiter()
    client_ip = request.client.host if request.client else "unknown"
    rate_key = f"{effective_user_id}:{client_ip}"
    if not limiter.allow(rate_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please wait before sending more requests.",
        )

    safe_groups = resolve_authorized_groups(
        payload.user_access_groups,
        allow_privileged_groups=bool(settings.api_auth_key.strip()),
    )

    agent = get_agent()
    result = await agent.handle_message(
        user_id=effective_user_id,
        conversation_id=payload.conversation_id,
        message=payload.message,
        user_access_groups=safe_groups,
        preferred_language=payload.preferred_language,
    )
    ticket_payload: dict | None = None
    if result.ticket is not None:
        ticket_payload = result.ticket.model_dump(mode="json")
        if (
            result.ticket.success
            and result.ticket.ticket_id
            and not result.ticket.is_simulated
            and settings.manageengine_base_url
        ):
            ticket_payload["ticket_url"] = (
                f"{settings.manageengine_base_url.rstrip('/')}/app/itdesk/ui/requests/{result.ticket.ticket_id}/details"
            )

    return ChatResponse(
        reply=result.reply,
        preferred_language=result.preferred_language,
        action_taken=result.action_taken,
        ticket_id=result.ticket.ticket_id if result.ticket else None,
        ticket=ticket_payload,
        document_ids=result.document_ids,
        sources=result.sources,
        actions=result.actions,
        ticket_draft=result.ticket_draft.model_dump(mode="json") if result.ticket_draft else None,
    )


# Serve compiled React frontend (frontend/dist) on the same domain when built
FRONTEND_DIST = Path(__file__).resolve().parent / "frontend" / "dist"
if (FRONTEND_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="frontend-assets")


@app.get("/{full_path:path}", include_in_schema=False)
async def serve_spa(full_path: str):
    if full_path.startswith(("api/", "chat", "health", "ready", "metrics", "docs", "openapi.json")):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    if not FRONTEND_DIST.is_dir():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Frontend build not found. Run 'cd frontend && npm run build'.",
        )
    dist_root = FRONTEND_DIST.resolve()
    candidate = (dist_root / full_path).resolve()
    if full_path and candidate.is_file() and candidate.is_relative_to(dist_root):
        return FileResponse(candidate)
    return FileResponse(dist_root / "index.html")
