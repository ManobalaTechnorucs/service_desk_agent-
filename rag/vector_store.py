"""Persistent ChromaDB vector store with incremental ingestion, updates, and deletion."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import chromadb
from chromadb.config import Settings as ChromaSettings
import structlog

from rag.chunking import TextChunk
from rag.embeddings import EmbeddingProvider
from schemas.retrieval_schema import DocumentMetadata, RetrievedChunk

logger = structlog.get_logger(__name__)


class VectorStoreError(RuntimeError):
    """Raised when ChromaDB or the vector storage backend is unavailable."""


@dataclass
class IngestionStats:
    """Summary of an incremental knowledge base ingestion run."""

    added: int = 0
    updated: int = 0
    skipped: int = 0
    deleted: int = 0
    total_chunks_written: int = 0


def _metadata_to_chroma(meta: DocumentMetadata) -> dict[str, Any]:
    """Serialize DocumentMetadata into Chroma-compatible flat primitives."""
    return {
        "document_id": meta.document_id,
        "title": meta.title,
        "source_url": meta.source_url,
        "source_path": meta.source_path,
        "language": meta.language,
        "category": meta.category,
        "subcategory": meta.subcategory,
        "page_number": meta.page_number if meta.page_number is not None else -1,
        "last_updated": meta.last_updated,
        "content_hash": meta.content_hash,
        # Store comma-delimited surrounded by pipes for substring permission filtering if needed
        "access_groups": ",".join(meta.access_groups),
        "approved": meta.approved,
        "chunk_index": meta.chunk_index,
    }


def _chroma_to_metadata(raw: dict[str, Any]) -> DocumentMetadata:
    """Deserialize Chroma metadata dict back into DocumentMetadata."""
    page_val = raw.get("page_number", -1)
    access_raw = str(raw.get("access_groups", "all_employees"))
    access_groups = [g.strip() for g in access_raw.split(",") if g.strip()] or ["all_employees"]
    return DocumentMetadata(
        document_id=str(raw.get("document_id", "")),
        title=str(raw.get("title", "")),
        source_url=str(raw.get("source_url", "")),
        source_path=str(raw.get("source_path", "")),
        language=str(raw.get("language", "en")),  # type: ignore[arg-type]
        category=str(raw.get("category", "General")),
        subcategory=str(raw.get("subcategory", "General")),
        page_number=int(page_val) if isinstance(page_val, int) and page_val > 0 else None,
        last_updated=str(raw.get("last_updated", "")),
        content_hash=str(raw.get("content_hash", "")),
        access_groups=access_groups,
        approved=bool(raw.get("approved", True)),
        chunk_index=int(raw.get("chunk_index", 0)),
    )


class ChromaVectorStore:
    """Manages persistent ChromaDB storage and incremental document synchronization."""

    def __init__(
        self,
        persist_directory: Path,
        collection_name: str,
        embedding_provider: EmbeddingProvider,
    ) -> None:
        self.persist_directory = persist_directory
        self.collection_name = collection_name
        self.embedding_provider = embedding_provider
        try:
            self.persist_directory.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(
                path=str(self.persist_directory),
                settings=ChromaSettings(anonymized_telemetry=False),
            )
            self._collection = self._client.get_or_create_collection(
                name=self.collection_name,
                metadata={"hnsw:space": "cosine"},
            )
        except Exception as exc:
            raise VectorStoreError(f"Failed to initialize ChromaDB: {exc}") from exc

    def count_chunks(self) -> int:
        try:
            return self._collection.count()
        except Exception as exc:
            raise VectorStoreError(f"ChromaDB count failed: {exc}") from exc

    def get_indexed_document_hashes(self) -> dict[str, str]:
        """Return mapping of document_id -> content_hash currently stored in ChromaDB."""
        try:
            result = self._collection.get(include=["metadatas"])
        except Exception as exc:
            raise VectorStoreError(f"ChromaDB read failed: {exc}") from exc

        hashes: dict[str, str] = {}
        for meta in result.get("metadatas") or []:
            if meta and "document_id" in meta and "content_hash" in meta:
                hashes[str(meta["document_id"])] = str(meta["content_hash"])
        return hashes

    def upsert_document_chunks(self, document_id: str, chunks: list[TextChunk]) -> int:
        """Replace all chunks for a document_id and store fresh embeddings."""
        if not chunks:
            return 0
        try:
            self.delete_document(document_id)
            texts = [c.text for c in chunks]
            embeddings = self.embedding_provider.embed_documents(texts)
            self._collection.add(
                ids=[c.chunk_id for c in chunks],
                documents=texts,
                embeddings=embeddings,
                metadatas=[_metadata_to_chroma(c.metadata) for c in chunks],
            )
            return len(chunks)
        except VectorStoreError:
            raise
        except Exception as exc:
            raise VectorStoreError(f"ChromaDB upsert failed for {document_id}: {exc}") from exc

    def delete_document(self, document_id: str) -> None:
        """Delete all chunks belonging to document_id."""
        try:
            self._collection.delete(where={"document_id": document_id})
        except Exception as exc:
            raise VectorStoreError(f"ChromaDB delete failed for {document_id}: {exc}") from exc

    def reset_collection(self) -> None:
        """Drop and recreate the ChromaDB collection (e.g., when switching embedding dimensions)."""
        try:
            self._client.delete_collection(name=self.collection_name)
            self._collection = self._client.get_or_create_collection(
                name=self.collection_name,
                metadata={"hnsw:space": "cosine"},
            )
        except Exception as exc:
            raise VectorStoreError(f"ChromaDB reset_collection failed: {exc}") from exc

    def get_all_chunks(self) -> list[RetrievedChunk]:
        """Return all stored chunks (used for BM25 hybrid indexing)."""
        try:
            data = self._collection.get(include=["documents", "metadatas"])
        except Exception as exc:
            raise VectorStoreError(f"ChromaDB get_all_chunks failed: {exc}") from exc

        ids = data.get("ids") or []
        docs = data.get("documents") or []
        metas = data.get("metadatas") or []

        chunks: list[RetrievedChunk] = []
        for cid, content, meta in zip(ids, docs, metas):
            if content is None or meta is None:
                continue
            chunks.append(
                RetrievedChunk(
                    chunk_id=str(cid),
                    content=str(content),
                    metadata=_chroma_to_metadata(meta),
                )
            )
        return chunks

    def query_similar(
        self,
        query_text: str,
        top_k: int = 8,
        where: dict[str, Any] | None = None,
    ) -> list[RetrievedChunk]:
        """Perform dense vector similarity search in ChromaDB."""
        try:
            total = self._collection.count()
            if total == 0:
                return []
            n_results = min(top_k, total)
            query_vec = self.embedding_provider.embed_query(query_text)
            kwargs: dict[str, Any] = {
                "query_embeddings": [query_vec],
                "n_results": n_results,
                "include": ["documents", "metadatas", "distances"],
            }
            if where:
                kwargs["where"] = where
            result = self._collection.query(**kwargs)
        except Exception as exc:
            raise VectorStoreError(f"ChromaDB query failed: {exc}") from exc

        ids = (result.get("ids") or [[]])[0]
        docs = (result.get("documents") or [[]])[0]
        metas = (result.get("metadatas") or [[]])[0]
        dists = (result.get("distances") or [[]])[0]

        chunks: list[RetrievedChunk] = []
        for cid, content, meta, dist in zip(ids, docs, metas, dists):
            # Cosine distance in Chroma is in [0, 2]; convert to similarity in [0, 1]
            similarity = max(0.0, min(1.0, 1.0 - float(dist)))
            chunks.append(
                RetrievedChunk(
                    chunk_id=str(cid),
                    content=str(content),
                    metadata=_chroma_to_metadata(meta),
                    vector_score=similarity,
                )
            )
        return chunks
