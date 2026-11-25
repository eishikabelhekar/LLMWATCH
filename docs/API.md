# LLMWatch API

Base URL: your API host (e.g. `http://localhost:8000`). Interactive docs: `/docs` (Swagger UI), `/redoc`. Machine-readable: [`openapi.json`](openapi.json).

## Authentication

| Endpoints | Credential | Header |
|---|---|---|
| `/api/v1/telemetry*` | Project API key (`lw_live_…`) | `Authorization: Bearer lw_live_…` or `X-LLMWatch-Key: lw_live_…` |
| Everything else | Supabase access token (JWT) | `Authorization: Bearer <jwt>`; optional `X-Workspace-Id: <uuid>` |
| `POST /api/v1/auth/demo-login` | none (only when `DEMO_MODE=true`) | returns a demo JWT |

## Errors

All errors share one shape:

```json
{"error": {"code": "validation_error", "message": "Request validation failed", "details": [...], "request_id": "9f2c…"}}
```

Common codes: `unauthorized`, `invalid_token`, `token_expired`, `invalid_api_key`, `forbidden`, `not_found`, `validation_error`, `invalid_range`, `rate_limited` (with `Retry-After`), `batch_too_large`, `conflict`, `pricing_overlap`. Every response carries `X-Request-Id`.

## Common analytics filters

`days` (1–365, default 7) **or** `start`/`end` (ISO-8601); `project_id`, `provider`, `model`, `application` (comma-separated lists); `status` (`success`|`error`).

## Endpoints

### Telemetry
| Method | Path | Notes |
|---|---|---|
| POST | `/api/v1/telemetry` | One event → `202 {"accepted","duplicates","rejected","errors"}` |
| POST | `/api/v1/telemetry/batch` | `{"events":[…]}`, ≤500 events |

Event fields: `event_id` (required, idempotency key), `provider`, `model`, `timestamp` (with timezone), `input_tokens` (includes cached), `cached_tokens`, `output_tokens`, `latency_ms`, `time_to_first_token_ms`, `is_streaming`, `status`, `http_status`, `error_type`, `request_id`, `trace_id`, `application`, `endpoint`, `confirmed_cost`, `metadata` (≤8 KB, redacted), `prompt`/`response` (stored only if the workspace enables it).

### Analytics
| Method | Path | Returns |
|---|---|---|
| GET | `/api/v1/analytics/filters` | providers, models, applications, projects |
| GET | `/api/v1/analytics/overview` | KPIs, previous-period KPIs and % changes, time series (cost, requests, P50/P95/P99, error rate, tokens), cost by provider, tokens by model, latency histogram, cost-vs-latency sample |
| GET | `/api/v1/analytics/latency?threshold_ms=` | summary percentiles, TTFT, tokens/s, histograms, per-model table, P-series, 20 slowest, threshold breaches |
| GET | `/api/v1/analytics/cost` | totals (estimated / confirmed / unknown count), daily/weekly/monthly, by project/model/provider, 20 most expensive, budgets, forecast |
| GET | `/api/v1/analytics/tokens` | totals, series, by model, by application, distribution |
| GET | `/api/v1/analytics/models` | per-model comparison with `pareto_optimal` flag and quality score when present |

### Requests
| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/requests` | `page`, `page_size` (≤200), `sort` (`timestamp`,`latency_ms`,`estimated_cost`,`input_tokens`,`output_tokens`,`model`), `order`, `search` (request/trace/event ID, model, application), `min_latency_ms`, `error_type` |
| GET | `/api/v1/requests/export.csv` | same filters, ≤50,000 rows, streamed |
| GET | `/api/v1/requests/{id}` | detail + applied pricing version + same-trace calls |

### Anomalies, budgets, alerts
| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/anomalies` | `days`, `status`, `metric`, `severity` |
| POST | `/api/v1/anomalies/detect` | member+; runs detection now |
| PATCH | `/api/v1/anomalies/{id}` | `{"status":"resolved"\|"ignored"\|"open"}` |
| POST | `/api/v1/budgets` | `{"name","period":"daily"\|"monthly","amount","project_id"?,"warn_thresholds":[50,80,100]}`; also creates a budget alert rule unless `?create_alert=false` |
| GET | `/api/v1/budgets` | budgets with live utilization and forecast |
| DELETE | `/api/v1/budgets/{id}` | |
| POST | `/api/v1/alerts` | create rule: `rule_type` ∈ `budget`, `latency_p95` (threshold ms), `error_rate` (threshold 0–1), `spend_anomaly`, `token_anomaly`; `window_minutes`, `min_requests`, `cooldown_minutes`, `filters`, `channels` (`in_app`,`webhook`,`email`), `webhook_url` (https) |
| GET | `/api/v1/alerts` | rules, recent events, unread count |
| PATCH / DELETE | `/api/v1/alerts/{rule_id}` | enable/disable, delete |
| POST | `/api/v1/alerts/evaluate` | evaluate now |
| POST | `/api/v1/alerts/events/{id}/ack` | acknowledge notification |

### Insights
| Method | Path | Notes |
|---|---|---|
| POST | `/api/v1/insights/chat` | `{"message","history"?,"days"?,"project_id"?}` → `{"answer","engine","tool_calls":[{name,arguments,result}],"date_range"}` |
| GET | `/api/v1/recommendations` | `days`, `refresh`, `status`; savings only when measurable, with `savings_basis` |
| PATCH | `/api/v1/recommendations/{id}` | `dismissed` / `applied` / `open` |

### Projects, workspace, pricing, auth
| Method | Path | Notes |
|---|---|---|
| POST / GET | `/api/v1/projects` | member+ to create |
| GET / POST | `/api/v1/projects/{id}/keys` | admin to create; the raw key is returned once |
| DELETE | `/api/v1/projects/{id}/keys/{key_id}` | revoke (admin) |
| GET | `/api/v1/me` | user, role, workspaces |
| PATCH | `/api/v1/workspace` | admin: `name`, `retention_days`, `store_prompts` |
| POST | `/api/v1/workspace/retention/run` | admin |
| GET | `/api/v1/workspace/members`, `/api/v1/audit-logs` | audit logs: admin |
| GET / POST / PATCH | `/api/v1/pricing`, `/api/v1/pricing/{id}` | edits require `PRICING_ADMIN_EMAILS`; overlapping ranges → 409 |
| GET | `/api/v1/auth/config` | `{demo_mode, supabase_configured}` |
| GET | `/healthz` | DB connectivity |

## Example

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/v1/auth/demo-login | jq -r .access_token)
curl -s -H "Authorization: Bearer $TOKEN" "localhost:8000/api/v1/analytics/latency?days=7&provider=anthropic" | jq .summary
curl -s -X POST -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  localhost:8000/api/v1/insights/chat -d '{"message":"Which model is slowing down my application?"}' | jq -r .answer
```
