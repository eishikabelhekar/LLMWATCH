"""Application configuration loaded from environment variables."""
from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "LLMWatch"
    environment: Literal["development", "test", "production"] = "development"

    # Database. Postgres (Supabase) in production; SQLite is supported for local demo and tests.
    database_url: str = "sqlite:///./llmwatch.db"

    # Supabase Auth. Legacy projects sign JWTs with HS256 + the project JWT secret;
    # newer projects use asymmetric keys published at {SUPABASE_URL}/auth/v1/.well-known/jwks.json.
    supabase_url: str | None = None
    supabase_jwt_secret: str = "dev-only-insecure-jwt-secret-change-me-0123456789"
    supabase_jwt_audience: str = "authenticated"

    # Server-side pepper for hashing ingestion API keys (HMAC-SHA256). Never ship to the frontend.
    api_key_pepper: str = "dev-only-pepper-change-me"

    # The pricing registry is global (shared by all workspaces). Only these users may edit it.
    pricing_admin_emails: str = ""

    # Demo mode enables a passwordless demo login bound to the synthetic demo workspace.
    demo_mode: bool = False

    cors_origins: str = "http://localhost:3000"

    # Rate limits (requests per minute)
    rate_limit_ingest_per_min: int = 1200
    rate_limit_api_per_min: int = 600
    redis_url: str | None = None

    # Telemetry limits
    max_batch_size: int = 500
    max_metadata_bytes: int = 8192
    max_future_skew_seconds: int = 300

    # AI insights. "none" uses the built-in rule-based analyst that still calls the same tools.
    insights_llm_provider: Literal["none", "openai", "anthropic"] = "none"
    insights_llm_model: str | None = None
    openai_api_key: str | None = Field(default=None, repr=False)
    anthropic_api_key: str | None = Field(default=None, repr=False)

    # Background work
    run_inline_worker: bool = False
    worker_interval_seconds: int = 300

    @property
    def cors_origin_list(self) -> list[str]:
        out = []
        for o in (x.strip().rstrip("/") for x in self.cors_origins.split(",")):
            if o:
                out.append(o if "://" in o else f"https://{o}")  # hosts injected by Render have no scheme
        return out

    @field_validator("database_url")
    @classmethod
    def _normalize_db_url(cls, v: str) -> str:
        # Hosting providers hand out postgres:// or postgresql:// URLs; SQLAlchemy wants an explicit driver.
        if v.startswith("postgres://"):
            v = "postgresql://" + v[len("postgres://"):]
        if v.startswith("postgresql://"):
            v = "postgresql+psycopg2://" + v[len("postgresql://"):]
        return v

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
