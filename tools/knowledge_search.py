"""Tool 1: search_knowledge_base for bilingual hybrid retrieval and reranking."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rag.reranker import DocumentReranker
from rag.retriever import HybridRetriever
from schemas.issue_schema import ExtractedIssue
from schemas.retrieval_schema import KnowledgeSearchResult

if TYPE_CHECKING:
    from api_clients.stackexchange_client import StackExchangeClient


class KnowledgeSearchTool:
    """Business tool for searching and reranking the IT troubleshooting knowledge base."""

    def __init__(
        self,
        retriever: HybridRetriever,
        reranker: DocumentReranker,
        *,
        stackexchange_client: StackExchangeClient | None = None,
        top_k: int = 8,
        top_n: int = 4,
        min_local_score: float = 0.35,
        stackexchange_max_results: int = 3,
    ) -> None:
        self.retriever = retriever
        self.reranker = reranker
        self.stackexchange_client = stackexchange_client
        self.top_k = top_k
        self.top_n = top_n
        self.min_local_score = min_local_score
        self.stackexchange_max_results = stackexchange_max_results

    def search_knowledge_base(
        self,
        issue: ExtractedIssue,
        *,
        user_access_groups: list[str] | None = None,
    ) -> KnowledgeSearchResult:
        """Search the local KB first, then fall back to Super User Stack Exchange API if needed."""
        queries = [
            q
            for q in [
                issue.english_search_query,
                issue.arabic_search_query,
                issue.normalized_issue,
            ]
            if q and q.strip()
        ]
        unique_queries = list(dict.fromkeys(queries))

        result = self.retriever.search(
            unique_queries,
            top_k=self.top_k,
            user_access_groups=user_access_groups,
        )
        if result.status == "error":
            return result

        primary_query = issue.english_search_query or issue.normalized_issue
        reranked = []
        if result.status == "success" and result.chunks:
            reranked = self.reranker.rerank(
                query=primary_query,
                chunks=result.chunks,
                top_n=self.top_n,
                error_codes=issue.error_codes,
                device=issue.device,
                application=issue.application,
            )

        top_local_score = reranked[0].rerank_score if reranked else 0.0
        if reranked and top_local_score >= self.min_local_score:
            return KnowledgeSearchResult(
                status="success",
                query_used=result.query_used,
                chunks=reranked,
                top_score=top_local_score,
            )

        # Fallback to Super User (Stack Exchange API v2.3) when local KB lacks a strong match
        if self.stackexchange_client is not None and primary_query:
            su_chunks = self.stackexchange_client.search_solutions(
                primary_query,
                max_results=self.stackexchange_max_results,
            )
            if su_chunks:
                su_reranked = self.reranker.rerank(
                    query=primary_query,
                    chunks=su_chunks,
                    top_n=self.top_n,
                    error_codes=issue.error_codes,
                    device=issue.device,
                    application=issue.application,
                )
                return KnowledgeSearchResult(
                    status="success",
                    query_used=primary_query,
                    chunks=su_reranked,
                    top_score=su_reranked[0].rerank_score if su_reranked else 0.0,
                )

        if not reranked:
            return result

        return KnowledgeSearchResult(
            status="success",
            query_used=result.query_used,
            chunks=reranked,
            top_score=top_local_score,
        )
