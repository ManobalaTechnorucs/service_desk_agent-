"""Stack Exchange API v2.3 client for Super User (superuser.com) document retrieval."""

from __future__ import annotations

import html
import re
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any

import httpx
import structlog

from observability.metrics import metrics_collector
from rag.document_loader import LoadedDocument, compute_content_hash
from rag.text_extractor import ExtractedPage, extract_from_html
from schemas.retrieval_schema import DocumentMetadata, RetrievedChunk
from security.sanitizer import contains_sensitive_secret, redact_sensitive_data

logger = structlog.get_logger(__name__)

_INTERNAL_IP_OR_HOST_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b|\b[A-Za-z0-9\-]+\.(?:local|internal|corp)\b", re.I)


class StackExchangeClient:
    """Retrieves accepted IT troubleshooting Q&As from Super User with bounded TTL caching."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.stackexchange.com/2.3",
        site: str = "superuser",
        api_key: str = "",
        timeout_seconds: float = 8.0,
        cache_ttl_seconds: int = 300,
        cache_max_entries: int = 128,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.site = site
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.cache_ttl_seconds = cache_ttl_seconds
        self.cache_max_entries = cache_max_entries
        self._cache: OrderedDict[str, tuple[float, list[RetrievedChunk]]] = OrderedDict()
        self._cache_lock = threading.Lock()
        self._backoff_until: float = 0.0

    def _base_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {
            "site": self.site,
            "filter": "withbody",
        }
        if self.api_key:
            params["key"] = self.api_key
        return params

    def search_solutions(
        self,
        query: str,
        *,
        max_results: int = 3,
    ) -> list[RetrievedChunk]:
        """Search Super User for accepted Q&As with PII scrubbing, caching, and backoff."""
        if not query or not query.strip():
            return []

        if contains_sensitive_secret(query):
            logger.warning("stackexchange_blocked_sensitive_query")
            return []

        sanitized_query = _INTERNAL_IP_OR_HOST_RE.sub("", redact_sensitive_data(query)).strip()
        if not sanitized_query:
            return []

        cache_key = f"{sanitized_query.lower()}::{max_results}"
        now = time.monotonic()
        with self._cache_lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                expires_at, cached_chunks = cached
                if now < expires_at:
                    self._cache.move_to_end(cache_key)
                    metrics_collector.record_cache(hit=True)
                    return [c.model_copy() for c in cached_chunks]
                del self._cache[cache_key]
            if now < self._backoff_until:
                logger.warning("stackexchange_backoff_active")
                return []

        metrics_collector.record_cache(hit=False)
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                search_params = {
                    **self._base_params(),
                    "order": "desc",
                    "sort": "relevance",
                    "accepted": "True",
                    "pagesize": max_results,
                    "q": sanitized_query,
                }
                resp = client.get(f"{self.base_url}/search/advanced", params=search_params)
                resp.raise_for_status()
                data = resp.json()
                if "backoff" in data:
                    self._backoff_until = time.monotonic() + int(data["backoff"])
                items = data.get("items") or []
                if not items:
                    metrics_collector.record_external_api(success=True)
                    return []

                question_ids = [
                    str(item["question_id"])
                    for item in items
                    if item.get("question_id") is not None
                ]
                if not question_ids:
                    return []

                # Fetch answers for the matched questions
                ans_params = {
                    **self._base_params(),
                    "order": "desc",
                    "sort": "votes",
                    "pagesize": max(10, max_results * 3),
                }
                ids_path = ";".join(question_ids)
                ans_resp = client.get(
                    f"{self.base_url}/questions/{ids_path}/answers",
                    params=ans_params,
                )
                ans_resp.raise_for_status()
                ans_data = ans_resp.json()
                if "backoff" in ans_data:
                    self._backoff_until = time.monotonic() + int(ans_data["backoff"])
                answers_by_qid = self._index_best_answers(ans_data.get("items") or [])

                chunks: list[RetrievedChunk] = []
                for idx, q_item in enumerate(items):
                    qid = q_item.get("question_id")
                    if qid is None:
                        continue
                    best_ans = answers_by_qid.get(int(qid))
                    if best_ans is None:
                        continue
                    chunk = self._to_retrieved_chunk(q_item, best_ans, rank_index=idx)
                    if chunk is not None:
                        chunks.append(chunk)

                with self._cache_lock:
                    self._cache[cache_key] = (time.monotonic() + self.cache_ttl_seconds, chunks)
                    while len(self._cache) > self.cache_max_entries:
                        self._cache.popitem(last=False)

                metrics_collector.record_external_api(success=True)
                return chunks
        except Exception as exc:
            metrics_collector.record_external_api(success=False)
            logger.warning("stackexchange_retrieval_failed", error=str(exc))
            return []

    def fetch_as_documents(self, query: str, *, max_results: int = 5) -> list[LoadedDocument]:
        """Fetch Super User Q&As as LoadedDocument objects for ChromaDB ingestion."""
        chunks = self.search_solutions(query, max_results=max_results)
        docs: list[LoadedDocument] = []
        for chunk in chunks:
            docs.append(
                LoadedDocument(
                    metadata=chunk.metadata,
                    pages=[ExtractedPage(text=chunk.content, page_number=None)],
                )
            )
        return docs

    @staticmethod
    def _index_best_answers(answer_items: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
        """Pick the accepted answer (or highest-voted answer) per question_id."""
        best: dict[int, dict[str, Any]] = {}
        for ans in answer_items:
            qid = ans.get("question_id")
            if qid is None:
                continue
            qid_int = int(qid)
            is_accepted = bool(ans.get("is_accepted", False))
            prev = best.get(qid_int)
            if prev is None:
                best[qid_int] = ans
            elif is_accepted and not prev.get("is_accepted", False):
                best[qid_int] = ans
            elif is_accepted == bool(prev.get("is_accepted", False)) and int(ans.get("score", 0)) > int(prev.get("score", 0)):
                best[qid_int] = ans
        return best

    @staticmethod
    def _to_retrieved_chunk(
        question: dict[str, Any],
        answer: dict[str, Any],
        *,
        rank_index: int,
    ) -> RetrievedChunk | None:
        qid = int(question["question_id"])
        title = html.unescape(str(question.get("title") or f"Super User Question {qid}")).strip()
        link = str(question.get("link") or f"https://superuser.com/questions/{qid}")
        tags = [str(t) for t in (question.get("tags") or [])]

        q_pages = extract_from_html(str(question.get("body") or ""))
        a_pages = extract_from_html(str(answer.get("body") or ""))
        q_text = q_pages[0].text if q_pages else ""
        a_text = a_pages[0].text if a_pages else ""
        if not a_text:
            return None

        combined = f"{title}\n\nProblem Context:\n{q_text}\n\nVerified Solution (Super User Accepted Answer):\n{a_text}".strip()
        last_ts = question.get("last_activity_date")
        last_updated = (
            datetime.fromtimestamp(int(last_ts), tz=timezone.utc).date().isoformat()
            if last_ts
            else ""
        )

        # Base relevance score decays slightly by API relevance rank
        base_score = max(0.45, round(0.75 - 0.06 * rank_index, 4))
        metadata = DocumentMetadata(
            document_id=f"SU-{qid}",
            title=title,
            source_url=link,
            source_path=link,
            language="en",
            category=tags[0] if tags else "SuperUser",
            subcategory=tags[1] if len(tags) > 1 else "Community KB",
            last_updated=last_updated,
            content_hash=compute_content_hash(combined),
            access_groups=["all_employees"],
            approved=True,
            chunk_index=0,
        )
        return RetrievedChunk(
            chunk_id=f"SU-{qid}::accepted",
            content=combined,
            metadata=metadata,
            vector_score=base_score,
            keyword_score=base_score,
            hybrid_score=base_score,
            rerank_score=base_score,
        )
