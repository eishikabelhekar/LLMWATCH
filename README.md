# LLMWatch — AI Cost & Latency Intelligence Dashboard

LLMWatch is an observability and cost-optimization platform for LLM applications. A Python SDK captures every LLM call (tokens, latency, time to first token, errors), a FastAPI backend prices it against a versioned pricing registry, and a Next.js dashboard turns it into percentile latency analytics, cost tracking and forecasts, model comparison, anomaly detection, budget alerts and an evidence-based optimization assistant.

```
your app ──► llmwatch SDK ──(batched, retried, idempotent)──► FastAPI ──► Postgres (Supabase, RLS)
                                                                 │
                       Next.js dashboard ◄── analytics API ◄─────┤◄── worker: rollups · anomalies · alerts · retention
```

## Deploy

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy)

`render.yaml` provisions Postgres, the API (which applies the database migrations and seeds the demo on first start) and the dashboard on Render's free plan. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for Supabase Auth and production settings.

## Highlights

| Area | What it does |
|---|---|
| **Latency** | Avg, P50/P90/P95/P99 computed from raw observations (never averaged across groups), TTFT for streaming, output tokens/s, histograms, slowest requests, threshold breach rate |
| **Cost** | Decimal-precision cost per request from a **versioned pricing registry** (input / cached input / output, tiered rules, effective dates, source URLs). Unknown prices are stored as `NULL`, never `$0`. Daily/weekly/monthly spend, per project/model/provider, most expensive requests, confirmed vs estimated cost, linear-regression month-end forecast with a range |
| **Tokens** | Input / output / cached tokens over time, by model and application, cache-hit ratio, distribution |
| **Model comparison** | Requests, avg cost, P50/P95/P99, throughput, success rate, quality score (only if you send one), Pareto frontier of cost vs P95; filterable by application |
| **Request explorer** | Search by request/trace ID, filter, sort, paginate, CSV export (formula-injection safe), request detail with the exact price version applied and the trace |
| **Anomalies** | Hybrid engine: hour-of-day seasonal baseline + MAD robust z-score, corroborated by rolling mean/σ, trailing P99 thresholds, and Isolation Forest once 10+ days of history exist. Workspace-wide and per model / provider / application, with evidence, contributors and plain-language explanations |
| **Budgets & alerts** | Daily/monthly budgets with configurable warning thresholds, P95-latency, error-rate and anomaly rules; per-period deduplication and cooldowns; in-app notifications, webhook delivery (https, public hosts only), email interface |
| **AI assistant** | Structured tool calling over 9 narrowly scoped read-only tools (no SQL). Works offline with a rule-based analyst; optionally uses OpenAI or Anthropic. Every answer shows the tool calls and metrics it used |
| **Security** | Supabase Auth JWTs verified server-side, hashed (HMAC-SHA256) ingestion keys shown once, RBAC (owner/admin/member/viewer), workspace isolation in the API **and** Postgres RLS, redaction of secrets/PII in metadata, prompts not stored by default, rate limiting, audit log, retention |
| **Demo mode** | Reproducible synthetic dataset (≈11.7k requests, 30 days, 6 providers, 8 models, 4 injected incidents), clearly labelled; runs without any LLM API credits |

## Repository layout

```
backend/            FastAPI app (app/), services (pricing, analytics, anomalies, alerts, insights…), tests/
sdk/                pip-installable `llmwatch` package + tests
frontend/           Next.js 15 + TypeScript + Tailwind + shadcn-style UI + Recharts, Playwright e2e/
supabase/           SQL migrations (schema, RLS, functions) + local-only stubs for plain Postgres
loadtest/           Locust scenarios (ingestion + dashboard)
docs/               ARCHITECTURE.md, API.md, DEPLOYMENT.md, openapi.json
docker-compose.yml  Postgres + API + worker + dashboard (+ optional Redis)
```

## Quick start (local, no Docker, no API credits)

Requirements: Python 3.11+, Node 20+.

