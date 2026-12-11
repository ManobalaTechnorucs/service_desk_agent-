"""Azure AI Search vector & hybrid store replacing ChromaDB."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

import structlog
from azure.core.credentials import AzureKeyCredential
from azure.core.exceptions import HttpResponseError, ResourceNotFoundError
from azure.identity import DefaultAzureCredential
from azure.search.documents import SearchClient
from azure.search.documents.aio import SearchClient as AsyncSearchClient
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    HnswAlgorithmConfiguration,
    HnswParameters,
    SearchableField,
    SearchField,
    SearchFieldDataType,
    SearchIndex,
    SemanticConfiguration,
    SemanticField,
    SemanticPrioritizedFields,
    SemanticSearch,
    SimpleField,
    VectorSearch,
    VectorSearchAlgorithmMetric,
    VectorSearchProfile,
)
from azure.search.documents.models import QueryType, VectorizedQuery

from config import Settings
from rag.chunking import TextChunk
from rag.embeddings import EmbeddingProvider
from schemas.retrieval_schema import DocumentMetadata, RetrievedChunk

logger = structlog.get_logger(__name__)

_SAFE_KEY_RE = re.compile(r"[^A-Za-z0-9_\-=]")


class VectorStoreError(RuntimeError):
    """Raised when Azure AI Search or the vector storage backend is unavailable."""


@dataclass
class IngestionStats:
    """Summary of an incremental knowledge base ingestion run."""

    added: int = 0
    updated: int = 0
    skipped: int = 0
    deleted: int = 0
    total_chunks_written: int = 0


def sanitize_chunk_key(chunk_id: str) -> str:
    """Convert internal chunk IDs (e.g. 'KB-001::chunk_0') into valid Azure AI Search document keys."""
    return _SAFE_KEY_RE.sub("_", chunk_id)


def _escape_odata(value: str) -> str:
    return value.replace("'", "''")


def _build_odata_filter(
    *,
    user_access_groups: Iterable[str] | None = None,
    category_filter: str | None = None,
    language_filter: str | None = None,
    approved_only: bool = True,
) -> str | None:
    clauses: list[str] = []
    if approved_only:
        clauses.append("approved eq true")

    groups = [g.strip() for g in (user_access_groups or ["all_employees"]) if g and g.strip()]
    if "all_employees" not in groups:
        groups.append("all_employees")
    group_expr = " or ".join(f"g eq '{_escape_odata(g)}'" for g in groups)
    clauses.append(f"access_groups/any(g: {group_expr})")

    if category_filter:
        clauses.append(f"category eq '{_escape_odata(category_filter)}'")
    if language_filter:
        clauses.append(f"language eq '{_escape_odata(language_filter)}'")

    return " and ".join(clauses) if clauses else None


def _doc_to_metadata(doc: dict[str, Any]) -> DocumentMetadata:
    page_val = doc.get("page_number")
    access_groups = doc.get("access_groups") or ["all_employees"]
    if isinstance(access_groups, str):
        access_groups = [g.strip() for g in access_groups.split(",") if g.strip()] or ["all_employees"]
    return DocumentMetadata(
        document_id=str(doc.get("document_id", "")),
        title=str(doc.get("title", "")),
        source_url=str(doc.get("source_url", "")),
        source_path=str(doc.get("source_path", "")),
        language=str(doc.get("language", "en")),  # type: ignore[arg-type]
        category=str(doc.get("category", "General")),
        subcategory=str(doc.get("subcategory", "General")),
        page_number=int(page_val) if isinstance(page_val, int) and page_val > 0 else None,
        last_updated=str(doc.get("last_updated", "")),
        content_hash=str(doc.get("content_hash", "")),
        access_groups=list(access_groups),
        approved=bool(doc.get("approved", True)),
        chunk_index=int(doc.get("chunk_index", 0)),
    )


class AzureAISearchStore:
    """Dedicated Azure AI Search store with HNSW vector search, BM25, RRF, and semantic ranking."""

    def __init__(
        self,
        *,
        endpoint: str,
        index_name: str,
        embedding_provider: EmbeddingProvider,
        api_key: str = "",
        admin_key: str = "",
        use_managed_identity: bool = False,
        semantic_config_name: str = "service-desk-semantic-config",
        enable_semantic_ranking: bool = True,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.endpoint = endpoint.strip().rstrip("/")
        self.index_name = index_name.strip() or "service-desk-index"
        self.embedding_provider = embedding_provider
        self.semantic_config_name = semantic_config_name
        self.enable_semantic_ranking = enable_semantic_ranking
        self.timeout_seconds = timeout_seconds

        query_secret = api_key.strip() or admin_key.strip()
        admin_secret = admin_key.strip() or api_key.strip()

        if use_managed_identity or not query_secret:
            self._query_credential: Any = DefaultAzureCredential()
        else:
            self._query_credential = AzureKeyCredential(query_secret)

        if use_managed_identity or not admin_secret:
            self._admin_credential: Any = DefaultAzureCredential()
        else:
            self._admin_credential = AzureKeyCredential(admin_secret)

        if self.endpoint:
            self._index_client: SearchIndexClient | None = SearchIndexClient(
                endpoint=self.endpoint,
                credential=self._admin_credential,
            )
            self._search_client: SearchClient | None = SearchClient(
                endpoint=self.endpoint,
                index_name=self.index_name,
                credential=self._query_credential,
            )
        else:
            self._index_client = None
            self._search_client = None
        self._async_search_client: AsyncSearchClient | None = None
        self._vector_dimensions: int | None = None

    def _require_clients(self) -> tuple[SearchIndexClient, SearchClient]:
        if not self.endpoint or self._index_client is None or self._search_client is None:
            raise VectorStoreError("AZURE_SEARCH_ENDPOINT is not configured.")
        return self._index_client, self._search_client

    @classmethod
    def from_settings(cls, settings: Settings, embedding_provider: EmbeddingProvider) -> "AzureAISearchStore":
        return cls(
            endpoint=settings.azure_search_endpoint,
            index_name=settings.azure_search_index_name,
            embedding_provider=embedding_provider,
            api_key=settings.azure_search_api_key,
            admin_key=settings.azure_search_admin_key,
            use_managed_identity=settings.azure_search_use_managed_identity,
            semantic_config_name=settings.azure_search_semantic_config,
            enable_semantic_ranking=settings.azure_search_enable_semantic_ranking,
            timeout_seconds=settings.http_timeout_seconds,
        )

    def _get_vector_dimensions(self) -> int:
        if self._vector_dimensions is None:
            probe = self.embedding_provider.embed_query("dimension probe")
            self._vector_dimensions = len(probe)
        return self._vector_dimensions

    def ensure_index(self) -> None:
        """Create the dedicated Service Desk index if missing, and validate vector dimensions."""
        index_client, _ = self._require_clients()
        dims = self._get_vector_dimensions()
        try:
            existing = index_client.get_index(self.index_name)
            for field in existing.fields:
                if field.name == "content_vector":
                    existing_dims = getattr(field, "vector_search_dimensions", None)
                    if existing_dims and existing_dims != dims:
                        raise VectorStoreError(
                            f"Azure AI Search index '{self.index_name}' vector dimension mismatch: "
                            f"index has {existing_dims}, embedding model produces {dims}."
                        )
            return
        except ResourceNotFoundError:
            pass
        except VectorStoreError:
            raise
        except Exception as exc:
            raise VectorStoreError(f"Failed to inspect Azure AI Search index '{self.index_name}': {exc}") from exc

        fields = [
            SimpleField(name="chunk_id", type=SearchFieldDataType.String, key=True, filterable=True),
            SimpleField(name="document_id", type=SearchFieldDataType.String, filterable=True),
            SearchableField(name="title", type=SearchFieldDataType.String),
            SearchableField(name="content", type=SearchFieldDataType.String),
            SearchField(
                name="content_vector",
                type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
                searchable=True,
                vector_search_dimensions=dims,
                vector_search_profile_name="service-desk-hnsw-profile",
            ),
            SimpleField(name="language", type=SearchFieldDataType.String, filterable=True),
            SimpleField(name="category", type=SearchFieldDataType.String, filterable=True),
            SimpleField(name="subcategory", type=SearchFieldDataType.String, filterable=True),
            SimpleField(name="source_path", type=SearchFieldDataType.String, filterable=False),
            SimpleField(name="source_url", type=SearchFieldDataType.String, filterable=False),
            SimpleField(name="page_number", type=SearchFieldDataType.Int32, filterable=True),
            SimpleField(
                name="access_groups",
                type=SearchFieldDataType.Collection(SearchFieldDataType.String),
                filterable=True,
            ),
            SimpleField(name="approved", type=SearchFieldDataType.Boolean, filterable=True),
            SimpleField(name="last_updated", type=SearchFieldDataType.String, filterable=True, sortable=True),
            SimpleField(name="content_hash", type=SearchFieldDataType.String, filterable=True),
            SimpleField(name="chunk_index", type=SearchFieldDataType.Int32, filterable=True, sortable=True),
        ]

        vector_search = VectorSearch(
            algorithms=[
                HnswAlgorithmConfiguration(
                    name="service-desk-hnsw",
                    parameters=HnswParameters(metric=VectorSearchAlgorithmMetric.COSINE),
                )
            ],
            profiles=[
                VectorSearchProfile(
                    name="service-desk-hnsw-profile",
                    algorithm_configuration_name="service-desk-hnsw",
                )
            ],
        )

        semantic_search = SemanticSearch(
            configurations=[
                SemanticConfiguration(
                    name=self.semantic_config_name,
                    prioritized_fields=SemanticPrioritizedFields(
                        title_field=SemanticField(field_name="title"),
                        content_fields=[SemanticField(field_name="content")],
                    ),
                )
            ]
        )

        index_def = SearchIndex(
            name=self.index_name,
            fields=fields,
            vector_search=vector_search,
            semantic_search=semantic_search,
        )
        try:
            index_client.create_index(index_def)
            logger.info("azure_search_index_created", index_name=self.index_name, dimensions=dims)
        except Exception as exc:
            raise VectorStoreError(f"Failed to create Azure AI Search index '{self.index_name}': {exc}") from exc

    def reset_index(self) -> None:
        """Delete ONLY the dedicated Service Desk index and recreate it."""
        index_client, _ = self._require_clients()
        try:
            index_client.delete_index(self.index_name)
        except ResourceNotFoundError:
            pass
        except Exception as exc:
            raise VectorStoreError(f"Failed to delete Azure AI Search index '{self.index_name}': {exc}") from exc
        self.ensure_index()

    def ping(self) -> bool:
        """Verify Azure AI Search connectivity."""
        try:
            self.count_chunks()
            return True
        except Exception:
            return False

    def count_chunks(self) -> int:
        _, search_client = self._require_clients()
        try:
            return int(search_client.get_document_count())
        except Exception as exc:
            raise VectorStoreError(f"Azure AI Search count failed: {exc}") from exc

    def get_indexed_document_hashes(self) -> dict[str, str]:
        """Return mapping of document_id -> content_hash currently stored in the index."""
        _, search_client = self._require_clients()
        try:
            results = search_client.search(
                search_text="*",
                select=["document_id", "content_hash"],
                top=1000,
            )
            hashes: dict[str, str] = {}
            for doc in results:
                doc_id = doc.get("document_id")
                chash = doc.get("content_hash")
                if doc_id and chash is not None:
                    hashes[str(doc_id)] = str(chash)
            return hashes
        except ResourceNotFoundError:
            return {}
        except Exception as exc:
            raise VectorStoreError(f"Azure AI Search read hashes failed: {exc}") from exc

    def upsert_document_chunks(self, document_id: str, chunks: list[TextChunk]) -> int:
        """Upload or update all chunks for a document, removing any stale chunks."""
        _, search_client = self._require_clients()
        self.ensure_index()
        new_keys = {sanitize_chunk_key(c.chunk_id) for c in chunks}

        # Remove stale chunks for this document_id before/after upsert
        try:
            existing = search_client.search(
                search_text="*",
                filter=f"document_id eq '{_escape_odata(document_id)}'",
                select=["chunk_id"],
                top=1000,
            )
            stale_keys = [
                {"chunk_id": str(doc["chunk_id"])}
                for doc in existing
                if str(doc.get("chunk_id", "")) not in new_keys
            ]
            if stale_keys:
                search_client.delete_documents(documents=stale_keys)
        except Exception as exc:
            logger.warning("azure_search_stale_chunk_cleanup_warning", document_id=document_id, error=str(exc))

        if not chunks:
            return 0

        embeddings = self.embedding_provider.embed_documents([c.text for c in chunks])
        docs_payload: list[dict[str, Any]] = []
        for chunk, vec in zip(chunks, embeddings, strict=True):
            meta = chunk.metadata
            docs_payload.append(
                {
                    "chunk_id": sanitize_chunk_key(chunk.chunk_id),
                    "document_id": meta.document_id,
                    "title": meta.title,
                    "content": chunk.text,
                    "content_vector": vec,
                    "language": meta.language,
                    "category": meta.category,
                    "subcategory": meta.subcategory,
                    "source_path": meta.source_path,
                    "source_url": meta.source_url,
                    "page_number": meta.page_number if meta.page_number is not None else -1,
                    "access_groups": list(meta.access_groups or ["all_employees"]),
                    "approved": bool(meta.approved),
                    "last_updated": meta.last_updated,
                    "content_hash": meta.content_hash,
                    "chunk_index": int(meta.chunk_index),
                }
            )

        try:
            results = search_client.upload_documents(documents=docs_payload)
            failed = [r for r in results if not r.succeeded]
            if failed:
                raise VectorStoreError(
                    f"Azure AI Search partial indexing failure for {document_id}: "
                    f"{len(failed)} chunk(s) failed ({failed[0].error_message})."
                )
            return len(docs_payload)
        except VectorStoreError:
            raise
        except Exception as exc:
            raise VectorStoreError(f"Azure AI Search upload failed for {document_id}: {exc}") from exc

    def delete_document(self, document_id: str) -> None:
        """Delete all chunks belonging to document_id."""
        _, search_client = self._require_clients()
        try:
            existing = search_client.search(
                search_text="*",
                filter=f"document_id eq '{_escape_odata(document_id)}'",
                select=["chunk_id"],
                top=1000,
            )
            keys = [{"chunk_id": str(doc["chunk_id"])} for doc in existing if doc.get("chunk_id")]
            if keys:
                search_client.delete_documents(documents=keys)
        except ResourceNotFoundError:
            return
        except Exception as exc:
            raise VectorStoreError(f"Azure AI Search delete failed for {document_id}: {exc}") from exc

    def hybrid_search(
        self,
        query: str,
        *,
        top_k: int = 8,
        user_access_groups: list[str] | None = None,
        category_filter: str | None = None,
        language_filter: str | None = None,
    ) -> list[RetrievedChunk]:
        """Execute Azure AI Search hybrid retrieval (BM25 + HNSW vector + RRF + optional semantic ranking)."""
        _, search_client = self._require_clients()
        try:
            query_vec = self.embedding_provider.embed_query(query)
        except Exception as exc:
            raise VectorStoreError(f"Embedding generation failed during search: {exc}") from exc

        odata_filter = _build_odata_filter(
            user_access_groups=user_access_groups,
            category_filter=category_filter,
            language_filter=language_filter,
            approved_only=True,
        )
        vector_query = VectorizedQuery(
            vector=query_vec,
            k_nearest_neighbors=top_k,
            fields="content_vector",
        )
        select_fields = [
            "chunk_id",
            "document_id",
            "title",
            "content",
            "language",
            "category",
            "subcategory",
            "source_path",
            "source_url",
            "page_number",
            "access_groups",
            "approved",
            "last_updated",
            "content_hash",
            "chunk_index",
        ]

        try:
            if self.enable_semantic_ranking:
                try:
                    results = list(
                        search_client.search(
                            search_text=query,
                            vector_queries=[vector_query],
                            filter=odata_filter,
                            select=select_fields,
                            top=top_k,
                            query_type=QueryType.SEMANTIC,
                            semantic_configuration_name=self.semantic_config_name,
                        )
                    )
                    return self._parse_search_results(results, semantic_used=True)
                except HttpResponseError as sem_exc:
                    # Gracefully fall back to standard hybrid RRF if semantic ranker is not enabled on this tier
                    logger.warning("azure_search_semantic_fallback_to_rrf", error=str(sem_exc))

            results = list(
                search_client.search(
                    search_text=query,
                    vector_queries=[vector_query],
                    filter=odata_filter,
                    select=select_fields,
                    top=top_k,
                )
            )
            return self._parse_search_results(results, semantic_used=False)
        except Exception as exc:
            raise VectorStoreError(f"Azure AI Search query failed: {exc}") from exc

    async def ahybrid_search(
        self,
        query: str,
        *,
        top_k: int = 8,
        user_access_groups: list[str] | None = None,
        category_filter: str | None = None,
        language_filter: str | None = None,
    ) -> list[RetrievedChunk]:
        """Asynchronous Azure AI Search hybrid retrieval."""
        self._require_clients()
        if self._async_search_client is None:
            self._async_search_client = AsyncSearchClient(
                endpoint=self.endpoint,
                index_name=self.index_name,
                credential=self._query_credential,
            )
        try:
            query_vec = self.embedding_provider.embed_query(query)
            odata_filter = _build_odata_filter(
                user_access_groups=user_access_groups,
                category_filter=category_filter,
                language_filter=language_filter,
                approved_only=True,
            )
            vector_query = VectorizedQuery(
                vector=query_vec,
                k_nearest_neighbors=top_k,
                fields="content_vector",
            )
            results = []
            pager = await self._async_search_client.search(
                search_text=query,
                vector_queries=[vector_query],
                filter=odata_filter,
                top=top_k,
            )
            async for item in pager:
                results.append(item)
            return self._parse_search_results(results, semantic_used=False)
        except Exception as exc:
            raise VectorStoreError(f"Azure AI Search async query failed: {exc}") from exc

    @staticmethod
    def _parse_search_results(results: list[dict[str, Any]], *, semantic_used: bool) -> list[RetrievedChunk]:
        if not results:
            return []

        raw_rrf_scores = [float(r.get("@search.score") or 0.0) for r in results]
        max_rrf = max(raw_rrf_scores) if raw_rrf_scores else 1.0
        # Azure AI Search RRF scores typically range ~0.01 to 0.05; normalize against top hit
        # while scaling conservatively so weak single-hit noise doesn't look like 1.0.
        chunks: list[RetrievedChunk] = []
        for doc in results:
            rrf_raw = float(doc.get("@search.score") or 0.0)
            rerank_raw = doc.get("@search.reranker_score")

            if semantic_used and rerank_raw is not None:
                # Azure Semantic Reranker score is in [0, 4]
                norm_score = max(0.0, min(1.0, float(rerank_raw) / 4.0))
            else:
                # Calibrated RRF score normalization: preserve relative ranking and absolute RRF signal
                rel = (rrf_raw / max_rrf) if max_rrf > 0 else 0.0
                # Typical strong hybrid RRF >= 0.028 (both BM25 + vector rank high)
                abs_boost = min(1.0, rrf_raw / 0.033) if rrf_raw > 0 else 0.0
                norm_score = max(0.0, min(1.0, 0.5 * rel + 0.5 * abs_boost))

            chunks.append(
                RetrievedChunk(
                    chunk_id=str(doc.get("chunk_id", "")),
                    content=str(doc.get("content", "")),
                    metadata=_doc_to_metadata(doc),
                    vector_score=round(norm_score, 4),
                    keyword_score=round(norm_score, 4),
                    hybrid_score=round(norm_score, 4),
                )
            )
        return chunks


class InMemoryVectorStore:
    """Lightweight in-memory vector store for offline unit tests (zero external dependencies)."""

    def __init__(self, embedding_provider: EmbeddingProvider) -> None:
        self.embedding_provider = embedding_provider
        self._chunks: dict[str, tuple[TextChunk, list[float]]] = {}

    def ensure_index(self) -> None:
        return None

    def reset_index(self) -> None:
        self._chunks.clear()

    def ping(self) -> bool:
        return True

    def count_chunks(self) -> int:
        return len(self._chunks)

    def get_indexed_document_hashes(self) -> dict[str, str]:
        return {
            chunk.metadata.document_id: chunk.metadata.content_hash
            for chunk, _ in self._chunks.values()
        }

    def upsert_document_chunks(self, document_id: str, chunks: list[TextChunk]) -> int:
        self.delete_document(document_id)
        if not chunks:
            return 0
        embeddings = self.embedding_provider.embed_documents([c.text for c in chunks])
        for chunk, vec in zip(chunks, embeddings, strict=True):
            self._chunks[chunk.chunk_id] = (chunk, vec)
        return len(chunks)

    def delete_document(self, document_id: str) -> None:
        to_del = [cid for cid, (c, _) in self._chunks.items() if c.metadata.document_id == document_id]
        for cid in to_del:
            del self._chunks[cid]

    def hybrid_search(
        self,
        query: str,
        *,
        top_k: int = 8,
        user_access_groups: list[str] | None = None,
        category_filter: str | None = None,
        language_filter: str | None = None,
    ) -> list[RetrievedChunk]:
        groups = set(user_access_groups or ["all_employees"]) | {"all_employees"}
        q_vec = self.embedding_provider.embed_query(query)
        q_tokens = set(re.findall(r"[A-Za-z0-9_\-\.]+|[\u0600-\u06FF]+", query.lower()))

        scored: list[RetrievedChunk] = []
        for chunk, vec in self._chunks.values():
            meta = chunk.metadata
            if not meta.approved:
                continue
            if not (set(meta.access_groups) & groups):
                continue
            if category_filter and meta.category.lower() != category_filter.lower():
                continue
            if language_filter and meta.language != language_filter:
                continue

            dot = sum(a * b for a, b in zip(q_vec, vec, strict=False))
            vec_sim = max(0.0, min(1.0, dot))
            doc_tokens = set(re.findall(r"[A-Za-z0-9_\-\.]+|[\u0600-\u06FF]+", f"{meta.title} {chunk.text}".lower()))
            kw_score = (len(q_tokens & doc_tokens) / max(len(q_tokens), 1)) if q_tokens else 0.0
            hybrid = 0.4 * vec_sim + 0.6 * kw_score
            scored.append(
                RetrievedChunk(
                    chunk_id=chunk.chunk_id,
                    content=chunk.text,
                    metadata=meta,
                    vector_score=round(vec_sim, 4),
                    keyword_score=round(kw_score, 4),
                    hybrid_score=round(hybrid, 4),
                )
            )
        scored.sort(key=lambda c: c.hybrid_score, reverse=True)
        return scored[:top_k]
