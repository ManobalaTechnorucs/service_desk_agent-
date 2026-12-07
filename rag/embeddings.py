"""Multilingual embedding generation supporting Azure OpenAI and local SentenceTransformers."""

from __future__ import annotations

import hashlib
import math
from abc import ABC, abstractmethod

import structlog

from config import Settings

logger = structlog.get_logger(__name__)


class EmbeddingProvider(ABC):
    """Abstract base class for multilingual text embedding providers."""

    @abstractmethod
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Generate embeddings for a list of document chunks."""

    @abstractmethod
    def embed_query(self, text: str) -> list[float]:
        """Generate an embedding for a single search query."""


class LocalMultilingualEmbeddingProvider(EmbeddingProvider):
    """Local multilingual embedding provider using sentence-transformers."""

    def __init__(self, model_name: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2") -> None:
        self.model_name = model_name
        self._model = None

    def _get_model(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            logger.info("loading_local_embedding_model", model=self.model_name)
            self._model = SentenceTransformer(self.model_name)
        return self._model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._get_model()
        vectors = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        return [vec.tolist() for vec in vectors]

    def embed_query(self, text: str) -> list[float]:
        model = self._get_model()
        vec = model.encode([text], normalize_embeddings=True, show_progress_bar=False)[0]
        return vec.tolist()


class AzureOpenAIEmbeddingProvider(EmbeddingProvider):
    """Azure OpenAI / Foundry v1 embedding provider."""

    def __init__(self, settings: Settings) -> None:
        from openai import AzureOpenAI, OpenAI

        self._deployment = settings.azure_openai_embedding_deployment
        endpoint = settings.azure_openai_endpoint.rstrip("/")
        if endpoint.endswith("/openai/v1"):
            self._client: AzureOpenAI | OpenAI = OpenAI(
                base_url=endpoint,
                api_key=settings.azure_openai_api_key,
            )
        else:
            self._client = AzureOpenAI(
                azure_endpoint=endpoint,
                api_key=settings.azure_openai_api_key,
                api_version=settings.azure_openai_api_version,
            )

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        response = self._client.embeddings.create(input=texts, model=self._deployment)
        return [item.embedding for item in response.data]

    def embed_query(self, text: str) -> list[float]:
        response = self._client.embeddings.create(input=[text], model=self._deployment)
        return response.data[0].embedding


class DeterministicTestEmbeddingProvider(EmbeddingProvider):
    """Lightweight deterministic embedding provider for isolated unit tests."""

    def __init__(self, dimensions: int = 128) -> None:
        self.dimensions = dimensions

    def _embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        tokens = text.lower().split()
        if not tokens:
            return vec
        for tok in tokens:
            digest = hashlib.sha256(tok.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:2], "big") % self.dimensions
            sign = 1.0 if (digest[2] % 2 == 0) else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


def create_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Instantiate the configured embedding provider."""
    if settings.has_azure_openai_embeddings and not settings.use_local_embeddings:
        logger.info("using_azure_openai_embeddings", deployment=settings.azure_openai_embedding_deployment)
        return AzureOpenAIEmbeddingProvider(settings)
    logger.info("using_local_multilingual_embeddings", model=settings.local_embedding_model)
    return LocalMultilingualEmbeddingProvider(settings.local_embedding_model)
