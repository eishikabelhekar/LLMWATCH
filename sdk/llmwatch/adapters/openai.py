"""OpenAI adapter: chat.completions.create and responses.create (sync, async, streaming).

Token mapping (OpenAI reports prompt tokens INCLUDING cached tokens, which matches LLMWatch semantics):
  chat:      usage.prompt_tokens, usage.completion_tokens, usage.prompt_tokens_details.cached_tokens
  responses: usage.input_tokens,  usage.output_tokens,     usage.input_tokens_details.cached_tokens
"""
from __future__ import annotations

from ..events import get
from .base import Adapter, Proxy, wrap_create


def _usage(resp) -> tuple[int, int, int]:
    u = get(resp, "usage")
    if u is None:
        return 0, 0, 0
    if get(u, "prompt_tokens") is not None:
        return int(get(u, "prompt_tokens", default=0)), int(get(u, "completion_tokens", default=0)), int(get(u, "prompt_tokens_details", "cached_tokens", default=0))
    return int(get(u, "input_tokens", default=0)), int(get(u, "output_tokens", default=0)), int(get(u, "input_tokens_details", "cached_tokens", default=0))


def _chat_chunk(chunk, state: dict) -> None:
    state.setdefault("request_id", get(chunk, "id"))
    if get(chunk, "model"):
        state["model"] = get(chunk, "model")
    for ch in get(chunk, "choices", default=[]) or []:
        delta = get(ch, "delta")
        if get(delta, "content") or get(delta, "tool_calls") or get(delta, "refusal"):
            state["_content"] = True
    if get(chunk, "usage") is not None:
        i, o, c = _usage(chunk)
        state.update(input=i, output=o, cached=c)


def _responses_chunk(event, state: dict) -> None:
    etype = get(event, "type", default="")
    if etype.endswith(".delta"):
        state["_content"] = True
    if etype in ("response.completed", "response.incomplete", "response.failed"):
        resp = get(event, "response")
        state["request_id"] = get(resp, "id")
        state["model"] = get(resp, "model")
        i, o, c = _usage(resp)
        state.update(input=i, output=o, cached=c)


def _include_usage(kwargs: dict) -> None:
    opts = dict(kwargs.get("stream_options") or {})
    opts.setdefault("include_usage", True)
    kwargs["stream_options"] = opts


CHAT = Adapter("openai", "/v1/chat/completions", _usage, lambda r: get(r, "id"), lambda r: get(r, "model"), _chat_chunk, _include_usage)
RESPONSES = Adapter("openai", "/v1/responses", _usage, lambda r: get(r, "id"), lambda r: get(r, "model"), _responses_chunk,
                    prompt_from_kwargs=lambda kw: kw.get("input"))


def wrap_openai(monitor, client, provider: str = "openai", **fields):
    """Returns a proxy of an OpenAI / AsyncOpenAI client (or any OpenAI-compatible client such as
    Groq, OpenRouter or Ollama's /v1 endpoint — pass provider="groq" etc.)."""
    chat_ad = Adapter(provider, CHAT.endpoint, CHAT.usage_from_response, CHAT.id_from_response, CHAT.model_from_response,
                      CHAT.on_chunk, CHAT.prepare_stream_kwargs)
    resp_ad = Adapter(provider, RESPONSES.endpoint, RESPONSES.usage_from_response, RESPONSES.id_from_response,
                      RESPONSES.model_from_response, RESPONSES.on_chunk, prompt_from_kwargs=RESPONSES.prompt_from_kwargs)
    overrides = {}
    chat = getattr(client, "chat", None)
    if chat is not None and hasattr(chat, "completions"):
        comps = chat.completions
        overrides["chat"] = Proxy(chat, {"completions": Proxy(comps, {"create": wrap_create(monitor, comps.create, chat_ad, fields)})})
    responses = getattr(client, "responses", None)
    if responses is not None and hasattr(responses, "create"):
        overrides["responses"] = Proxy(responses, {"create": wrap_create(monitor, responses.create, resp_ad, fields)})
    return Proxy(client, overrides)
