"""Hybrid multilingual retriever powered by Azure AI Search (vector + BM25 + RRF + semantic ranking)."""

from __future__ import annotations

from typing import Protocol

import structlog

from rag.azure_search_store import VectorStoreError
from schemas.retrieval_schema import KnowledgeSearchResult, RetrievedChunk

logger = structlog.get_logger(__name__)


class SearchStoreProtocol(Protocol):
    """Protocol satisfied by AzureAISearchStore and InMemoryVectorStore."""

    def count_chunks(self) -> int: ...

    def hybrid_search(
        self,
        query: str,
        *,
        top_k: int = 8,
        user_access_groups: list[str] | None = None,
        category_filter: str | None = None,
        language_filter: str | None = None,
    ) -> list[RetrievedChunk]: ...


class HybridRetriever:
    """Multilingual hybrid retriever (Azure AI Search vector + BM25 + RRF + permission filtering)."""

    def __init__(self, vector_store: SearchStoreProtocol) -> None:
        self.vector_store = vector_store

    def search(
        self,
        queries: list[str],
        *,
        top_k: int = 8,
        user_access_groups: list[str] | None = None,
        category_filter: str | None = None,
        language_filter: str | None = None,
    ) -> KnowledgeSearchResult:
        """Execute hybrid retrieval across one or more query variants (e.g. EN + AR)."""
        effective_groups = user_access_groups or ["all_employees"]
        clean_queries = [q.strip() for q in queries if q and q.strip()]
        if not clean_queries:
            return KnowledgeSearchResult(status="no_results", query_used="", chunks=[])

        try:
            total_chunks = self.vector_store.count_chunks()
            if total_chunks == 0:
                return KnowledgeSearchResult(
                    status="empty_kb",
                    query_used=clean_queries[0],
                    chunks=[],
                )

            merged: dict[str, RetrievedChunk] = {}
            for q in clean_queries:
                hits = self.vector_store.hybrid_search(
                    q,
                    top_k=top_k,
                    user_access_groups=effective_groups,
                    category_filter=category_filter,
                    language_filter=language_filter,
                )
                for item in hits:
                    prev = merged.get(item.chunk_id)
                    if prev is None or item.hybrid_score > prev.hybrid_score:
                        merged[item.chunk_id] = item
        except VectorStoreError as exc:
            logger.error("retrieval_vector_store_error", error=str(exc))
            return KnowledgeSearchResult(
                status="error",
                query_used=clean_queries[0],
                chunks=[],
                error_message=str(exc),
            )

        if not merged:
            return KnowledgeSearchResult(
                status="no_results",
                query_used=clean_queries[0],
                chunks=[],
            )

        ranked = sorted(merged.values(), key=lambda c: c.hybrid_score, reverse=True)[:top_k]
        return KnowledgeSearchResult(
            status="success",
            query_used=clean_queries[0],
            chunks=ranked,
            top_score=ranked[0].hybrid_score if ranked else 0.0,
        )
