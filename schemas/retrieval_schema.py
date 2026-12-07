"""Pydantic schemas for RAG document ingestion, retrieval, and solution validation."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class DocumentMetadata(BaseModel):
    """Metadata preserved for every ingested knowledge base document/chunk."""

    document_id: str
    title: str
    source_url: str = ""
    source_path: str = ""
    language: Literal["en", "ar", "mixed"] = "en"
    category: str = "General"
    subcategory: str = "General"
    page_number: int | None = None
    last_updated: str = ""
    content_hash: str = ""
    access_groups: list[str] = Field(default_factory=lambda: ["all_employees"])
    approved: bool = True
    chunk_index: int = 0


class RetrievedChunk(BaseModel):
    """A single retrieved and optionally reranked knowledge base chunk."""

    chunk_id: str
    content: str
    metadata: DocumentMetadata
    vector_score: float = 0.0
    keyword_score: float = 0.0
    hybrid_score: float = 0.0
    rerank_score: float = 0.0


class KnowledgeSearchResult(BaseModel):
    """Output returned by the search_knowledge_base tool."""

    status: Literal["success", "empty_kb", "no_results", "error"] = "success"
    query_used: str = ""
    chunks: list[RetrievedChunk] = Field(default_factory=list)
    top_score: float = 0.0
    error_message: str | None = None


NextActionType = Literal[
    "provide_solution",
    "ask_clarification",
    "create_ticket",
    "report_system_error",
]


class SolutionValidationResult(BaseModel):
    """Structured output for pre-generation solution validation."""

    solution_available: bool
    relevance_score: float = Field(ge=0.0, le=1.0)
    reason: str
    document_ids: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    next_action: NextActionType
