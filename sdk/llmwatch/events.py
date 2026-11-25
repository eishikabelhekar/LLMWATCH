"""Event helpers: IDs, trace context, error classification and metadata sanitization."""
from __future__ import annotations

import contextvars
import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any

_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("llmwatch_trace_id", default=None)

SENSITIVE_KEY = re.compile(r"(api[_-]?key|authorization|token|secret|password|cookie|session|credential|private[_-]?key)", re.I)
SECRET_VALUE = [
    re.compile(r"sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{16,}"),
    re.compile(r"lw_(?:live|test)_[A-Za-z0-9]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9\-._~+/]{12,}=*"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
]


def new_event_id() -> str:
    return uuid.uuid4().hex


def current_trace_id() -> str | None:
    return _trace_id.get()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sanitize(value: Any, depth: int = 0) -> Any:
    if depth > 4:
        return "[TRUNCATED]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        v = value[:500]
        for p in SECRET_VALUE:
            v = p.sub("[REDACTED]", v)
        return v
    if isinstance(value, dict):
        return {str(k)[:100]: ("[REDACTED]" if SENSITIVE_KEY.search(str(k)) else sanitize(v, depth + 1))
                for k, v in list(value.items())[:50]}
    if isinstance(value, (list, tuple)):
        return [sanitize(v, depth + 1) for v in list(value)[:25]]
    return sanitize(str(value), depth)


def prompt_fingerprint(payload: Any) -> str | None:
    """Stable hash of the prompt so repeated requests can be found without sending the prompt."""
    if payload is None:
        return None
    try:
        text = json.dumps(payload, sort_keys=True, default=str)
    except Exception:
        text = str(payload)
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def classify_error(exc: BaseException) -> tuple[str, int | None]:
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    name = type(exc).__name__.lower()
    if status == 429 or "ratelimit" in name:
        return "rate_limit", status or 429
    if "timeout" in name or status in (408, 504):
        return "timeout", status
    if status in (401, 403) or "authentication" in name or "permission" in name:
        return "auth", status
    if status and 400 <= status < 500 or "badrequest" in name or "invalid" in name:
        return "bad_request", status
    if status and status >= 500 or "internalserver" in name or "overloaded" in name:
        return "server_error", status
    if "connection" in name:
        return "connection", status
    return type(exc).__name__[:100], status


def get(obj: Any, *path: str, default=None):
    """Read nested attributes or dict keys (SDK objects are pydantic models; tests and raw HTTP use dicts)."""
    cur = obj
    for key in path:
        if cur is None:
            return default
        cur = cur.get(key) if isinstance(cur, dict) else getattr(cur, key, None)
    return default if cur is None else cur
