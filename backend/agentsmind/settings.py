"""Typed application settings, loaded from environment variables and `.env`.

Secrets are never given defaults. Missing required values fail at startup with a
message that says which variable to set.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "AgentsMind"
    app_env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"
    log_json: bool = True

    database_url: str = Field(default=f"sqlite:///{(REPO_ROOT / 'data' / 'agentsmind.db').as_posix()}")

    jwt_secret: SecretStr = Field(..., min_length=32)
    jwt_issuer: str = "agentsmind"
    access_token_minutes: int = Field(default=15, ge=1, le=120)
    refresh_token_days: int = Field(default=7, ge=1, le=60)

    lockout_max_attempts: int = Field(default=5, ge=3, le=20)
    lockout_minutes: int = Field(default=15, ge=1, le=1440)
    password_min_length: int = Field(default=12, ge=8, le=128)
    # Self sign-up: new accounts wait for an administrator's approval before they can sign in.
    signup_enabled: bool = True
    signup_allowed_domains: str = ""  # comma-separated, e.g. "company.pk"; empty = any email domain
    password_reset_minutes: int = Field(default=30, ge=5, le=240)

    # First-run admin. Only read when the users table is empty.
    agentsmind_admin_email: str | None = None
    agentsmind_admin_password: SecretStr | None = None

    timezone: str = "Asia/Karachi"
    demo_mode: bool = False  # sample data and the sandbox inbox/Drive; false = real data only

    queue_backend: Literal["db", "memory"] = "db"
    queue_lease_seconds: int = Field(default=60, ge=2, le=3600)
    queue_backoff_seconds: float = Field(default=2.0, ge=0.0, le=300.0)
    queue_max_attempts: int = Field(default=3, ge=1, le=20)

    # MCP servers (Phase 2). The core reaches external systems only through these.
    finance_mcp_url: str = "http://127.0.0.1:8101/mcp"
    finance_mcp_token: SecretStr | None = None
    it_mcp_url: str = "http://127.0.0.1:8102/mcp"
    it_mcp_token: SecretStr | None = None
    calendar_mcp_url: str = "http://127.0.0.1:8103/mcp"
    calendar_mcp_token: SecretStr | None = None
    workspace_mcp_url: str = "http://127.0.0.1:8104/mcp"
    workspace_mcp_token: SecretStr | None = None
    mcp_timeout_seconds: float = Field(default=15.0, ge=1, le=120)
    mcp_read_retries: int = Field(default=2, ge=0, le=5)
    # where people outside AgentsMind reach it (policy acknowledgement links in emails)
    app_public_url: str = "http://127.0.0.1:8000"
    it_portal_public_url: str = "http://127.0.0.1:8202"
    finance_portal_public_url: str = "http://127.0.0.1:8201"

    # LLM. No key = sandbox mode: agents return output labeled "Simulated".
    # LLM_PROVIDER: openai | openrouter. Empty = OpenRouter when OPENROUTER_API_KEY is set, otherwise OpenAI.
    llm_provider: str = ""
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4o-mini"
    # OpenRouter (https://openrouter.ai): one key for many models, called through the same OpenAI-style API.
    openrouter_api_key: SecretStr | None = None
    openrouter_model: str = "openai/gpt-4o-mini"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    # Performance (see docs/PERFORMANCE.md). 0 turns a cache off.
    mcp_cache_seconds: float = Field(default=30.0, ge=0, le=3600)  # read-only MCP tool results
    llm_cache_seconds: float = Field(default=3600.0, ge=0, le=86400)  # temperature-0 LLM answers
    llm_max_input_tokens: int = Field(default=12000, ge=1000, le=200000)  # prompts are trimmed to fit
    llm_max_output_tokens: int | None = Field(default=None, ge=64, le=32000)
    parallel_workers: int = Field(default=6, ge=1, le=32)  # concurrent MCP reads / CV rubric calls
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    @field_validator("llm_max_output_tokens", "openai_api_key", "openrouter_api_key", "finance_mcp_token", "it_mcp_token",
                     "calendar_mcp_token", "workspace_mcp_token", mode="before")
    @classmethod
    def _blank_is_unset(cls, v):
        """`NAME=` (empty, as in .env.example or a blank Render variable) means "not set", not an invalid value."""
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("timezone")
    @classmethod
    def _valid_tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"TIMEZONE '{v}' is not a valid IANA time zone") from exc
        return v

    @field_validator("database_url")
    @classmethod
    def _normalise_db_url(cls, v: str) -> str:
        if v.startswith("postgres://"):
            v = "postgresql+psycopg://" + v[len("postgres://"):]
        elif v.startswith("postgresql://"):  # the form Render and most hosts give
            v = "postgresql+psycopg://" + v[len("postgresql://"):]
        return v

    @field_validator("llm_provider")
    @classmethod
    def _known_provider(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("", "openai", "openrouter"):
            raise ValueError("LLM_PROVIDER must be openai or openrouter (or empty)")
        return v

    @staticmethod
    def _secret(v: SecretStr | None) -> str:
        return v.get_secret_value().strip() if v else ""

    @property
    def llm_provider_name(self) -> str:
        """'openai' or 'openrouter': the one named in LLM_PROVIDER, else OpenRouter when only its key is set."""
        if self.llm_provider:
            return self.llm_provider
        return "openrouter" if self._secret(self.openrouter_api_key) and not self._secret(self.openai_api_key) \
            else "openai"

    @property
    def llm_key(self) -> str:
        return self._secret(self.openrouter_api_key if self.llm_provider_name == "openrouter" else self.openai_api_key)

    @property
    def llm_model(self) -> str:
        return self.openrouter_model if self.llm_provider_name == "openrouter" else self.openai_model

    @property
    def llm_base_url(self) -> str | None:
        return self.openrouter_base_url if self.llm_provider_name == "openrouter" else None

    @property
    def llm_label(self) -> str:
        return "OpenRouter" if self.llm_provider_name == "openrouter" else "OpenAI"

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_key)

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    # AGENTSMIND_ENV_FILE="" disables .env loading (used by the test suite).
    env_file = os.environ.get("AGENTSMIND_ENV_FILE", str(REPO_ROOT / ".env"))
    return Settings(_env_file=env_file or None)  # type: ignore[call-arg]


def reset_settings_cache() -> None:
    get_settings.cache_clear()
