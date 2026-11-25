# LLMWatch architecture

## Components

| Component | Tech | Responsibility |
|---|---|---|
| `llmwatch` SDK | Python, httpx | Wraps LLM clients, measures latency/TTFT, extracts usage, sanitizes metadata, buffers and ships telemetry |
| API | FastAPI, Pydantic v2, SQLAlchemy 2 | Ingestion, pricing, analytics, alerts, insights, auth/RBAC, OpenAPI |
| Worker | same codebase (`python -m app.worker`) | Daily rollups, anomaly detection, alert evaluation, recommendations, retention |
| Database | Supabase Postgres (SQLite for local demo/tests) | Normalized schema, RLS, unique idempotency key, partial/compound indexes |
| Dashboard | Next.js 15 App Router, TypeScript, Tailwind, shadcn-style components, Recharts, lucide | 12 sections, global URL-synced filters, dark/light theme |

## Data flow

1. **Capture.** A wrapped client call starts a `Span`. On completion the adapter reads usage from the response (or from stream events), the span records `latency_ms`, `time_to_first_token_ms` (first content chunk), status and error class. A SHA-256 *prompt fingerprint* is attached for duplicate detection; the prompt itself is not sent unless `capture_content=True`.
2. **Transport.** `Transport.enqueue` is non-blocking (bounded queue; overflow is counted and dropped). A daemon thread batches up to 100 events or 2 s, POSTs to `/api/v1/telemetry/batch`, and retries 429/5xx/network errors with exponential backoff and jitter (honouring `Retry-After`). 4xx responses are not retried. Fork-safe; flushes at exit.
3. **Ingest.** API key → HMAC-SHA256 lookup → workspace & project. Each event is validated (timezone-aware timestamp within the retention window and ≤5 min in the future, `cached ≤ input`, `TTFT ≤ latency`), metadata redacted, priced, then written with `INSERT … ON CONFLICT (workspace_id, event_id) DO NOTHING`. Duplicates, inside a batch or across retries, are counted, never stored twice.
4. **Near-real-time alerting.** After ingestion a background task evaluates the workspace's alert rules (throttled to once a minute per workspace). The worker also evaluates every 5 minutes.
5. **Query.** Dashboard endpoints load the filtered column projection (UUIDs as text, money as float for speed) and aggregate with pandas/NumPy. Frames are cached for 5 s per filter set, which keeps data fresher than the 10 s visibility target.

## Pricing engine (`services/pricing.py`)

- `model_pricing` holds versions with `effective_from` / `effective_to` (Postgres exclusion constraint prevents overlaps), per-1M prices for input, cached input and output, `rules` (e.g. long-context tiers), `source_url`, `is_example`.
- Model resolution: exact slug, else the longest registered prefix (`gpt-4o-mini-2024-07-18` → `gpt-4o-mini`), else auto-register the model with **no** price → cost `NULL` and `cost_status = "unknown"`.
- All arithmetic uses `Decimal`, quantized to 10 places with banker's rounding; stored as `NUMERIC(18,10)`.
- Provider normalization happens in the SDK: Anthropic `input_tokens + cache_read + cache_creation` → `input_tokens`, `cache_read` → `cached_tokens`; OpenAI's `prompt_tokens` already include cached tokens.
- `confirmed_cost` (if your billing pipeline supplies it) takes precedence over the estimate in totals; both are shown.

## Percentiles (`services/stats.py`)

- Request-level percentiles use NumPy's linear method (same as Postgres `percentile_cont`) on the raw latencies of the filtered set, per bucket and per model.
- Rollups (`daily_metrics.latency_histogram`) store a mergeable log-bucket histogram (γ = 1.04, ≤2% relative error). Percentiles across days/models are computed by *merging histograms*. A test verifies merged quantiles within 3% of exact, and another shows why averaging per-group P95s is wrong.

## Anomaly detection (`services/anomalies.py`)

For hourly series (workspace cost, requests, tokens, P95 latency, error rate; per-model P95; per-provider error rate; per-application tokens):

1. **Seasonal baseline**: median of the same hour of day over the previous 7 days.
2. **Robust z-score**: `0.6745 · residual / MAD` over a trailing week, with noise floors (binomial for error rates, Poisson for counts, relative for cost/tokens/latency) so quiet hours do not explode.
3. **Corroboration**: rolling mean/σ z ≥ 3, value above the trailing P99, Isolation Forest outlier (multivariate, only with ≥10 days of hourly history).
4. **Decision**: robust z ≥ 4.5 with at least one corroborating method, or z ≥ 8; the change must be ≥30% above baseline; rate metrics require a minimum sample.
5. Consecutive hours merge into one event with peak, baseline, methods, top contributing models, severity, and an explanation. Events are deduplicated by `(metric, dimension, window_start)` and can be resolved or ignored.

On the demo dataset the engine finds all four injected incidents (spend spike, OpenAI error spike, Sonnet latency degradation, RAG token bloat), each localized to the right model, provider or application. Low-severity detections from random variation also appear.

## Alerts (`services/alerts.py`)

