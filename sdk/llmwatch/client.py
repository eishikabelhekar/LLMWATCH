"""LLMWatch client: manual recording, spans (context managers), decorators and client wrappers."""
from __future__ import annotations

import contextlib
import functools
import inspect
import logging
import time
from collections.abc import Callable
from typing import Any

from .events import _trace_id, classify_error, new_event_id, now_iso, sanitize
from .transport import NullTransport, Transport

log = logging.getLogger("llmwatch")


class Span:
    """Measures one LLM call. Use via `monitor.track(...)` as a sync or async context manager."""

    def __init__(self, monitor: LLMWatch, provider: str, model: str, **fields):
        self.monitor = monitor
        self.provider, self.model = provider, model
        self.fields = fields
        self.input_tokens = self.output_tokens = self.cached_tokens = 0
        self.request_id: str | None = None
        self.confirmed_cost: float | None = None
        self.is_streaming = bool(fields.pop("is_streaming", False))
        self._t0 = time.perf_counter()
        self._ttft: float | None = None
        self._done = False
        self.event_id = new_event_id()
        self.metadata: dict = dict(fields.pop("metadata", None) or {})

    # setters ---------------------------------------------------------------
    def set_usage(self, input_tokens: int = 0, output_tokens: int = 0, cached_tokens: int = 0) -> Span:
        self.input_tokens, self.output_tokens, self.cached_tokens = int(input_tokens or 0), int(output_tokens or 0), int(cached_tokens or 0)
        return self

    def mark_first_token(self) -> None:
        if self._ttft is None:
            self._ttft = (time.perf_counter() - self._t0) * 1000
            self.is_streaming = True

    def set_request_id(self, request_id: str | None) -> None:
        self.request_id = request_id

    def set_model(self, model: str | None) -> None:
        if model:
            self.model = model

    def set_confirmed_cost(self, cost: float) -> None:
        self.confirmed_cost = cost

    # lifecycle ---------------------------------------------------------------
    def finish(self, error: BaseException | None = None) -> None:
        if self._done:
            return
        self._done = True
        try:
            latency = (time.perf_counter() - self._t0) * 1000
            status, err_type, http = "success", None, None
            if error is not None:
                status = "error"
                err_type, http = classify_error(error)
            self.monitor.record(
                provider=self.provider, model=self.model, input_tokens=self.input_tokens, output_tokens=self.output_tokens,
                cached_tokens=min(self.cached_tokens, self.input_tokens), latency_ms=latency,
                time_to_first_token_ms=None if self._ttft is None else min(self._ttft, latency), is_streaming=self.is_streaming,
                status=status, error_type=err_type, http_status=http, request_id=self.request_id, event_id=self.event_id,
                confirmed_cost=self.confirmed_cost, metadata=self.metadata, **self.fields)
        except Exception:  # pragma: no cover
            log.debug("llmwatch span finish failed", exc_info=True)

    def __enter__(self) -> Span:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.finish(exc)
        return False  # never swallow application exceptions

    async def __aenter__(self) -> Span:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        self.finish(exc)
        return False


