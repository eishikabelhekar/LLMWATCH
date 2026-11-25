"""Redaction of credentials and sensitive metadata before persistence.

All telemetry content is treated as untrusted: keys and values are bounded in size and depth,
secrets are redacted by key name and by value pattern.
"""
from __future__ import annotations

import json
import re
from typing import Any

REDACTED = "[REDACTED]"

SENSITIVE_KEY = re.compile(
    r"(api[_-]?key|apikey|authorization|auth[_-]?token|access[_-]?token|refresh[_-]?token|secret|password|passwd|"
    r"cookie|session[_-]?id|credential|private[_-]?key|x-api-key|bearer|ssn|credit[_-]?card|card[_-]?number)",
    re.IGNORECASE,
)

VALUE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{16,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"lw_(?:live|test)_[A-Za-z0-9]{16,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"), "[REDACTED_TOKEN]"),
    (re.compile(r"xox[abpr]-[A-Za-z0-9\-]{10,}"), "[REDACTED_TOKEN]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9\-._~+/]{12,}=*"), "Bearer [REDACTED]"),
    (re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"), "[REDACTED_JWT]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"\b(?:\d[ -]?){13,16}\b"), "[REDACTED_NUMBER]"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "[REDACTED_EMAIL]"),
]

MAX_DEPTH = 5
MAX_STRING = 1000
MAX_KEYS = 64
MAX_LIST = 50


def redact_string(value: str) -> str:
    out = value[:MAX_STRING]
    for pattern, repl in VALUE_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def sanitize(value: Any, depth: int = 0) -> Any:
    if depth > MAX_DEPTH:
        return "[TRUNCATED]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return redact_string(value)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for i, (k, v) in enumerate(value.items()):
            if i >= MAX_KEYS:
                out["_truncated_keys"] = True
                break
            key = redact_string(str(k))[:100]
            out[key] = REDACTED if SENSITIVE_KEY.search(key) else sanitize(v, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [sanitize(v, depth + 1) for v in list(value)[:MAX_LIST]]
    return redact_string(str(value))


def sanitize_metadata(metadata: dict | None, max_bytes: int) -> dict:
    clean = sanitize(metadata or {})
    if not isinstance(clean, dict):
        return {}
    encoded = json.dumps(clean, default=str)
    if len(encoded.encode()) > max_bytes:
        # Keep only scalar top-level fields when the payload is oversized.
        scalars = {k: v for k, v in clean.items() if isinstance(v, (str, int, float, bool)) and len(str(v)) < 200}
        scalars["_truncated"] = True
        return scalars
    return clean
