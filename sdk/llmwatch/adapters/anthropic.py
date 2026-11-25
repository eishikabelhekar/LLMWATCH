"""Anthropic adapter: messages.create (sync, async, stream=True).

Anthropic reports `input_tokens` EXCLUDING cache reads/writes. LLMWatch normalizes to:
  input_tokens  = input_tokens + cache_read_input_tokens + cache_creation_input_tokens
  cached_tokens = cache_read_input_tokens
Cache-write premiums can be modelled with pricing rules if needed.
"""
from __future__ import annotations

from ..events import get
from .base import Adapter, Proxy, wrap_create


def _norm(u) -> tuple[int, int, int]:
    if u is None:
        return 0, 0, 0
    base = int(get(u, "input_tokens", default=0) or 0)
    read = int(get(u, "cache_read_input_tokens", default=0) or 0)
    write = int(get(u, "cache_creation_input_tokens", default=0) or 0)
    return base + read + write, int(get(u, "output_tokens", default=0) or 0), read


def _usage(resp):
    return _norm(get(resp, "usage"))


def _chunk(event, state: dict) -> None:
    t = get(event, "type", default="")
    if t == "message_start":
        msg = get(event, "message")
        state["request_id"] = get(msg, "id")
        state["model"] = get(msg, "model")
        i, o, c = _norm(get(msg, "usage"))
        state.update(input=i, cached=c, output=max(state.get("output", 0), o))
    elif t == "content_block_delta" or t == "content_block_start" and get(event, "content_block", "type") == "tool_use":
        state["_content"] = True
    elif t == "message_delta":
        u = get(event, "usage")
        if u is not None and get(u, "output_tokens") is not None:
            state["output"] = int(get(u, "output_tokens"))
        if u is not None and get(u, "input_tokens") is not None:  # newer API versions report cumulative input here
            i, _, c = _norm(u)
            if i:
                state.update(input=i, cached=c)


ANTHROPIC = Adapter("anthropic", "/v1/messages", _usage, lambda r: get(r, "id"), lambda r: get(r, "model"), _chunk,
                    prompt_from_kwargs=lambda kw: kw.get("messages"))


def wrap_anthropic(monitor, client, **fields):
    messages = getattr(client, "messages", None)
    if messages is None or not hasattr(messages, "create"):
        return client
    return Proxy(client, {"messages": Proxy(messages, {"create": wrap_create(monitor, messages.create, ANTHROPIC, fields)})})
