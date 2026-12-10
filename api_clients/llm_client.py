"""Async Azure OpenAI client wrapper with structured JSON support."""

from __future__ import annotations

import time

import structlog
from openai import AsyncAzureOpenAI, AsyncOpenAI

from config import Settings
from observability.metrics import metrics_collector

logger = structlog.get_logger(__name__)


class LLMClient:
    """Wrapper around AsyncAzureOpenAI / Azure Foundry v1 for chat completions and JSON outputs."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: AsyncAzureOpenAI | AsyncOpenAI | None = None
        if settings.has_azure_openai_chat:
            endpoint = settings.azure_openai_endpoint.rstrip("/")
            if endpoint.endswith("/openai/v1"):
                self._client = AsyncOpenAI(
                    base_url=endpoint,
                    api_key=settings.azure_openai_api_key,
                )
            else:
                self._client = AsyncAzureOpenAI(
                    azure_endpoint=endpoint,
                    api_key=settings.azure_openai_api_key,
                    api_version=settings.azure_openai_api_version,
                )

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    async def aclose(self) -> None:
        """Close the underlying async HTTP connection pool."""
        if self._client is not None:
            await self._client.close()

    async def chat_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
    ) -> str:
        """Generate a plain text response using Azure OpenAI."""
        if self._client is None:
            raise RuntimeError("Azure OpenAI chat client is not configured.")

        t0 = time.perf_counter()
        response = await self._client.chat.completions.create(
            model=self.settings.azure_openai_chat_deployment,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=temperature,
        )
        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        usage = getattr(response, "usage", None)
        if usage is not None:
            metrics_collector.record_llm_usage(
                int(getattr(usage, "prompt_tokens", 0) or 0),
                int(getattr(usage, "completion_tokens", 0) or 0),
            )
        logger.debug("llm_chat_text_completed", latency_ms=latency_ms)
        return (response.choices[0].message.content or "").strip()

    async def chat_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
    ) -> str:
        """Generate a strict JSON object response using Azure OpenAI."""
        if self._client is None:
            raise RuntimeError("Azure OpenAI chat client is not configured.")

        t0 = time.perf_counter()
        response = await self._client.chat.completions.create(
            model=self.settings.azure_openai_chat_deployment,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=temperature,
            response_format={"type": "json_object"},
        )
        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        usage = getattr(response, "usage", None)
        if usage is not None:
            metrics_collector.record_llm_usage(
                int(getattr(usage, "prompt_tokens", 0) or 0),
                int(getattr(usage, "completion_tokens", 0) or 0),
            )
        logger.debug("llm_chat_json_completed", latency_ms=latency_ms)
        return (response.choices[0].message.content or "{}").strip()