```bash
# 1) Backend with demo data (SQLite)
cd backend
pip install -r requirements-dev.txt
export DEMO_MODE=true
python -m app.demo.seed            # ~11.7k synthetic requests over 30 days; prints a demo SDK key
uvicorn app.main:app --reload      # http://localhost:8000/docs

# 2) Dashboard
cd ../frontend
cp .env.local.example .env.local   # NEXT_PUBLIC_API_URL=http://localhost:8000
npm install
npm run dev                        # http://localhost:3000 → "Explore the demo workspace"

# 3) (optional) Background worker: rollups, anomaly detection, alerts, retention
cd ../backend && python -m app.worker
```

### With Docker

```bash
cp .env.example .env               # review secrets first
docker compose up --build          # API migrates the DB and seeds demo data on first start
```

## Instrument your app

```bash
pip install ./sdk                  # or: pip install llmwatch (once published)
```

```python
from openai import OpenAI
from llmwatch import LLMWatch

monitor = LLMWatch(api_key="YOUR_PROJECT_API_KEY", endpoint="YOUR_DASHBOARD_URL", application="support-bot")
client = monitor.wrap_openai(OpenAI())          # sync, AsyncOpenAI and stream=True are all captured

client.chat.completions.create(model="gpt-4o-mini", messages=[{"role": "user", "content": "Hello"}])
```

Anthropic: `monitor.wrap_anthropic(Anthropic())`. OpenAI-compatible APIs (Groq, OpenRouter, Ollama): `monitor.wrap_openai(client, provider="groq")`. Anything else: `with monitor.track(provider, model) as span: ...` or `@monitor.observe(...)`. See [`sdk/README.md`](sdk/README.md).

Telemetry is queued in memory and sent by a background thread in batches, retried with exponential backoff and jitter. Each event has an `event_id`, so retries never double-count. **If LLMWatch is down, your LLM calls are unaffected.**

## Cost model

Token semantics are normalized across providers: `input_tokens` includes cached tokens; `cached_tokens` is the subset billed at the cached rate.

$$C = \frac{(T_{in} - T_{cached})\,P_{in} + T_{cached}\,P_{cached} + T_{out}\,P_{out}}{1{,}000{,}000}$$

The price version is chosen by the request's timestamp and stored on the row (`pricing_version_id`), so later price changes never rewrite history. **The seeded prices are illustrative examples (`is_example = true`), not current provider prices.** Add real versions with source URLs under *Settings → Pricing registry* or `POST /api/v1/pricing` (pricing admins only, via `PRICING_ADMIN_EMAILS`).

## Testing

```bash
cd backend && pytest -q                                   # 38 tests (SQLite)
TEST_DATABASE_URL=postgresql+psycopg2://… pytest -q       # same suite on PostgreSQL
cd sdk && pytest -q                                       # 16 tests
cd frontend && npx playwright test                        # 6 e2e tests (needs API + dashboard running)
locust -f loadtest/locustfile.py --host http://localhost:8000
```

Covered: cost calculation and Decimal precision, pricing version selection, tiered rules, unknown prices, percentile correctness and mergeable histograms, ingestion validation, duplicate-event prevention, authentication (expired/forged tokens, revoked keys), workspace isolation, RBAC, model/provider filtering, CSV export, budget alerts with dedup and cooldowns, webhook SSRF guard, anomaly detection (end-to-end and false-positive checks), assistant tool scoping, recommendations never inventing savings, demo-data reproducibility, SDK retry/backoff/idempotency/queue overflow, streaming TTFT, adapter usage extraction, and "monitoring failure never breaks the LLM call".

## Status and known limitations

See the **Known limitations** section of [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md#known-limitations). The most important: analytics aggregate raw rows in pandas. This is exact, and fast for ~10–15k requests per selected range, but it does not meet the 2-second dashboard target at much higher volumes on small machines. The next step is pushing aggregation into SQL / `daily_metrics` rollups.

## Docs

- [Architecture](docs/ARCHITECTURE.md): components, data flow, algorithms, security model, limitations
- [API reference](docs/API.md) and [`openapi.json`](docs/openapi.json); live Swagger UI at `/docs`
- [Deployment](docs/DEPLOYMENT.md): Supabase, Docker, environment variables, production checklist
