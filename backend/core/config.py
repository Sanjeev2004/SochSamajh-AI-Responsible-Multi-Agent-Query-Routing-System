from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Any

logger = logging.getLogger("medical_legal_router")
logger.setLevel(logging.INFO)

BACKEND_DIR = Path(__file__).resolve().parents[1]
BACKEND_ENV_FILE = BACKEND_DIR / ".env"


def _parse_cors_origins(value: Any) -> list[str]:
    """Accept a JSON list or comma-separated origins from config/env."""
    if value is None:
        return ["*"]
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return ["*"]
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    "BACKEND_CORS_ORIGINS must be a JSON list or comma-separated origins."
                ) from exc
            if not isinstance(parsed, list):
                raise ValueError("BACKEND_CORS_ORIGINS JSON value must be a list.")
            candidates = parsed
        else:
            candidates = raw.split(",")
    elif isinstance(value, (list, tuple, set)):
        candidates = list(value)
    else:
        raise ValueError(
            "BACKEND_CORS_ORIGINS must be a JSON list or comma-separated origins."
        )

    origins: list[str] = []
    for item in candidates:
        if not isinstance(item, str):
            raise ValueError("BACKEND_CORS_ORIGINS entries must be strings.")
        origin = item.strip()
        if origin and origin not in origins:
            origins.append(origin)
    return origins if candidates else []


