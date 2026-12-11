"""Incremental knowledge base ingestion script for Azure AI Search."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import structlog

# Ensure project root is on sys.path when invoked as `python scripts/ingest_documents.py`
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from api_clients.stackexchange_client import StackExchangeClient
from config import Settings, get_settings
from rag.azure_search_store import AzureAISearchStore, IngestionStats
from rag.chunking import chunk_document
from rag.document_loader import DocumentLoader
from rag.embeddings import EmbeddingProvider, create_embedding_provider

logger = structlog.get_logger(__name__)


def ingest_knowledge_base(
    kb_dir: Path,
    settings: Settings,
    *,
    embedding_provider: EmbeddingProvider | None = None,
    vector_store: object | None = None,
    sync_deletions: bool = True,
    force_reindex: bool = False,
    superuser_queries: list[str] | None = None,
) -> IngestionStats:
    """Ingest documents incrementally from kb_dir (and optional Super User queries) into Azure AI Search."""
    provider = embedding_provider or create_embedding_provider(settings)
    store: object = vector_store or AzureAISearchStore.from_settings(settings, provider)
    loader = DocumentLoader()
    docs = loader.load_directory(kb_dir)

    if superuser_queries:
        se_client = StackExchangeClient(
            base_url=settings.stackexchange_base_url,
            site=settings.stackexchange_site,
            api_key=settings.stackexchange_api_key,
        )
        for q in superuser_queries:
            docs.extend(se_client.fetch_as_documents(q, max_results=settings.stackexchange_max_results))

    if force_reindex:
        store.reset_index()  # type: ignore[attr-defined]
        existing_hashes = {}
    else:
        store.ensure_index()  # type: ignore[attr-defined]
        existing_hashes = store.get_indexed_document_hashes()  # type: ignore[attr-defined]

    stats = IngestionStats()
    seen_doc_ids: set[str] = set()

    for doc in docs:
        doc_id = doc.metadata.document_id
        seen_doc_ids.add(doc_id)
        prev_hash = existing_hashes.get(doc_id)

        if not force_reindex and prev_hash == doc.metadata.content_hash:
            stats.skipped += 1
            continue

        chunks = chunk_document(
            doc,
            chunk_size_tokens=settings.chunk_size_tokens,
            chunk_overlap_tokens=settings.chunk_overlap_tokens,
        )
        written = store.upsert_document_chunks(doc_id, chunks)  # type: ignore[attr-defined]
        stats.total_chunks_written += written

        if prev_hash is None:
            stats.added += 1
        else:
            stats.updated += 1

    if sync_deletions:
        for old_doc_id in set(existing_hashes.keys()) - seen_doc_ids:
            store.delete_document(old_doc_id)  # type: ignore[attr-defined]
            stats.deleted += 1

    logger.info(
        "azure_search_ingestion_completed",
        added=stats.added,
        updated=stats.updated,
        skipped=stats.skipped,
        deleted=stats.deleted,
        total_chunks_written=stats.total_chunks_written,
        index_total_chunks=store.count_chunks(),  # type: ignore[attr-defined]
    )
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest bilingual IT KB documents into Azure AI Search.")
    parser.add_argument(
        "--kb-dir",
        type=Path,
        default=PROJECT_ROOT / "knowledge_base",
        help="Root directory containing knowledge base documents.",
    )
    parser.add_argument(
        "--no-sync-deletions",
        action="store_true",
        help="Do not delete documents from Azure AI Search that are missing from disk.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force re-embedding of all documents regardless of content hash.",
    )
    parser.add_argument(
        "--superuser-query",
        action="append",
        default=[],
        help="Optional Super User search query to fetch and ingest accepted Q&As into Azure AI Search.",
    )
    args = parser.parse_args()

    settings = get_settings()
    stats = ingest_knowledge_base(
        kb_dir=args.kb_dir,
        settings=settings,
        sync_deletions=not args.no_sync_deletions,
        force_reindex=args.force,
        superuser_queries=args.superuser_query,
    )
    print(
        f"Ingestion complete -> added={stats.added}, updated={stats.updated}, "
        f"skipped={stats.skipped}, deleted={stats.deleted}, chunks_written={stats.total_chunks_written}"
    )


if __name__ == "__main__":
    main()
