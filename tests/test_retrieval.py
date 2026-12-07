"""Tests for knowledge base ingestion, incremental updates, permissions, and failure modes."""

from __future__ import annotations

from pathlib import Path

import pytest

from config import Settings
from rag.embeddings import DeterministicTestEmbeddingProvider
from rag.reranker import DocumentReranker
from rag.retriever import HybridRetriever
from rag.vector_store import ChromaVectorStore, VectorStoreError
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

    settings = Settings(chroma_db_path=tmp_path / "chroma", chroma_collection="test_kb")
    provider = DeterministicTestEmbeddingProvider()

    # 1. Initial add
    stats1 = ingest_knowledge_base(kb_dir, settings, embedding_provider=provider)
    assert stats1.added == 1
    assert stats1.skipped == 0

    # 2. Unchanged -> skipped
    stats2 = ingest_knowledge_base(kb_dir, settings, embedding_provider=provider)
    assert stats2.added == 0
    assert stats2.skipped == 1

    # 3. Modified -> updated
    doc_path.write_text(
        "---\ndocument_id: KB-T1\ntitle: Printer Fix\n---\n1. Restart printer.\n2. Clear queue.\n",
        encoding="utf-8",
    )
    stats3 = ingest_knowledge_base(kb_dir, settings, embedding_provider=provider)
    assert stats3.updated == 1

    # 4. Deleted from disk -> deleted from ChromaDB
    doc_path.unlink()
    stats4 = ingest_knowledge_base(kb_dir, settings, embedding_provider=provider)
    assert stats4.deleted == 1


def test_empty_knowledge_base_returns_empty_status(tmp_path: Path) -> None:
    store = ChromaVectorStore(
        persist_directory=tmp_path / "chroma",
        collection_name="empty_kb",
        embedding_provider=DeterministicTestEmbeddingProvider(),
    )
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
    settings = Settings(chroma_db_path=tmp_path / "chroma", chroma_collection="perm_kb")
    provider = DeterministicTestEmbeddingProvider()
    ingest_knowledge_base(kb_dir, settings, embedding_provider=provider)

    store = ChromaVectorStore(settings.chroma_db_path, settings.chroma_collection, provider)
    retriever = HybridRetriever(store)

    # Standard employee cannot retrieve it_admins doc
    res_employee = retriever.search(["Admin Domain Controller Reset dcdiag"], user_access_groups=["all_employees"])
    assert res_employee.chunks == []

    # IT admin can retrieve it
    res_admin = retriever.search(["Admin Domain Controller Reset dcdiag"], user_access_groups=["it_admins"])
    assert len(res_admin.chunks) == 1
    assert res_admin.chunks[0].metadata.document_id == "KB-SEC"


def test_chromadb_failure_reports_system_error(tmp_path: Path) -> None:
    store = ChromaVectorStore(
        persist_directory=tmp_path / "chroma",
        collection_name="err_kb",
        embedding_provider=DeterministicTestEmbeddingProvider(),
    )

    def broken_count() -> int:
        raise VectorStoreError("Simulated ChromaDB disk failure")

    store.count_chunks = broken_count  # type: ignore[method-assign]
    tool = KnowledgeSearchTool(HybridRetriever(store), DocumentReranker())
    issue = ExtractedIssue(normalized_issue="laptop slow", english_search_query="laptop slow")
    res = tool.search_knowledge_base(issue)
    assert res.status == "error"
    assert "Simulated ChromaDB" in (res.error_message or "")