class Settings(BaseSettings):
    langsmith_project: str | None = Field(
        default=None,
        validation_alias=AliasChoices("LANGSMITH_PROJECT", "langsmith_project"),
    )
    langsmith_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("LANGSMITH_API_KEY", "langsmith_api_key"),
    )
    langchain_endpoint: str | None = Field(
        default=None,
        validation_alias=AliasChoices("LANGCHAIN_ENDPOINT", "langchain_endpoint"),
    )
    
    openai_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("OPENAI_API_KEY", "openai_api_key"),
    )
    openai_model: str = Field(
        default="gpt-4o",
        validation_alias=AliasChoices("OPENAI_MODEL", "openai_model"),
    )
    openai_base_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("OPENAI_BASE_URL", "openai_base_url"),
    )
    openai_timeout_seconds: float = Field(
        default=20.0,
        validation_alias=AliasChoices("OPENAI_TIMEOUT_SECONDS", "openai_timeout_seconds"),
    )
    openai_max_retries: int = Field(
        default=1,
        validation_alias=AliasChoices("OPENAI_MAX_RETRIES", "openai_max_retries"),
    )
    
    groq_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("GROQ_API_KEY", "groq_api_key"),
    )
    groq_model: str = Field(
        default="qwen/qwen3-32b",
        validation_alias=AliasChoices("GROQ_MODEL", "groq_model"),
    )
    groq_base_url: str = Field(
        default="https://api.groq.com/openai/v1",
        validation_alias=AliasChoices("GROQ_BASE_URL", "groq_base_url"),
    )
    
    nvidia_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("NVIDIA_API_KEY", "nvidia_api_key"),
    )
    nvidia_model: str = Field(
        default="thinkingmachines/inkling-2-small",
        validation_alias=AliasChoices("NVIDIA_MODEL", "nvidia_model"),
    )
    nvidia_base_url: str = Field(
        default="https://integrate.api.nvidia.com/v1",
        validation_alias=AliasChoices("NVIDIA_BASE_URL", "nvidia_base_url"),
    )

    enable_llm: bool = Field(
        default=False,
        validation_alias=AliasChoices("ENABLE_LLM", "enable_llm"),
    )
    enable_retriever: bool = Field(
        default=False,
        validation_alias=AliasChoices("ENABLE_RETRIEVER", "enable_retriever"),
    )
    enable_semantic_router: bool = Field(
        default=False,
        validation_alias=AliasChoices("ENABLE_SEMANTIC_ROUTER", "enable_semantic_router"),
    )
    
    llm_fallback_confidence_threshold: float = Field(
        default=0.60,
        validation_alias=AliasChoices("LLM_FALLBACK_CONFIDENCE_THRESHOLD", "llm_fallback_confidence_threshold"),
    )

    # Minimum retrieval relevance score required before vector-grounded
    # medical/legal answers are accepted. Vector retrieval returns
    # `1.0 - distance` (higher is better; cosine-style distances usually give
    # roughly [-1, 1]). 0.35 is a conservative starting point for that scale,
    # not a tuned magic number; tune RETRIEVAL_MIN_SCORE on a held-out set.
    retrieval_min_score: float = Field(
        default=0.35,
        validation_alias=AliasChoices("RETRIEVAL_MIN_SCORE", "retrieval_min_score"),
    )

    # Minimum keyword-fallback overlap score for medical/legal answers.
    # Keyword retrieval returns `len(overlap) + rare_bonus` (unnormalized
    # integer >= 1 per overlapping token, higher is better), so it must not
    # share the vector similarity threshold. 2.0 requires more than one common
    # token overlap (or a rare-term match); conservative starting point, not a
    # tuned magic number; tune RETRIEVAL_MIN_KEYWORD_OVERLAP on a held-out set.
    retrieval_min_keyword_overlap: float = Field(
        default=2.0,
        validation_alias=AliasChoices(
            "RETRIEVAL_MIN_KEYWORD_OVERLAP", "retrieval_min_keyword_overlap"
        ),
    )
    
    llm_provider: str = Field(
        default="",
        validation_alias=AliasChoices("LLM_PROVIDER", "llm_provider"),
    )

    # Input and abuse-protection limits. Rate-limit state is in-memory per
    # process: it resets on restart and is not shared across workers.
    max_query_length: int = Field(
        default=2000,
        ge=1,
        validation_alias=AliasChoices("MAX_QUERY_LENGTH", "max_query_length"),
    )
    rate_limit_requests: int = Field(
        default=30,
        ge=1,
        validation_alias=AliasChoices("RATE_LIMIT_REQUESTS", "rate_limit_requests"),
    )
    rate_limit_window_seconds: float = Field(
        default=60.0,
        gt=0,
        validation_alias=AliasChoices(
            "RATE_LIMIT_WINDOW_SECONDS", "rate_limit_window_seconds"
        ),
    )
    backend_cors_origins: list[str] | str = Field(
        default_factory=lambda: ["*"],
        validation_alias=AliasChoices("BACKEND_CORS_ORIGINS", "backend_cors_origins"),
    )

    model_config = SettingsConfigDict(
        env_file=str(BACKEND_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore"
    )

    @field_validator("backend_cors_origins", mode="before")
    @classmethod
    def parse_backend_cors_origins(cls, value: Any) -> list[str]:
        return _parse_cors_origins(value)

    @field_validator("enable_llm", "enable_retriever", "enable_semantic_router", mode="before")
    @classmethod
    def parse_boolish_env_values(cls, value: Any) -> Any:
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"1", "true", "t", "yes", "y", "on"}:
                return True
            if normalized in {"0", "false", "f", "no", "n", "off", "falsey", "falsy"}:
                return False
        return value

    @model_validator(mode="after")
    def setup_provider_and_cors(self) -> Settings:
        # Resolve LLM provider mapping
        requested_provider = self.llm_provider.strip().lower()
        
        # If no provider is explicitly configured, prefer Groq when available.
        if not requested_provider:
            self.llm_provider = "groq" if self.groq_api_key else "openai"
        elif requested_provider in {"openai", "groq", "nvidia"}:
            self.llm_provider = requested_provider
        else:
            self.llm_provider = "groq" if self.groq_api_key else "openai"
            
        if self.llm_provider == "groq":
            self.openai_api_key = self.groq_api_key
            self.openai_model = self.groq_model
            self.openai_base_url = self.groq_base_url
        elif self.llm_provider == "nvidia":
            self.openai_api_key = self.nvidia_api_key
            self.openai_model = self.nvidia_model
            self.openai_base_url = self.nvidia_base_url
            
        if self.enable_llm and not self.openai_api_key:
            logger.warning(f"ENABLE_LLM is true but {self.llm_provider.upper()} API key is missing.")
            
        # Standardize CORS and always allow local development origins unless wildcard.
        dev_origins = ["http://localhost:5173", "http://localhost:5174"]
        if "*" not in self.backend_cors_origins:
            for origin in dev_origins:
                if origin not in self.backend_cors_origins:
                    self.backend_cors_origins.append(origin)

        # Set environment variables for LangSmith
        os.environ.setdefault("LANGCHAIN_TRACING_V2", os.getenv("LANGCHAIN_TRACING_V2", "false"))
        if self.langsmith_project:
            os.environ.setdefault("LANGSMITH_PROJECT", self.langsmith_project)
        if self.langsmith_api_key:
            os.environ.setdefault("LANGSMITH_API_KEY", self.langsmith_api_key)
        if self.langchain_endpoint:
            os.environ.setdefault("LANGCHAIN_ENDPOINT", self.langchain_endpoint)

        return self

    @classmethod
    def load(cls) -> "Settings":
        return cls(_env_file=BACKEND_ENV_FILE)
