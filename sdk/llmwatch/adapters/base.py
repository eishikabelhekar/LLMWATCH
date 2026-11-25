"""Shared wrapping machinery for provider adapters."""
from __future__ import annotations

import functools
import inspect
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..events import prompt_fingerprint

log = logging.getLogger("llmwatch")


class Proxy:
    """Transparent proxy that overrides selected attributes and forwards everything else."""

    def __init__(self, target: Any, overrides: dict[str, Any]):
        object.__setattr__(self, "_target", target)
        object.__setattr__(self, "_overrides", overrides)

    def __getattr__(self, name):
        ov = object.__getattribute__(self, "_overrides")
        if name in ov:
            return ov[name]
        return getattr(object.__getattribute__(self, "_target"), name)

    def __setattr__(self, name, value):
        setattr(object.__getattribute__(self, "_target"), name, value)

    def __repr__(self):
        return f"<llmwatch.Proxy of {object.__getattribute__(self, '_target')!r}>"


@dataclass
class Adapter:
    provider: str
    endpoint: str
    usage_from_response: Callable[[Any], tuple[int, int, int]]
    id_from_response: Callable[[Any], str | None]
    model_from_response: Callable[[Any], str | None]
    # Called for every streamed chunk: returns (is_content, usage_tuple_or_None, request_id, model)
    on_chunk: Callable[[Any, dict], None]
    prepare_stream_kwargs: Callable[[dict], None] = lambda kw: None
    prompt_from_kwargs: Callable[[dict], Any] = lambda kw: kw.get("messages") or kw.get("input")


def _start_span(monitor, adapter: Adapter, kwargs: dict, fields: dict):
    meta = dict(fields.get("metadata") or {})
    if monitor.hash_prompts:
        fp = prompt_fingerprint({"model": kwargs.get("model"), "prompt": adapter.prompt_from_kwargs(kwargs), "system": kwargs.get("system")})
        if fp:
            meta["prompt_hash"] = fp
    extra = {k: v for k, v in fields.items() if k != "metadata"}
    return monitor.track(adapter.provider, str(kwargs.get("model") or "unknown"), endpoint=adapter.endpoint, metadata=meta, **extra)


def _complete(span, adapter: Adapter, response):
    try:
        i, o, c = adapter.usage_from_response(response)
        span.set_usage(i, o, c)
        span.set_request_id(adapter.id_from_response(response))
        span.set_model(adapter.model_from_response(response))
    except Exception:
        log.debug("llmwatch usage extraction failed", exc_info=True)
    span.finish()


class _StreamState:
    def __init__(self, span):
        self.span = span
        self.usage: dict = {"input": 0, "output": 0, "cached": 0}
        self.finished = False

    def chunk(self, adapter: Adapter, chunk):
        try:
            adapter.on_chunk(chunk, self.usage)
            if self.usage.pop("_content", False):
                self.span.mark_first_token()
            if self.usage.get("request_id"):
                self.span.set_request_id(self.usage["request_id"])
            if self.usage.get("model"):
                self.span.set_model(self.usage["model"])
        except Exception:
            log.debug("llmwatch chunk parse failed", exc_info=True)

    def finish(self, error=None):
        if self.finished:
            return
        self.finished = True
        self.span.is_streaming = True
        self.span.set_usage(self.usage["input"], self.usage["output"], self.usage["cached"])
        self.span.finish(error)


class StreamWrapper:
    """Wraps a provider's sync stream; records TTFT on the first content chunk and usage at the end."""

    def __init__(self, stream, adapter: Adapter, span):
        self._stream, self._adapter, self._state = stream, adapter, _StreamState(span)
        self._it = None

    def __iter__(self):
        return self

    def __next__(self):
        if self._it is None:
            self._it = iter(self._stream)
        try:
            chunk = next(self._it)
        except StopIteration:
            self._state.finish()
            raise
        except BaseException as exc:
            self._state.finish(exc)
            raise
        self._state.chunk(self._adapter, chunk)
        return chunk

    def __enter__(self):
        if hasattr(self._stream, "__enter__"):
            self._stream.__enter__()
        return self

    def __exit__(self, *exc):
        self._state.finish(exc[1] if exc and exc[1] else None)
        if hasattr(self._stream, "__exit__"):
            return self._stream.__exit__(*exc)
        return False

    def close(self):
        self._state.finish()
        if hasattr(self._stream, "close"):
            self._stream.close()

    def __del__(self):  # stream abandoned without exhausting it
        try:
            self._state.finish()
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self._stream, name)


class AsyncStreamWrapper:
    def __init__(self, stream, adapter: Adapter, span):
        self._stream, self._adapter, self._state = stream, adapter, _StreamState(span)
        self._it = None

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._it is None:
            self._it = self._stream.__aiter__()
        try:
            chunk = await self._it.__anext__()
        except StopAsyncIteration:
            self._state.finish()
            raise
        except BaseException as exc:
            self._state.finish(exc)
            raise
        self._state.chunk(self._adapter, chunk)
        return chunk

    async def __aenter__(self):
        if hasattr(self._stream, "__aenter__"):
            await self._stream.__aenter__()
        return self

    async def __aexit__(self, *exc):
        self._state.finish(exc[1] if exc and exc[1] else None)
        if hasattr(self._stream, "__aexit__"):
            return await self._stream.__aexit__(*exc)
        return False

    async def close(self):
        self._state.finish()
        if hasattr(self._stream, "close"):
            res = self._stream.close()
            if inspect.isawaitable(res):
                await res

    def __getattr__(self, name):
        return getattr(self._stream, name)


def wrap_create(monitor, fn, adapter: Adapter, fields: dict):
    """Wrap a `create(**kwargs)` method (sync or async). Monitoring failures never affect the call."""
    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def acreate(*args, **kwargs):
            stream = bool(kwargs.get("stream"))
            if stream:
                try:
                    adapter.prepare_stream_kwargs(kwargs)
                except Exception:
                    pass
            span = _start_span(monitor, adapter, kwargs, fields)
            try:
                resp = await fn(*args, **kwargs)
            except BaseException as exc:
                span.finish(exc)
                raise
            if stream:
                return AsyncStreamWrapper(resp, adapter, span)
            _complete(span, adapter, resp)
            return resp
        return acreate

    @functools.wraps(fn)
    def create(*args, **kwargs):
        stream = bool(kwargs.get("stream"))
        if stream:
            try:
                adapter.prepare_stream_kwargs(kwargs)
            except Exception:
                pass
        span = _start_span(monitor, adapter, kwargs, fields)
        try:
            resp = fn(*args, **kwargs)
        except BaseException as exc:
            span.finish(exc)
            raise
        if stream:
            return StreamWrapper(resp, adapter, span)
        _complete(span, adapter, resp)
        return resp
    return create
