"""Document reranker boosting technical term, error-code, and actionable step alignment."""

from __future__ import annotations

import re

from rag.text_extractor import normalize_for_search
from schemas.retrieval_schema import RetrievedChunk

_STEP_PATTERN = re.compile(r"(?m)^\s*(?:\d+[\.\)]|[١-٩][\.\)])\s+")
_ERROR_CODE_PATTERN = re.compile(r"\b(?:0x[0-9a-fA-F]+|ERR_[A-Z0-9_]+|[A-Z]{2,6}-\d{2,5})\b")


class DocumentReranker:
    """Reranks retrieved chunks using technical alignment and actionable structure."""

    def rerank(
        self,
        query: str,
        chunks: list[RetrievedChunk],
        *,
        top_n: int = 4,
        error_codes: list[str] | None = None,
        device: str | None = None,
        application: str | None = None,
    ) -> list[RetrievedChunk]:
        """Score and sort chunks by relevance to the specific IT issue."""
        if not chunks:
            return []

        norm_query = normalize_for_search(query)
        query_terms = {t for t in re.findall(r"[A-Za-z0-9_\-\.]+|[\u0600-\u06FF]+", norm_query) if len(t) > 2}
        target_codes = {c.lower() for c in (error_codes or [])}
        target_codes.update(m.lower() for m in _ERROR_CODE_PATTERN.findall(query))

        reranked: list[RetrievedChunk] = []
        for chunk in chunks:
            score = chunk.hybrid_score
            norm_content = normalize_for_search(f"{chunk.metadata.title}\n{chunk.content}")

            # Boost if chunk contains exact error codes mentioned by the user
            if target_codes:
                matches = sum(1 for code in target_codes if code in norm_content)
                score += 0.12 * min(matches, 2)

            # Boost if device or application name appears in title or content
            if device and normalize_for_search(device) in norm_content:
                score += 0.06
            if application and normalize_for_search(application) in norm_content:
                score += 0.08

            # Slight boost for chunks that contain numbered troubleshooting steps
            if _STEP_PATTERN.search(chunk.content):
                score += 0.04

            # Slight boost for title term overlap
            norm_title = normalize_for_search(chunk.metadata.title)
            title_hits = sum(1 for t in query_terms if t in norm_title)
            if title_hits:
                score += min(0.08, 0.03 * title_hits)

            bounded_score = round(min(1.0, max(0.0, score)), 4)
            reranked.append(chunk.model_copy(update={"rerank_score": bounded_score}))

        reranked.sort(key=lambda c: c.rerank_score, reverse=True)
        return reranked[:top_n]
