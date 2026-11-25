"""Pydantic request/response schemas."""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

SLUG = r"^[a-z0-9][a-z0-9._:/\-]{0,149}$"


# ----------------------------------------------------------------------------- telemetry
class TelemetryEvent(BaseModel):
    """One LLM call. Token semantics: input_tokens includes cached_tokens (see services/pricing.py)."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_\-:.]+$",
                          description="Client-generated idempotency key; retries must reuse it.")
    request_id: str | None = Field(default=None, max_length=200)
    trace_id: str | None = Field(default=None, max_length=200)
    provider: str = Field(min_length=1, max_length=50, pattern=SLUG)
    model: str = Field(min_length=1, max_length=150)
    timestamp: datetime
    input_tokens: int = Field(default=0, ge=0, le=50_000_000)
    output_tokens: int = Field(default=0, ge=0, le=50_000_000)
    cached_tokens: int = Field(default=0, ge=0, le=50_000_000)
    latency_ms: float = Field(ge=0, le=3_600_000)
    time_to_first_token_ms: float | None = Field(default=None, ge=0, le=3_600_000)
    is_streaming: bool = False
    status: Literal["success", "error"] = "success"
    http_status: int | None = Field(default=None, ge=100, le=599)
    error_type: str | None = Field(default=None, max_length=100)
    application: str | None = Field(default=None, max_length=150)
    endpoint: str | None = Field(default=None, max_length=200)
    confirmed_cost: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=10)
    metadata: dict[str, Any] = Field(default_factory=dict)
    # Only persisted (redacted) when the workspace explicitly enables prompt storage.
    prompt: str | None = Field(default=None, max_length=200_000)
    response: str | None = Field(default=None, max_length=200_000)

    @field_validator("model")
    @classmethod
    def _model_chars(cls, v: str) -> str:
        if any(c in v for c in "\n\r\t\x00"):
            raise ValueError("model contains control characters")
        return v.strip()

    @model_validator(mode="after")
    def _consistency(self):
        if self.cached_tokens > self.input_tokens:
            raise ValueError("cached_tokens cannot exceed input_tokens (input_tokens includes cached tokens)")
        if self.time_to_first_token_ms is not None and self.time_to_first_token_ms > self.latency_ms + 1:
            raise ValueError("time_to_first_token_ms cannot exceed latency_ms")
        if self.timestamp.tzinfo is None:
            raise ValueError("timestamp must include a timezone (use UTC, e.g. 2026-01-01T00:00:00Z)")
        return self


class TelemetryBatch(BaseModel):
    events: list[TelemetryEvent] = Field(min_length=1)


class IngestResult(BaseModel):
    accepted: int
    duplicates: int
    rejected: int = 0
    errors: list[dict] = Field(default_factory=list)


# ----------------------------------------------------------------------------- projects & keys
class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9\-]{0,99}$")
    description: str | None = Field(default=None, max_length=2000)
    environment: Literal["production", "staging", "development"] = "production"


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    slug: str
    description: str | None
    environment: str
    created_at: datetime


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ApiKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    key_prefix: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiKeyCreated(ApiKeyOut):
    key: str = Field(description="Shown once. Store it securely; only a hash is kept server-side.")


# ----------------------------------------------------------------------------- budgets & alerts
class BudgetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    period: Literal["daily", "monthly"]
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    project_id: uuid.UUID | None = None
    warn_thresholds: list[int] = Field(default_factory=lambda: [50, 80, 100])

    @field_validator("warn_thresholds")
    @classmethod
    def _thr(cls, v: list[int]) -> list[int]:
        if not v or any(t <= 0 or t > 1000 for t in v):
            raise ValueError("thresholds must be percentages between 1 and 1000")
        return sorted(set(v))


class BudgetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    period: str
    amount: Decimal
    currency: str
    project_id: uuid.UUID | None
    warn_thresholds: list[int]
    active: bool
    created_at: datetime


RuleType = Literal["budget", "latency_p95", "error_rate", "spend_anomaly", "token_anomaly"]


class AlertRuleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    rule_type: RuleType
    threshold: float | None = Field(default=None, ge=0)
    budget_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    window_minutes: int = Field(default=60, ge=5, le=60 * 24 * 7)
    min_requests: int = Field(default=20, ge=1, le=1_000_000)
    cooldown_minutes: int = Field(default=60, ge=1, le=60 * 24 * 7)
    filters: dict[str, str] = Field(default_factory=dict)
    channels: list[Literal["in_app", "email", "webhook"]] = Field(default_factory=lambda: ["in_app"])
    webhook_url: HttpUrl | None = None
    email: str | None = Field(default=None, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

    @model_validator(mode="after")
    def _check(self):
        if self.rule_type == "budget" and self.budget_id is None:
            raise ValueError("budget rules require budget_id")
        if self.rule_type in ("latency_p95", "error_rate") and self.threshold is None:
            raise ValueError(f"{self.rule_type} rules require a threshold")
        if self.rule_type == "error_rate" and self.threshold is not None and self.threshold > 1:
            raise ValueError("error_rate threshold is a fraction between 0 and 1 (e.g. 0.05)")
        if "webhook" in self.channels:
            if self.webhook_url is None or self.webhook_url.scheme != "https":
                raise ValueError("webhook channel requires an https webhook_url")
        if "email" in self.channels and not self.email:
            raise ValueError("email channel requires an email address")
        unknown = set(self.filters) - {"provider", "model", "application"}
        if unknown:
            raise ValueError(f"unsupported filter keys: {sorted(unknown)}")
        return self


class AlertRuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    rule_type: str
    threshold: float | None
    budget_id: uuid.UUID | None
    project_id: uuid.UUID | None
    window_minutes: int
    min_requests: int
    cooldown_minutes: int
    filters: dict
    channels: list
    webhook_url: str | None
    email: str | None
    enabled: bool
    last_evaluated_at: datetime | None
    created_at: datetime


class AlertEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    rule_id: uuid.UUID
    severity: str
    title: str
    message: str
    value: float | None
    threshold: float | None
    status: str
    delivery: dict
    triggered_at: datetime
    acknowledged_at: datetime | None


# ----------------------------------------------------------------------------- pricing
class PricingCreate(BaseModel):
    provider: str = Field(pattern=SLUG)
    model: str = Field(min_length=1, max_length=150)
    version: str = Field(min_length=1, max_length=100)
    input_per_mtok: Decimal = Field(ge=0, max_digits=18, decimal_places=6)
    output_per_mtok: Decimal = Field(ge=0, max_digits=18, decimal_places=6)
    cached_input_per_mtok: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    effective_from: datetime
    effective_to: datetime | None = None
    source_url: HttpUrl | None = None
    is_example: bool = False
    rules: dict = Field(default_factory=dict)
    notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _range(self):
        if self.effective_to and self.effective_to <= self.effective_from:
            raise ValueError("effective_to must be after effective_from")
        for t in self.rules.get("tiers", []):
            if "min_input_tokens" not in t:
                raise ValueError("each pricing tier needs min_input_tokens")
        return self


class PricingUpdate(BaseModel):
    effective_to: datetime | None = None
    source_url: HttpUrl | None = None
    notes: str | None = Field(default=None, max_length=2000)


class PricingOut(BaseModel):
    id: uuid.UUID
    provider: str
    model: str
    version: str
    currency: str
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    cached_input_per_mtok: Decimal | None
    effective_from: datetime
    effective_to: datetime | None
    source_url: str | None
    is_example: bool
    rules: dict
    notes: str | None


# ----------------------------------------------------------------------------- workspace
class WorkspaceSettingsUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    store_prompts: bool | None = None


# ----------------------------------------------------------------------------- insights
class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    history: list[ChatMessage] = Field(default_factory=list, max_length=20)
    days: int = Field(default=30, ge=1, le=365)
    project_id: uuid.UUID | None = None


class ToolCallTrace(BaseModel):
    name: str
    arguments: dict
    result: Any


class ChatResponse(BaseModel):
    answer: str
    engine: str
    tool_calls: list[ToolCallTrace]
    date_range: dict