- Rule types: `budget`, `latency_p95`, `error_rate`, `spend_anomaly`, `token_anomaly`, with optional provider/model/application filters.
- Budgets fire **once per threshold per period** (dedup key `budget:{id}:{period}:{threshold}`); only the highest crossed threshold fires.
- Metric rules use a sliding window plus `min_requests` and a **cooldown** per rule.
- Notifiers: `InAppNotifier` (the stored `alert_event`), `WebhookNotifier` (https only, DNS-resolved public addresses only, no redirects, 5 s timeout), `EmailNotifier` (interface stub; plug in a provider). Delivery results are stored per event.

## AI insights (`services/insights.py`)

- `Toolbox` exposes read-only tools bound server-side to the caller's workspace (and optional project): `get_cost_breakdown`, `compare_models`, `get_latency_percentiles`, `find_expensive_requests`, `get_token_usage`, `get_budget_status`, `get_cost_forecast`, `get_anomalies`, `find_repeated_requests`. Arguments are allow-listed against each JSON schema; unknown arguments are dropped.
- **LLM engine** (when `INSIGHTS_LLM_PROVIDER` is set): OpenAI Chat Completions or Anthropic Messages tool calling over HTTPX, up to 6 tool rounds, with a system prompt that forbids invented numbers and treats tool output as untrusted.
- **Rule-based engine** (default): routes the question to tools and writes a templated answer from the returned numbers, with date ranges.
- Recommendations report savings only when they can be measured (exact-repeat caching: the cost of the repeats, labelled as an upper bound). Prompt-compression and model-evaluation suggestions report no savings figure, state the evidence, and require a quality evaluation. Model suggestions only compare models serving the **same application**.

## Security model

| Concern | Implementation |
|---|---|
| Dashboard auth | Supabase access tokens verified on every request (HS256 secret or JWKS for asymmetric keys; `aud=authenticated`, expiry enforced). First login creates a profile, a personal workspace and a default project |
| Ingestion auth | `lw_live_…` keys, 40 random characters; only `HMAC-SHA256(pepper, key)` is stored; shown once; revocable; `last_used_at` tracked |
| Authorization | Every route resolves the caller's membership; `X-Workspace-Id` must be a workspace they belong to (404 otherwise); roles gate writes (viewer read-only, member edits projects/budgets/alerts, admin manages keys and settings). The global pricing registry needs `PRICING_ADMIN_EMAILS` |
| Isolation in depth | Postgres RLS on all 16 tables via `has_workspace_role()`; users cannot write telemetry, pricing, anomalies or audit logs directly; `anon` has no table access; `api_keys.key_hash` is not selectable. The backend connects with a privileged role and enforces authorization itself |
| Secrets | Service-role / database credentials live only in the backend environment; the frontend receives only `NEXT_PUBLIC_*` values (API URL, Supabase URL, anon key) |
| Untrusted telemetry | Strict Pydantic schemas (`extra=forbid`), size limits, metadata depth/key/string caps (8 KB), key-name and value-pattern redaction (API keys, bearer tokens, JWTs, AWS keys, private keys, emails, card-like numbers), CSV formula neutralization, React-escaped rendering, assistant told to ignore instructions in data |
| Prompts | Not sent or stored by default. Opt-in needs both SDK `capture_content=True` and the workspace `store_prompts` setting; content is redacted and truncated |
| Abuse | Sliding-window rate limits per credential (in-memory or Redis), batch cap 500, structured 429 with `Retry-After` |
| Audit | Append-only `audit_logs` (DB trigger blocks updates) for keys, projects, budgets, rules, pricing, settings and retention |
| Retention | Per-workspace `retention_days`; enforced by the worker and by `purge_expired_requests()` (schedulable with pg_cron) |

## Database

See `supabase/migrations/`. Key indexes: `(workspace_id, timestamp)`, `(project_id, timestamp)`, `(workspace_id, provider, model, timestamp)`, `(workspace_id, application)`, partial index on errors, `trace_id`. Idempotency: `UNIQUE (workspace_id, event_id)`.

## Known limitations

1. **Analytics scale.** Endpoints load the filtered raw rows and aggregate in pandas. Measured on a 2-vCPU sandbox with Postgres: about 0.4–0.6 s per request at ~12k rows per range. Under concurrent load (Locust, 30 users, ingestion running), P95 for overview/cost/latency was 7–10 s, and at ~70k rows in range it stayed well above the 2 s target. Planned fix: Postgres-side aggregation (`date_trunc` buckets, `percentile_cont`) for request-level queries and `daily_metrics` histogram merging for ranges over 7 days.
2. **Email delivery** is an interface stub (`EmailNotifier`); Slack is reachable via webhooks.
3. **SDK coverage.** Anthropic's `messages.stream()` helper is not wrapped (use `stream=True`). The OpenAI Assistants/Realtime APIs are not instrumented. Google Gemini uses the generic `track`/`observe` path.
4. **Rate limiting** is per process unless `REDIS_URL` is set.
5. **Migrations** are SQL files for Supabase (`supabase db push`). SQLAlchemy `create_all` is used only for SQLite and non-production runs; there is no Alembic history.
6. **Quality scores** are displayed only if you send `metadata.quality_score` (0–1); LLMWatch does not run evaluations.
7. **Demo pricing** values are examples, not real provider prices.
