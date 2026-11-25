"""Reproducible synthetic telemetry generator (demo data).

`python -m app.demo.seed` builds a demo workspace with ~13,000 requests over 30 days across 6 providers,
diurnal/weekly traffic, realistic token distributions, errors, and four injected incidents:

  1. Latency degradation   anthropic/claude-sonnet-4, day -9, 13:00–17:00 UTC (≈3× latency)
  2. Spend spike           runaway agent loop on openai/gpt-4o, day -6, 02:00–05:00 UTC
  3. Error-rate spike      OpenAI org-wide rate limiting, day -3, 15:00–17:00 UTC (≈40% errors)
  4. Token spike           RAG context bloat on gemini, day -2, 09:00–13:00 UTC (≈4× input tokens)

Every record carries metadata.synthetic = true and the workspace is flagged is_demo.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np


@dataclass
class AppProfile:
    name: str
    project: str
    models: list[tuple[str, str, float]]  # provider, model, weight
    in_mu: float
    in_sigma: float
    out_mu: float
    out_sigma: float
    rate: float  # mean requests/hour at peak
    stream_p: float
    cache_p: float
    repeat_p: float


APPS = [
    AppProfile("support-bot", "support-copilot", [("openai", "gpt-4o-mini", 0.55), ("anthropic", "claude-haiku-3.5", 0.30), ("openai", "gpt-4o", 0.15)],
               np.log(1400), 0.45, np.log(220), 0.6, 13.0, 0.85, 0.5, 0.18),
    AppProfile("doc-search", "rag-search", [("google", "gemini-2.0-flash", 0.5), ("anthropic", "claude-sonnet-4", 0.3), ("openrouter", "deepseek-chat", 0.2)],
               np.log(3800), 0.5, np.log(350), 0.5, 8.5, 0.6, 0.25, 0.04),
    AppProfile("agent-planner", "agent-platform", [("openai", "gpt-4o", 0.6), ("anthropic", "claude-sonnet-4", 0.4)],
               np.log(5200), 0.6, np.log(600), 0.7, 4.5, 0.1, 0.35, 0.0),
    AppProfile("code-review", "agent-platform", [("groq", "llama-3.3-70b-versatile", 0.7), ("ollama", "llama3.1:8b", 0.3)],
               np.log(2600), 0.55, np.log(450), 0.6, 3.5, 0.4, 0.0, 0.0),
]

# model -> (overhead ms median, tokens/sec median, ttft median ms, base error rate)
MODEL_PERF = {
    "gpt-4o": (450, 85, 520, 0.012), "gpt-4o-mini": (300, 140, 330, 0.008),
    "claude-sonnet-4": (600, 75, 700, 0.010), "claude-haiku-3.5": (320, 150, 380, 0.008),
    "gemini-2.0-flash": (280, 190, 300, 0.012), "deepseek-chat": (700, 55, 900, 0.025),
    "llama-3.3-70b-versatile": (150, 280, 160, 0.020), "llama3.1:8b": (200, 45, 250, 0.005),
}
QUALITY = {"gpt-4o": 0.89, "gpt-4o-mini": 0.82, "claude-sonnet-4": 0.91, "claude-haiku-3.5": 0.83,
           "gemini-2.0-flash": 0.80, "deepseek-chat": 0.84, "llama-3.3-70b-versatile": 0.78, "llama3.1:8b": 0.66}
ERROR_TYPES = [("rate_limit", 429, 0.40), ("timeout", 504, 0.20), ("server_error", 500, 0.25), ("bad_request", 400, 0.15)]


def _diurnal(hour: int, weekday: int) -> float:
    business = 0.35 + 0.65 * np.exp(-((hour - 14) ** 2) / (2 * 3.5 ** 2))  # peak ~14:00 UTC
    return business * (0.55 if weekday >= 5 else 1.0)


def generate(end: datetime, days: int = 30, seed: int = 42) -> list[dict]:
    rng = np.random.default_rng(seed)
    start = (end - timedelta(days=days)).replace(minute=0, second=0, microsecond=0)
    faq_prompts = [hashlib.sha256(f"faq-{i}".encode()).hexdigest()[:32] for i in range(40)]
    events: list[dict] = []
    n_hours = int((end - start).total_seconds() // 3600)

    def day_of(h_dt):
        return (h_dt - start).days

    for h in range(n_hours):
        hour_start = start + timedelta(hours=h)
        d_from_end = (end - hour_start).total_seconds() / 86400
        for app in APPS:
            lam = app.rate * _diurnal(hour_start.hour, hour_start.weekday()) * (1 + 0.004 * day_of(hour_start))
            runaway = app.name == "agent-planner" and 5 < d_from_end <= 6 and 2 <= hour_start.hour < 5
            if runaway:
                lam *= 12
            n = rng.poisson(lam)
            for _ in range(n):
                ts = hour_start + timedelta(seconds=float(rng.uniform(0, 3600)))
                weights = np.array([w for *_, w in app.models])
                prov, model, _ = app.models[rng.choice(len(app.models), p=weights / weights.sum())]
                if runaway:
                    prov, model = "openai", "gpt-4o"
                overhead, tps, ttft_med, err_p = MODEL_PERF[model]
                in_tok = int(np.clip(rng.lognormal(app.in_mu, app.in_sigma), 50, 120_000))
                out_tok = int(np.clip(rng.lognormal(app.out_mu, app.out_sigma), 5, 8_000))
                if runaway:
                    in_tok = int(in_tok * rng.uniform(2.5, 4.0))
                bloat = app.name == "doc-search" and model == "gemini-2.0-flash" and 1 < d_from_end <= 2 and 9 <= hour_start.hour < 13
                if bloat:
                    in_tok = int(in_tok * 4.0)
                cached = int(in_tok * rng.uniform(0.3, 0.7)) if (rng.random() < app.cache_p and prov in ("openai", "anthropic", "google")) else 0
                streaming = bool(rng.random() < app.stream_p)
                slow = 1.0
                if model == "claude-sonnet-4" and 8 < d_from_end <= 9 and 13 <= hour_start.hour < 17:
                    slow = rng.uniform(2.6, 3.6)
                gen_ms = out_tok / max(5.0, rng.lognormal(np.log(tps), 0.25)) * 1000
                ttft = rng.lognormal(np.log(ttft_med), 0.35) * slow
                latency = (rng.lognormal(np.log(overhead), 0.3) * slow + gen_ms * (1 + 0.3 * (slow - 1)))
                if streaming:
                    latency = max(latency, ttft + gen_ms)
                p_err = err_p
                if prov == "openai" and 2 < d_from_end <= 3 and 15 <= hour_start.hour < 17:
                    p_err = 0.42
                status, err_type, http = "success", None, 200
                if rng.random() < p_err:
                    status = "error"
                    if p_err > 0.3:
                        err_type, http = "rate_limit", 429
                    else:
                        idx = rng.choice(len(ERROR_TYPES), p=[w for *_, w in ERROR_TYPES])
                        err_type, http, _ = ERROR_TYPES[idx]
                    out_tok = 0
                    cached = 0 if err_type != "timeout" else cached
                    latency = 30_000.0 if err_type == "timeout" else float(rng.uniform(80, 600))
                    if err_type in ("rate_limit", "bad_request"):
                        in_tok = 0
                    streaming_ttft = None
                else:
                    streaming_ttft = float(round(ttft, 1)) if streaming else None
                meta = {"synthetic": True, "environment": "production", "sdk": "llmwatch-demo-generator"}
                if app.repeat_p and rng.random() < app.repeat_p:
                    meta["prompt_hash"] = faq_prompts[int(rng.integers(0, len(faq_prompts)))]
                elif status == "success":
                    meta["prompt_hash"] = hashlib.sha256(f"{seed}-{len(events)}".encode()).hexdigest()[:32]
                if status == "success" and rng.random() < 0.06:
                    meta["quality_score"] = float(np.clip(rng.normal(QUALITY[model], 0.06), 0, 1))
                    meta["eval_source"] = "synthetic-eval"
                events.append({
                    "event_id": f"demo-{seed}-{len(events):06d}",
                    "request_id": f"req_{hashlib.md5(f'{seed}{len(events)}'.encode()).hexdigest()[:20]}",
                    "trace_id": f"trace_{hashlib.md5(f'{seed}{len(events) // 3}'.encode()).hexdigest()[:16]}" if app.name == "agent-planner" else None,
                    "provider": prov, "model": model, "application": app.name, "project": app.project,
                    "endpoint": "/v1/chat/completions" if prov != "anthropic" else "/v1/messages",
                    "timestamp": ts, "input_tokens": in_tok, "output_tokens": out_tok, "cached_tokens": min(cached, in_tok),
                    "latency_ms": float(round(latency, 1)), "time_to_first_token_ms": streaming_ttft, "is_streaming": streaming,
                    "status": status, "error_type": err_type, "http_status": http, "metadata": meta,
                })
    events.sort(key=lambda e: e["timestamp"])
    return events
