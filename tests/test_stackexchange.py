"""Tests for Super User (Stack Exchange API v2.3) document retrieval and fallback."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from api_clients.stackexchange_client import StackExchangeClient
from config import Settings
from rag.embeddings import DeterministicTestEmbeddingProvider
from rag.reranker import DocumentReranker
from rag.retriever import HybridRetriever
from rag.vector_store import ChromaVectorStore
from schemas.issue_schema import ExtractedIssue
from tools.knowledge_search import KnowledgeSearchTool


def test_stackexchange_client_parses_accepted_answers() -> None:
    search_payload = {
        "items": [
            {
                "question_id": 123456,
                "title": "How to flush DNS cache on Windows 11?",
                "link": "https://superuser.com/questions/123456/how-to-flush-dns",
                "tags": ["windows-11", "dns"],
                "body": "<p>My DNS resolution is stale.</p>",
                "last_activity_date": 1730000000,
                "accepted_answer_id": 654321,
            }
        ]
    }
    answers_payload = {
        "items": [
            {
                "answer_id": 654321,
                "question_id": 123456,
                "is_accepted": True,
                "score": 42,
                "body": "<ol><li>Open Command Prompt.</li><li>Run <code>ipconfig /flushdns</code>.</li></ol>",
            }
        ]
    }

    mock_search_resp = MagicMock()
    mock_search_resp.json.return_value = search_payload
    mock_search_resp.raise_for_status.return_value = None

    mock_ans_resp = MagicMock()
    mock_ans_resp.json.return_value = answers_payload
    mock_ans_resp.raise_for_status.return_value = None

    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.__exit__.return_value = None
    mock_client.get.side_effect = [mock_search_resp, mock_ans_resp]

    with patch("api_clients.stackexchange_client.httpx.Client", return_value=mock_client):
        se = StackExchangeClient(base_url="https://api.stackexchange.com/2.3", site="superuser")
        chunks = se.search_solutions("flush DNS cache Windows 11", max_results=3)

    assert len(chunks) == 1
    assert chunks[0].metadata.document_id == "SU-123456"
    assert chunks[0].metadata.source_url == "https://superuser.com/questions/123456/how-to-flush-dns"
    assert "ipconfig /flushdns" in chunks[0].content


def test_knowledge_search_falls_back_to_superuser_when_local_kb_empty(tmp_path: Path) -> None:
    store = ChromaVectorStore(
        persist_directory=tmp_path / "chroma",
        collection_name="empty_su_test",
        embedding_provider=DeterministicTestEmbeddingProvider(),
    )
    se_mock = MagicMock(spec=StackExchangeClient)
    from schemas.retrieval_schema import DocumentMetadata, RetrievedChunk

    se_mock.search_solutions.return_value = [
        RetrievedChunk(
            chunk_id="SU-999::accepted",
            content="1. Run sfc /scannow as administrator.",
            metadata=DocumentMetadata(
                document_id="SU-999",
                title="Fix corrupted Windows system files",
                source_url="https://superuser.com/questions/999",
                approved=True,
            ),
            hybrid_score=0.75,
            rerank_score=0.75,
        )
    ]

    tool = KnowledgeSearchTool(
        retriever=HybridRetriever(store),
        reranker=DocumentReranker(),
        stackexchange_client=se_mock,
    )
    issue = ExtractedIssue(
        normalized_issue="Windows system files corrupted",
        english_search_query="Windows system files corrupted",
    )
    res = tool.search_knowledge_base(issue)

    assert res.status == "success"
    assert len(res.chunks) == 1
    assert res.chunks[0].metadata.document_id == "SU-999"
    se_mock.search_solutions.assert_called_once()
