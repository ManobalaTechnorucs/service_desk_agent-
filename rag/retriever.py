"""Hybrid multilingual retriever combining dense vector search and BM25 keyword search."""

from __future__ import annotations

import re
from typing import Iterable

import structlog
from rank_bm25 import BM25Okapi

from rag.text_extractor import normalize_for_search
from rag.vector_store import ChromaVectorStore, VectorStoreError
from schemas.retrieval_schema import KnowledgeSearchResult, RetrievedChunk

logger = structlog.get_logger(__name__)

_TOKEN_RE = re.compile(r"[A-Za-z0-9_\-\.]+|[\u0600-\u06FF]+")


def _tokenize_multilingual(text: str) -> list[str]:
    """Tokenize English and Arabic text for BM25 keyword matching."""
    normalized = normalize_for_search(text)
    return _TOKEN_RE.findall(normalized)


def _is_authorized(chunk: RetrievedChunk, user_access_groups: Iterable[str]) -> bool:
    """Enforce document approval and access group permissions."""
    if not chunk.metadata.approved:
        return False
    allowed = set(chunk.metadata.access_groups)
    user_groups = set(user_access_groups)
    if "all_employees" in allowed:
        return True
    return bool(allowed.intersection(user_groups))


class HybridRetriever:
    """Multilingual hybrid retriever (semantic vector + BM25 keyword + metadata filtering)."""

    def __init__(self, vector_store: ChromaVectorStore) -> None:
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
        """Execute hybrid retrieval across one or more query variants."""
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

            all_chunks = self.vector_store.get_all_chunks()
        except VectorStoreError as exc:
            logger.error("retrieval_vector_store_error", error=str(exc))
            return KnowledgeSearchResult(
                status="error",
                query_used=clean_queries[0],
                chunks=[],
                error_message=str(exc),
            )

        # Filter authorized and metadata-matching chunks
        authorized_chunks = [
            c
            for c in all_chunks
            if _is_authorized(c, effective_groups)
            and (not category_filter or c.metadata.category.lower() == category_filter.lower())
            and (not language_filter or c.metadata.language == language_filter)
        ]

        if not authorized_chunks:
            return KnowledgeSearchResult(
                status="no_results",
                query_used=clean_queries[0],
                chunks=[],
            )

        authorized_ids = {c.chunk_id for c in authorized_chunks}

        # 1. Dense semantic vector search across query variants
        vector_scores: dict[str, float] = {}
        chunk_map: dict[str, RetrievedChunk] = {c.chunk_id: c for c in authorized_chunks}

        where_filter = {"approved": True}
        try:
            for q in clean_queries:
                vec_results = self.vector_store.query_similar(
                    q,
                    top_k=min(top_k * 2, len(authorized_chunks)),
                    where=where_filter,
                )
                for item in vec_results:
                    if item.chunk_id not in authorized_ids:
                        continue
                    prev = vector_scores.get(item.chunk_id, 0.0)
                    if item.vector_score > prev:
                        vector_scores[item.chunk_id] = item.vector_score
        except VectorStoreError as exc:
            logger.error("retrieval_vector_query_error", error=str(exc))
            return KnowledgeSearchResult(
                status="error",
                query_used=clean_queries[0],
                chunks=[],
                error_message=str(exc),
            )

        # 2. BM25 keyword search over authorized chunks
        corpus_tokens = [
            _tokenize_multilingual(f"{c.metadata.title} {c.metadata.category} {c.content}")
            for c in authorized_chunks
        ]
        bm25 = BM25Okapi(corpus_tokens) if corpus_tokens else None
        keyword_scores: dict[str, float] = {}

        if bm25 is not None:
            for q in clean_queries:
                q_tokens = _tokenize_multilingual(q)
                if not q_tokens:
                    continue
                raw_scores = bm25.get_scores(q_tokens)
                max_score = float(max(raw_scores)) if len(raw_scores) > 0 else 0.0
                if max_score > 0:
                    for chunk, raw in zip(authorized_chunks, raw_scores):
                        norm = float(raw) / max_score
                        prev = keyword_scores.get(chunk.chunk_id, 0.0)
                        if norm > prev:
                            keyword_scores[chunk.chunk_id] = norm
                else:
                    # Fallback for tiny KBs (e.g., 1 document) where BM25 IDF <= 0
                    q_set = set(q_tokens)
                    for chunk, doc_tokens in zip(authorized_chunks, corpus_tokens):
                        overlap = len(q_set.intersection(doc_tokens))
                        if overlap > 0:
                            norm = overlap / max(1, len(q_set))
                            prev = keyword_scores.get(chunk.chunk_id, 0.0)
                            if norm > prev:
                                keyword_scores[chunk.chunk_id] = norm

        # 3. Combine scores (weighted hybrid fusion)
        merged: list[RetrievedChunk] = []
        for cid, chunk in chunk_map.items():
            v_score = vector_scores.get(cid, 0.0)
            k_score = keyword_scores.get(cid, 0.0)
            if v_score == 0.0 and k_score == 0.0:
                continue
            hybrid = 0.72 * v_score + 0.28 * k_score
            merged.append(
                chunk.model_copy(
                    update={
                        "vector_score": round(v_score, 4),
                        "keyword_score": round(k_score, 4),
                        "hybrid_score": round(hybrid, 4),
                        "rerank_score": round(hybrid, 4),
                    }
                )
            )

        merged.sort(key=lambda c: c.hybrid_score, reverse=True)
        top_chunks = merged[:top_k]

        return KnowledgeSearchResult(
            status="success" if top_chunks else "no_results",
            query_used=" | ".join(clean_queries),
            chunks=top_chunks,
            top_score=top_chunks[0].hybrid_score if top_chunks else 0.0,
        )
