# llmwatch: Python monitoring SDK for LLMWatch

Captures cost, latency, time to first token, token usage and errors for every LLM call, and ships the telemetry to your LLMWatch backend without blocking or breaking your application.

```bash
pip install ./sdk            # extras: pip install "./sdk[openai,anthropic]"
```

## Quick start

```python
from openai import OpenAI
from llmwatch import LLMWatch

monitor = LLMWatch(
    api_key="YOUR_PROJECT_API_KEY",     # or env LLMWATCH_API_KEY
    endpoint="YOUR_DASHBOARD_URL",      # or env LLMWATCH_ENDPOINT, e.g. https://api.llmwatch.example.com
    application="support-bot",          # optional; enables per-application analytics
)
client = monitor.wrap_openai(OpenAI())
client.chat.completions.create(model="gpt-4o-mini", messages=[{"role": "user", "content": "Hi"}])
```

## Integrations

| Client | How | Captured |
|---|---|---|
| `OpenAI` / `AsyncOpenAI` | `monitor.wrap_openai(client)` | `chat.completions.create`, `responses.create`; non-streaming and `stream=True` (adds `stream_options.include_usage`) |
| `Anthropic` / `AsyncAnthropic` | `monitor.wrap_anthropic(client)` | `messages.create`, including `stream=True`; cache tokens normalized |
| Groq, OpenRouter, Ollama, vLLM… | `monitor.wrap_openai(client, provider="groq")` | OpenAI-compatible endpoints |
| Anything else | `monitor.track(...)`, `@monitor.observe(...)`, `monitor.record(...)` | whatever you report |

```python
# Context manager (sync or async)
with monitor.track("custom", "my-model", application="agent") as span:
    out = call_my_model(prompt)
    span.set_usage(input_tokens=out.in_tok, output_tokens=out.out_tok, cached_tokens=0)
    span.set_request_id(out.id)

# Decorator (sync or async)
@monitor.observe("vertex", "gemini-2.0-flash", usage=lambda r: {"input_tokens": r.in_tok, "output_tokens": r.out_tok})
def ask(prompt): ...

# Group an agent run
with monitor.trace("run-42"):
    ...

# Streaming measured by hand
with monitor.track("custom", "m") as span:
    for i, chunk in enumerate(stream):
        if i == 0:
            span.mark_first_token()
```

## Guarantees

- **Never interrupts your LLM call.** Every SDK code path is wrapped; telemetry errors are logged at debug level. Your own exceptions are recorded (`status="error"`, classified `error_type`) and re-raised unchanged.
- **Non-blocking.** `record` puts the event on a bounded in-memory queue (default 10,000) and returns. A daemon thread sends batches (≤100 events or every 2 s). Overflow is dropped and counted (`monitor.stats`).
- **Retries.** 429 / 5xx / network errors are retried with exponential backoff and jitter (`max_retries=5`, base 0.5 s, cap 30 s, honours `Retry-After`). 4xx errors are not retried.
- **Idempotent.** Each event has a unique `event_id` reused across retries; the server ignores duplicates.
- **Private by default.** Prompts and responses are not sent. A SHA-256 fingerprint of the prompt is sent for duplicate/caching analysis (`hash_prompts=False` disables it). Metadata is sanitized (secret-looking keys and values redacted). Opt in to content with `capture_content=True`; it is stored only if the workspace allows it.
- **Fork-safe**, flushes at interpreter exit. In serverless functions call `monitor.flush()` before returning.

## Options

`LLMWatch(api_key, endpoint, application=None, environment=None, enabled=True, capture_content=False, hash_prompts=True, default_metadata=None, max_batch=100, flush_interval=2.0, max_queue=10000, timeout=5.0, max_retries=5, backoff_base=0.5, backoff_max=30.0)`

Missing `api_key`/`endpoint` (or `enabled=False`) gives a no-op monitor.

## Token semantics

`input_tokens` **includes** cached tokens; `cached_tokens` is the cached subset. The Anthropic adapter adds `cache_read_input_tokens + cache_creation_input_tokens` to `input_tokens`.

## Tests

```bash
pip install -e ".[dev]" && pytest -q
```