class LLMWatch:
    """
    monitor = LLMWatch(api_key="lw_live_...", endpoint="https://llmwatch.example.com")
    client = monitor.wrap_openai(OpenAI())
    """

    def __init__(self, api_key: str | None = None, endpoint: str | None = None, *, application: str | None = None,
                 environment: str | None = None, enabled: bool = True, capture_content: bool = False, hash_prompts: bool = True,
                 default_metadata: dict | None = None, transport: Transport | None = None, **transport_options):
        import os

        api_key = api_key or os.getenv("LLMWATCH_API_KEY")
        endpoint = endpoint or os.getenv("LLMWATCH_ENDPOINT")
        self.application = application or os.getenv("LLMWATCH_APPLICATION")
        self.capture_content = capture_content
        self.hash_prompts = hash_prompts
        self.default_metadata = dict(default_metadata or {})
        if environment:
            self.default_metadata.setdefault("environment", environment)
        if transport is not None:
            self.transport = transport
        elif enabled and api_key and endpoint:
            self.transport = Transport(endpoint, api_key, **transport_options)
        else:
            if enabled:
                log.warning("llmwatch disabled: api_key and endpoint are required")
            self.transport = NullTransport()

    # ------------------------------------------------------------------ core
    def record(self, *, provider: str, model: str, latency_ms: float, input_tokens: int = 0, output_tokens: int = 0,
               cached_tokens: int = 0, status: str = "success", time_to_first_token_ms: float | None = None,
               is_streaming: bool = False, error_type: str | None = None, http_status: int | None = None,
               request_id: str | None = None, trace_id: str | None = None, event_id: str | None = None,
               application: str | None = None, endpoint: str | None = None, confirmed_cost: float | None = None,
               metadata: dict | None = None, prompt: str | None = None, response: str | None = None, timestamp: str | None = None) -> str | None:
        """Queue one event. Never raises; returns the event_id (or None if it could not be built)."""
        try:
            meta = {**self.default_metadata, **(metadata or {})}
            ev = {
                "event_id": event_id or new_event_id(), "request_id": request_id, "trace_id": trace_id or _trace_id.get(),
                "provider": provider, "model": model, "timestamp": timestamp or now_iso(),
                "input_tokens": max(0, int(input_tokens or 0)), "output_tokens": max(0, int(output_tokens or 0)),
                "cached_tokens": max(0, int(cached_tokens or 0)), "latency_ms": round(max(0.0, float(latency_ms)), 3),
                "time_to_first_token_ms": None if time_to_first_token_ms is None else round(float(time_to_first_token_ms), 3),
                "is_streaming": bool(is_streaming), "status": status, "error_type": error_type, "http_status": http_status,
                "application": application or self.application, "endpoint": endpoint,
                "confirmed_cost": confirmed_cost, "metadata": sanitize(meta),
            }
            ev["cached_tokens"] = min(ev["cached_tokens"], ev["input_tokens"])
            if self.capture_content:
                ev["prompt"], ev["response"] = prompt, response
            self.transport.enqueue({k: v for k, v in ev.items() if v is not None or k in ("trace_id",)})
            return ev["event_id"]
        except Exception:
            log.debug("llmwatch record failed", exc_info=True)
            return None

    def track(self, provider: str, model: str, **fields) -> Span:
        """`with monitor.track("custom", "my-model") as span: ...; span.set_usage(...)`"""
        return Span(self, provider, model, **fields)

    @contextlib.contextmanager
    def trace(self, trace_id: str | None = None):
        """Group calls (e.g. one agent run) under a trace_id."""
        token = _trace_id.set(trace_id or new_event_id())
        try:
            yield _trace_id.get()
        finally:
            _trace_id.reset(token)

    def observe(self, provider: str, model: str, usage: Callable[[Any], dict] | None = None, **fields):
        """Decorator for custom/generic providers. `usage(result)` may return input/output/cached tokens."""

        def deco(fn):
            def _apply(span: Span, result):
                if usage is not None:
                    try:
                        span.set_usage(**(usage(result) or {}))
                    except Exception:
                        log.debug("llmwatch usage extractor failed", exc_info=True)

            if inspect.iscoroutinefunction(fn):
                @functools.wraps(fn)
                async def awrapper(*a, **kw):
                    span = self.track(provider, model, **fields)
                    try:
                        result = await fn(*a, **kw)
                    except BaseException as exc:
                        span.finish(exc)
                        raise
                    _apply(span, result)
                    span.finish()
                    return result
                return awrapper

            @functools.wraps(fn)
            def wrapper(*a, **kw):
                span = self.track(provider, model, **fields)
                try:
                    result = fn(*a, **kw)
                except BaseException as exc:
                    span.finish(exc)
                    raise
                _apply(span, result)
                span.finish()
                return result
            return wrapper

        return deco

    # ------------------------------------------------------------------ adapters
    def wrap_openai(self, client, **fields):
        from .adapters.openai import wrap_openai

        return wrap_openai(self, client, **fields)

    def wrap_anthropic(self, client, **fields):
        from .adapters.anthropic import wrap_anthropic

        return wrap_anthropic(self, client, **fields)

    # ------------------------------------------------------------------ lifecycle
    def flush(self, timeout: float = 10.0) -> bool:
        return self.transport.flush(timeout)

    def close(self) -> None:
        self.transport.close()

    @property
    def stats(self) -> dict:
        return dict(self.transport.stats)
