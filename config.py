"""Application configuration and startup validation."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import structlog
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = structlog.get_logger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parent


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Azure OpenAI
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_api_version: str = "2024-10-21"
    azure_openai_chat_deployment: str = ""
    azure_openai_embedding_deployment: str = ""

    # Local embedding fallback
    local_embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    use_local_embeddings: bool = True

    # Azure AI Search
    azure_search_endpoint: str = ""
    azure_search_api_key: str = ""
    azure_search_admin_key: str = ""
    azure_search_index_name: str = "service-desk-index"
    azure_search_use_managed_identity: bool = False
    azure_search_semantic_config: str = "service-desk-semantic-config"
    azure_search_enable_semantic_ranking: bool = True

    # ManageEngine ServiceDesk Plus
    manageengine_deployment_type: Literal["cloud", "on_premises", ""] = "cloud"
    manageengine_base_url: str = ""
    manageengine_client_id: str = ""
    manageengine_client_secret: str = ""
    manageengine_refresh_token: str = ""
    manageengine_api_key: str = ""
    manageengine_default_requester: str = ""

    mock_ticketing_enabled: bool = True

    # Persistence
    database_url: str = f"sqlite:///{(PROJECT_ROOT / 'data' / 'conversations.db').as_posix()}"

    # Microsoft Teams / Entra ID (Phase 5)
    teams_app_id: str = ""
    teams_app_password: str = ""
    teams_app_tenant_id: str = ""
    entra_client_id: str = ""
    entra_tenant_id: str = ""
    entra_application_id_uri: str = ""
    entra_scope: str = "access_as_user"

    # Stack Exchange (Super User) Document Retrieval
    stackexchange_enabled: bool = True
    stackexchange_base_url: str = "https://api.stackexchange.com/2.3"
    stackexchange_site: str = "superuser"
    stackexchange_api_key: str = ""
    stackexchange_max_results: int = 3

    # Retrieval tuning
    chunk_size_tokens: int = 500
    chunk_overlap_tokens: int = 100
    retrieval_top_k: int = 8
    rerank_top_n: int = 4
    min_relevance_threshold: float = 0.35

    # Security & API Protection
    api_auth_key: str = ""
    allowed_tenant_id: str = ""
    allowed_email_domains: str = ""
    rate_limit_requests_per_minute: int = 30
    cors_allowed_origins: str = ""

    # Performance, Resilience & Retention
    http_timeout_seconds: float = 15.0
    conversation_ttl_hours: int = 72
    superuser_cache_ttl_seconds: int = 300
    superuser_cache_max_entries: int = 128

    log_level: str = "INFO"

    @property
    def has_azure_openai_chat(self) -> bool:
        return bool(
            self.azure_openai_endpoint
            and self.azure_openai_api_key
            and self.azure_openai_chat_deployment
        )

    @property
    def has_azure_search(self) -> bool:
        return bool(self.azure_search_endpoint.strip())

    @property
    def has_azure_openai_embeddings(self) -> bool:
        return bool(
            self.azure_openai_endpoint
            and self.azure_openai_api_key
            and self.azure_openai_embedding_deployment
        )

    @model_validator(mode="after")
    def validate_startup_configuration(self) -> "Settings":
        """Validate deployment-specific credential requirements at startup."""
        if not self.mock_ticketing_enabled:
            if not self.manageengine_base_url:
                raise ValueError(
                    "MANAGEENGINE_BASE_URL is required when MOCK_TICKETING_ENABLED=false."
                )
            if self.manageengine_deployment_type == "cloud":
                missing = [
                    name
                    for name, val in [
                        ("MANAGEENGINE_CLIENT_ID", self.manageengine_client_id),
                        ("MANAGEENGINE_CLIENT_SECRET", self.manageengine_client_secret),
                        ("MANAGEENGINE_REFRESH_TOKEN", self.manageengine_refresh_token),
                    ]
                    if not val
                ]
                if missing:
                    raise ValueError(
                        f"Missing ManageEngine Cloud credentials: {', '.join(missing)}"
                    )
            elif self.manageengine_deployment_type == "on_premises":
                if not self.manageengine_api_key:
                    raise ValueError(
                        "MANAGEENGINE_API_KEY is required for on_premises ManageEngine deployment."
                    )
            else:
                raise ValueError(
                    "MANAGEENGINE_DEPLOYMENT_TYPE must be 'cloud' or 'on_premises' when mocking is disabled."
                )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    settings = Settings()
    Path(settings.database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    return settings
