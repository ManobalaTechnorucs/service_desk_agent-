"""Stack Exchange API v2.3 client for Super User (superuser.com) document retrieval."""

from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any

import httpx
import structlog

from rag.document_loader import LoadedDocument, compute_content_hash
from rag.text_extractor import ExtractedPage, extract_from_html
from schemas.retrieval_schema import DocumentMetadata, RetrievedChunk

logger = structlog.get_logger(__name__)


class StackExchangeClient:
    """Retrieves accepted IT troubleshooting Q&As from Super User via Stack Exchange API v2.3."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.stackexchange.com/2.3",
        site: str = "superuser",
        api_key: str = "",
        timeout_seconds: float = 8.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.site = site
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds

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
        """Search Super User for accepted Q&As and return them as RetrievedChunk objects."""
        if not query or not query.strip():
            return []

        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                search_params = {
                    **self._base_params(),
                    "order": "desc",
                    "sort": "relevance",
                    "accepted": "True",
                    "pagesize": max_results,
                    "q": query.strip(),
                }
                resp = client.get(f"{self.base_url}/search/advanced", params=search_params)
                resp.raise_for_status()
                data = resp.json()
                items = data.get("items") or []
                if not items:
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
                return chunks
        except Exception as exc:
            logger.warning("stackexchange_retrieval_failed", query=query, error=str(exc))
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
