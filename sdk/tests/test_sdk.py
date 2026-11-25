import asyncio
import json
import threading
import time
from types import SimpleNamespace as NS

import httpx
import pytest

from llmwatch import LLMWatch, Transport


class Capture:
    """In-memory transport for adapter tests."""

    def __init__(self):
        self.events = []
        self.stats = {}

    def enqueue(self, e):
        self.events.append(e)

    def flush(self, timeout=0):
        return True

    def close(self, timeout=0):
        pass


def make_monitor(**kw):
    cap = Capture()
    return LLMWatch(api_key="lw_test_x", endpoint="http://x", transport=cap, application="tests", **kw), cap


# ----------------------------------------------------------------------------- transport
def mock_transport(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_batches_are_sent_with_auth_and_events():
    seen = []

    def handler(req: httpx.Request):
        seen.append((req.headers["authorization"], json.loads(req.content)))
        return httpx.Response(202, json={"accepted": len(json.loads(req.content)["events"]), "duplicates": 0})

    m = LLMWatch(api_key="lw_test_k", endpoint="http://api", http_client=mock_transport(handler), flush_interval=0.05)
    for i in range(3):
        m.record(provider="openai", model="gpt-4o-mini", latency_ms=100 + i, input_tokens=10, output_tokens=5)
    assert m.flush(5)
    events = [e for _, body in seen for e in body["events"]]
    assert len(events) == 3 and seen[0][0] == "Bearer lw_test_k"
    assert all("application" not in e and e["latency_ms"] >= 100 for e in events)
    assert m.stats["sent"] == 3
    m.close()


def test_network_failure_never_raises_and_retries_with_backoff_reusing_event_ids():
    attempts, sleeps = [], []

    def handler(req):
        attempts.append(json.loads(req.content)["events"][0]["event_id"])
        raise httpx.ConnectError("down")

    t = Transport("http://api", "lw_test_k", http_client=mock_transport(handler), max_retries=3, backoff_base=0.1,
                  flush_interval=0.05, sleep=sleeps.append)
    m = LLMWatch(transport=t)
    eid = m.record(provider="openai", model="m", latency_ms=1)
    assert m.flush(5)
    assert len(attempts) == 4 and set(attempts) == {eid}  # same idempotency key on every retry
    assert len(sleeps) == 3 and sleeps[0] <= sleeps[1] * 1.0 + 0.1 and max(sleeps) <= 0.4 + 1e-9
    assert t.stats["dropped_after_retries"] == 1
    m.close()


def test_429_retry_after_then_success_and_4xx_not_retried():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(202, json={"accepted": 1, "duplicates": 0})

    sleeps = []
    t = Transport("http://api", "k", http_client=mock_transport(handler), flush_interval=0.05, sleep=sleeps.append)
    m = LLMWatch(transport=t)
    m.record(provider="p", model="m", latency_ms=1)
    m.flush(5)
    assert calls["n"] == 2 and t.stats["sent"] == 1 and sleeps == [0.0]

    bad = {"n": 0}

    def h401(req):
        bad["n"] += 1
        return httpx.Response(401, json={"error": {"code": "invalid_api_key"}})

    t2 = Transport("http://api", "k", http_client=mock_transport(h401), flush_interval=0.05, sleep=lambda s: None)
    m2 = LLMWatch(transport=t2)
    m2.record(provider="p", model="m", latency_ms=1)
    m2.flush(5)
    assert bad["n"] == 1 and t2.stats["rejected"] == 1
    m.close(); m2.close()


def test_full_queue_drops_without_blocking():
    gate = threading.Event()

    def handler(req):
        gate.wait(2)
        return httpx.Response(202, json={"accepted": 1})

    t = Transport("http://api", "k", http_client=mock_transport(handler), max_queue=5, max_batch=1, flush_interval=0.01)
    m = LLMWatch(transport=t)
    start = time.perf_counter()
    for _ in range(200):
        m.record(provider="p", model="m", latency_ms=1)
    assert time.perf_counter() - start < 0.5
    assert t.stats["dropped_queue_full"] > 0
    gate.set()
    m.close()


def test_disabled_without_config_is_noop():
    m = LLMWatch(api_key=None, endpoint=None)
    assert m.record(provider="p", model="m", latency_ms=1) is not None
    assert m.flush() is True


def test_metadata_is_sanitized_and_prompts_not_sent_by_default():
    m, cap = make_monitor()
    m.record(provider="p", model="m", latency_ms=1, metadata={"api_key": "sk-abc", "note": "token sk-proj-ABCDEFGHIJKLMNOPQRSTUV", "user": "u1"},
             prompt="secret prompt")
    e = cap.events[0]
    assert e["metadata"]["api_key"] == "[REDACTED]" and "[REDACTED]" in e["metadata"]["note"] and e["metadata"]["user"] == "u1"
    assert "prompt" not in e


# ----------------------------------------------------------------------------- generic integration
def test_track_context_manager_decorator_and_trace():
    m, cap = make_monitor()
    with m.trace("run-1"):
        with m.track("custom", "my-model") as span:
            span.set_usage(input_tokens=12, output_tokens=3)

        @m.observe("ollama", "llama3", usage=lambda r: {"input_tokens": r["p"], "output_tokens": r["c"]})
        def call():
            return {"p": 7, "c": 2}

        assert call() == {"p": 7, "c": 2}
    assert [e["trace_id"] for e in cap.events] == ["run-1", "run-1"]
    assert cap.events[0]["input_tokens"] == 12 and cap.events[1]["output_tokens"] == 2


def test_errors_are_recorded_and_reraised():
    m, cap = make_monitor()

    class RateLimitError(Exception):
        status_code = 429

    with pytest.raises(RateLimitError):
        with m.track("custom", "m"):
            raise RateLimitError("slow down")
    assert cap.events[0]["status"] == "error" and cap.events[0]["error_type"] == "rate_limit" and cap.events[0]["http_status"] == 429


async def test_async_decorator_and_context_manager():
    m, cap = make_monitor()

    @m.observe("custom", "m", usage=lambda r: {"input_tokens": 1, "output_tokens": 1})
    async def call():
        await asyncio.sleep(0.01)
        return "ok"

    assert await call() == "ok"
    async with m.track("custom", "m2") as s:
        s.set_usage(2, 2)
    assert len(cap.events) == 2 and cap.events[0]["latency_ms"] >= 9


# ----------------------------------------------------------------------------- OpenAI adapter
class FakeCompletions:
    def __init__(self, stream_chunks=None, raise_exc=None):
        self.stream_chunks, self.raise_exc, self.kwargs = stream_chunks, raise_exc, None

    def create(self, **kwargs):
        self.kwargs = kwargs
        if self.raise_exc:
            raise self.raise_exc
        if kwargs.get("stream"):
            def gen():
                for c in self.stream_chunks:
                    time.sleep(0.01)
                    yield c
            return gen()
        return NS(id="chatcmpl-1", model="gpt-4o-mini-2024-07-18",
                  usage=NS(prompt_tokens=120, completion_tokens=30, prompt_tokens_details=NS(cached_tokens=100)),
                  choices=[NS(message=NS(content="hi"))])


def fake_openai(comps):
    return NS(chat=NS(completions=comps), models=NS(list=lambda: ["x"]))


def test_openai_wrapper_extracts_usage_and_passes_through():
    m, cap = make_monitor()
    client = m.wrap_openai(fake_openai(FakeCompletions()))
    resp = client.chat.completions.create(model="gpt-4o-mini", messages=[{"role": "user", "content": "hi"}])
    assert resp.choices[0].message.content == "hi"
    assert client.models.list() == ["x"]  # untouched attributes still work
    e = cap.events[0]
    assert (e["input_tokens"], e["output_tokens"], e["cached_tokens"]) == (120, 30, 100)
    assert e["request_id"] == "chatcmpl-1" and e["model"] == "gpt-4o-mini-2024-07-18" and e["provider"] == "openai"
    assert len(e["metadata"]["prompt_hash"]) == 32


def test_openai_streaming_measures_ttft_and_usage():
    chunks = [NS(id="c1", model="gpt-4o", choices=[NS(delta=NS(content=None))], usage=None),
              NS(id="c1", model="gpt-4o", choices=[NS(delta=NS(content="Hel"))], usage=None),
              NS(id="c1", model="gpt-4o", choices=[NS(delta=NS(content="lo"))], usage=None),
              NS(id="c1", model="gpt-4o", choices=[], usage=NS(prompt_tokens=50, completion_tokens=2, prompt_tokens_details=None))]
    comps = FakeCompletions(stream_chunks=chunks)
    m, cap = make_monitor()
    client = m.wrap_openai(fake_openai(comps))
    out = "".join(c.choices[0].delta.content or "" for c in client.chat.completions.create(model="gpt-4o", messages=[], stream=True) if c.choices)
    assert out == "Hello"
    assert comps.kwargs["stream_options"] == {"include_usage": True}
    e = cap.events[0]
    assert e["is_streaming"] and e["input_tokens"] == 50 and e["output_tokens"] == 2
    assert 15 <= e["time_to_first_token_ms"] < e["latency_ms"]


def test_openai_error_is_recorded_and_reraised():
    class APITimeoutError(Exception):
        pass

    m, cap = make_monitor()
    client = m.wrap_openai(fake_openai(FakeCompletions(raise_exc=APITimeoutError("t"))))
    with pytest.raises(APITimeoutError):
        client.chat.completions.create(model="gpt-4o", messages=[])
    assert cap.events[0]["status"] == "error" and cap.events[0]["error_type"] == "timeout"


async def test_async_openai_wrapper():
    class AsyncComps:
        async def create(self, **kw):
            return NS(id="a1", model="gpt-4o", usage={"prompt_tokens": 5, "completion_tokens": 6})

    m, cap = make_monitor()
    client = m.wrap_openai(NS(chat=NS(completions=AsyncComps())))
    r = await client.chat.completions.create(model="gpt-4o", messages=[])
    assert r.id == "a1" and cap.events[0]["output_tokens"] == 6


def test_monitoring_bug_does_not_break_llm_call():
    class Broken:
        def enqueue(self, e):
            raise RuntimeError("boom")
        stats = {}

    m = LLMWatch(transport=Broken())
    client = m.wrap_openai(fake_openai(FakeCompletions()))
    assert client.chat.completions.create(model="gpt-4o", messages=[]).id == "chatcmpl-1"


# ----------------------------------------------------------------------------- Anthropic adapter
def test_anthropic_wrapper_normalizes_cache_tokens():
    class Msgs:
        def create(self, **kw):
            return NS(id="msg_1", model="claude-sonnet-4",
                      usage=NS(input_tokens=20, output_tokens=40, cache_read_input_tokens=1000, cache_creation_input_tokens=5))

    m, cap = make_monitor()
    client = m.wrap_anthropic(NS(messages=Msgs()))
    client.messages.create(model="claude-sonnet-4", max_tokens=10, messages=[])
    e = cap.events[0]
    assert (e["input_tokens"], e["cached_tokens"], e["output_tokens"]) == (1025, 1000, 40) and e["provider"] == "anthropic"


async def test_anthropic_async_streaming():
    events = [{"type": "message_start", "message": {"id": "msg_s", "model": "claude-haiku-3.5", "usage": {"input_tokens": 30, "output_tokens": 1}}},
              {"type": "content_block_start", "content_block": {"type": "text"}},
              {"type": "content_block_delta", "delta": {"text": "hi"}},
              {"type": "message_delta", "usage": {"output_tokens": 12}},
              {"type": "message_stop"}]

    class Stream:
        def __aiter__(self):
            async def gen():
                for e in events:
                    await asyncio.sleep(0.005)
                    yield e
            return gen()

    class Msgs:
        async def create(self, **kw):
            return Stream()

    m, cap = make_monitor()
    client = m.wrap_anthropic(NS(messages=Msgs()))
    stream = await client.messages.create(model="claude-haiku-3.5", messages=[], stream=True)
    n = 0
    async for _ in stream:
        n += 1
    assert n == 5
    e = cap.events[0]
    assert e["request_id"] == "msg_s" and e["input_tokens"] == 30 and e["output_tokens"] == 12 and e["time_to_first_token_ms"] > 0
