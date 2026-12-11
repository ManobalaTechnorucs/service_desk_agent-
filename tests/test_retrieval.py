"""Tests for Azure AI Search ingestion, incremental updates, permissions, hybrid search, and failure modes."""

from __future__ import annotations

from pathlib import Path

import pytest

from config import Settings, get_settings
from rag.azure_search_store import AzureAISearchStore, InMemoryVectorStore, VectorStoreError, sanitize_chunk_key
from rag.embeddings import DeterministicTestEmbeddingProvider, create_embedding_provider
from rag.reranker import DocumentReranker
from rag.retriever import HybridRetriever
from schemas.issue_schema import ExtractedIssue
from scripts.ingest_documents import ingest_knowledge_base
from tools.knowledge_search import KnowledgeSearchTool


def test_incremental_ingestion_add_skip_update_delete(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    kb_dir.mkdir()
    doc_path = kb_dir / "sample.md"
    doc_path.write_text(
        "---\ndocument_id: KB-T1\ntitle: Printer Fix\n---\n1. Restart printer.\n",
        encoding="utf-8",
    )

    settings = Settings()
    provider = DeterministicTestEmbeddingProvider()
    store = InMemoryVectorStore(provider)

    # 1. Initial add
    stats1 = ingest_knowledge_base(kb_dir, settings, embedding_provider=provider, vector_store=store)
    assert stats1.added == 1
    assert stats1.skipped == 0

    # 2. Unchanged -> skipped (duplicate prevention)
    stats2 = ingest_knowledge_base(kb_dir, settings, embedding_provider=provider, vector_store=store)
    assert stats2.added == 0
    assert stats2.skipped == 1

    # 3. Modified -> updated
    doc_path.write_text(
        "---\ndocument_id: KB-T1\ntitle: Printer Fix\n---\n1. Restart printer.\n2. Clear queue.\n",
        encoding="utf-8",
    )
    stats3 = ingest_knowledge_base(kb_dir, settings, embedding_provider=provider, vector_store=store)
    assert stats3.updated == 1

    # 4. Deleted from disk -> deleted from store
    doc_path.unlink()
    stats4 = ingest_knowledge_base(kb_dir, settings, embedding_provider=provider, vector_store=store)
    assert stats4.deleted == 1


def test_empty_knowledge_base_returns_empty_status() -> None:
    store = InMemoryVectorStore(embedding_provider=DeterministicTestEmbeddingProvider())
    retriever = HybridRetriever(store)
    result = retriever.search(["laptop is slow"])
    assert result.status == "empty_kb"
    assert result.chunks == []


def test_unauthorized_document_is_filtered_out(tmp_path: Path) -> None:
    kb_dir = tmp_path / "kb"
    kb_dir.mkdir()
    (kb_dir / "restricted.md").write_text(
        "---\ndocument_id: KB-SEC\ntitle: Admin Domain Controller Reset\naccess_groups: it_admins\n---\n1. Run dcdiag.\n",
        encoding="utf-8",
    )
    settings = Settings()
    provider = DeterministicTestEmbeddingProvider()
    store = InMemoryVectorStore(provider)
    ingest_knowledge_base(kb_dir, settings, embedding_provider=provider, vector_store=store)

    retriever = HybridRetriever(store)

    # Standard employee cannot retrieve it_admins doc
    res_employee = retriever.search(["Admin Domain Controller Reset dcdiag"], user_access_groups=["all_employees"])
    assert res_employee.chunks == []

    # IT admin can retrieve it
    res_admin = retriever.search(["Admin Domain Controller Reset dcdiag"], user_access_groups=["it_admins"])
    assert len(res_admin.chunks) == 1
    assert res_admin.chunks[0].metadata.document_id == "KB-SEC"


def test_search_service_failure_reports_system_error() -> None:
    store = InMemoryVectorStore(embedding_provider=DeterministicTestEmbeddingProvider())

    def broken_count() -> int:
        raise VectorStoreError("Simulated Azure AI Search outage")

    store.count_chunks = broken_count  # type: ignore[method-assign]
    tool = KnowledgeSearchTool(HybridRetriever(store), DocumentReranker())
    issue = ExtractedIssue(normalized_issue="laptop slow", english_search_query="laptop slow")
    res = tool.search_knowledge_base(issue)
    assert res.status == "error"
    assert "Simulated Azure AI Search" in (res.error_message or "")


def test_sanitize_chunk_key_makes_azure_safe_keys() -> None:
    assert sanitize_chunk_key("KB-001::chunk_0") == "KB-001__chunk_0"
    assert sanitize_chunk_key("SU-123/45:0") == "SU-123_45_0"


def test_live_azure_search_hybrid_en_ar_and_permissions() -> None:
    """Live integration test against configured Azure AI Search service-desk-index."""
    cfg = get_settings()
    if not cfg.has_azure_search or not cfg.has_azure_openai_embeddings:
        pytest.skip("Azure AI Search or Azure OpenAI embeddings not configured in .env")

    provider = create_embedding_provider(cfg)
    store = AzureAISearchStore.from_settings(cfg, provider)
    assert store.ping() is True
    assert store.count_chunks() >= 6

    retriever = HybridRetriever(store)

    # English query
    res_en = retriever.search(["laptop running slowly freezing"], user_access_groups=["all_employees"])
    assert res_en.status == "success"
    assert any(c.metadata.document_id == "KB-001" for c in res_en.chunks)

    # Arabic query
    res_ar = retriever.search(["انقطاع شبكة الواي فاي"], user_access_groups=["all_employees"])
    assert res_ar.status == "success"
    assert any(c.metadata.document_id == "KB-101" for c in res_ar.chunks)

    # Restricted KB-004 must NOT be returned to all_employees
    res_sec = retriever.search(["internal admin domain controller reset"], user_access_groups=["all_employees"])
    assert all(c.metadata.document_id != "KB-004" for c in res_sec.chunks)
