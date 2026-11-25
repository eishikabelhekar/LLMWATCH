"""Analytics over raw request telemetry.

Each query loads only the projected columns for the filtered range, then aggregates with
pandas/NumPy. Percentiles are computed on the raw observations of the filtered set.
"""
from __future__ import annotations

import math
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import numpy as np
import pandas as pd
from sqlalchemy import Float, String, cast, select
from sqlalchemy.orm import Session

from ..db import utcnow
from ..models import LLMRequest
from .stats import histogram, pareto_frontier, percentiles

# UUIDs come back as text and money as float for fast bulk loading (exact Decimal math stays in the
# pricing engine and the database; aggregates here are for display).
COLUMNS = [
    cast(LLMRequest.id, String).label("id"), LLMRequest.timestamp, cast(LLMRequest.project_id, String).label("project_id"),
    LLMRequest.provider, LLMRequest.model, LLMRequest.application, LLMRequest.input_tokens, LLMRequest.output_tokens,
    LLMRequest.cached_tokens, LLMRequest.latency_ms, LLMRequest.time_to_first_token_ms, LLMRequest.is_streaming,
    cast(LLMRequest.estimated_cost, Float).label("estimated_cost"), cast(LLMRequest.confirmed_cost, Float).label("confirmed_cost"),
    LLMRequest.status, LLMRequest.error_type,
]


@dataclass
class Filters:
    workspace_id: uuid.UUID
    start: datetime
    end: datetime
    project_ids: list[uuid.UUID] = field(default_factory=list)
    providers: list[str] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    applications: list[str] = field(default_factory=list)
    status: str | None = None

    @property
    def span(self) -> timedelta:
        return self.end - self.start

    def previous(self) -> Filters:
        return Filters(self.workspace_id, self.start - self.span, self.start, self.project_ids, self.providers,
                       self.models, self.applications, self.status)

    def describe(self) -> dict:
        return {"start": self.start.isoformat(), "end": self.end.isoformat()}


FRAME_TTL_SECONDS = 5.0
_frame_cache: dict[tuple, tuple[float, pd.DataFrame]] = {}
_frame_lock = threading.Lock()


def build_filters(workspace_id, start=None, end=None, days: int | None = None, project_id=None, provider=None,
                  model=None, application=None, status=None) -> Filters:
    if end is None:
        # Align "now" to a 5-second boundary so concurrent dashboard requests share cached frames.
        ts = utcnow().timestamp()
        end = datetime.fromtimestamp(math.ceil(ts / FRAME_TTL_SECONDS) * FRAME_TTL_SECONDS, tz=timezone.utc)
    end = end if end.tzinfo else end.replace(tzinfo=timezone.utc)
    if start is None:
        start = end - timedelta(days=days or 7)
    start = start if start.tzinfo else start.replace(tzinfo=timezone.utc)

    def _list(v):
        if v is None:
            return []
        if isinstance(v, (list, tuple)):
            return [x for x in v if x]
        return [x for x in str(v).split(",") if x]

    pids = []
    for p in _list(project_id):
        try:
            pids.append(uuid.UUID(str(p)))
        except ValueError:
            pass
    return Filters(workspace_id, start, end, pids, _list(provider), _list(model), _list(application), status)


def apply_filters(q, f: Filters):
    q = q.where(LLMRequest.workspace_id == f.workspace_id, LLMRequest.timestamp >= f.start, LLMRequest.timestamp < f.end)
    if f.project_ids:
        q = q.where(LLMRequest.project_id.in_(f.project_ids))
    if f.providers:
        q = q.where(LLMRequest.provider.in_(f.providers))
    if f.models:
        q = q.where(LLMRequest.model.in_(f.models))
    if f.applications:
        q = q.where(LLMRequest.application.in_(f.applications))
    if f.status:
        q = q.where(LLMRequest.status == f.status)
    return q


def load_frame(db: Session, f: Filters, use_cache: bool = True) -> pd.DataFrame:
    """Filtered request frame. Cached for FRAME_TTL_SECONDS (keeps data fresher than the 10 s visibility target)."""
    key = (str(db.get_bind().url), f.workspace_id, f.start, f.end, tuple(f.project_ids), tuple(f.providers), tuple(f.models),
           tuple(f.applications), f.status)
    now = time.monotonic()
    if use_cache:
        with _frame_lock:
            hit = _frame_cache.get(key)
            if hit and now - hit[0] < FRAME_TTL_SECONDS:
                return hit[1].copy()
    df = _load_frame(db, f)
    if use_cache:
        with _frame_lock:
            if len(_frame_cache) > 256:
                for k in [k for k, (t, _) in _frame_cache.items() if now - t >= FRAME_TTL_SECONDS]:
                    _frame_cache.pop(k, None)
            _frame_cache[key] = (now, df)
        return df.copy()
    return df


def clear_frame_cache() -> None:
    with _frame_lock:
        _frame_cache.clear()


def _load_frame(db: Session, f: Filters) -> pd.DataFrame:
    cols = [c.key for c in COLUMNS]
    rows = db.connection().execute(apply_filters(select(*COLUMNS), f)).fetchall()
    df = pd.DataFrame.from_records(rows, columns=cols)
    if df.empty:
        return df
    if db.get_bind().dialect.name == "sqlite":  # SQLite stores UUIDs as 32-char hex; normalize to canonical form
        for c in ("id", "project_id"):
            df[c] = df[c].map(lambda x: str(uuid.UUID(x)))
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    for c in ("estimated_cost", "confirmed_cost"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    # Billing truth when available, otherwise the estimate. NaN = unknown price.
    df["cost"] = df["confirmed_cost"].where(df["confirmed_cost"].notna(), df["estimated_cost"])
    df["latency_ms"] = df["latency_ms"].astype(float)
    df["time_to_first_token_ms"] = pd.to_numeric(df["time_to_first_token_ms"], errors="coerce")
    df["is_error"] = df["status"] != "success"
    gen_ms = np.where(df["is_streaming"] & df["time_to_first_token_ms"].notna(),
                      df["latency_ms"] - df["time_to_first_token_ms"], df["latency_ms"])
    with np.errstate(divide="ignore", invalid="ignore"):
        tps = np.where((gen_ms > 0) & (df["output_tokens"] > 0) & ~df["is_error"], df["output_tokens"] / (gen_ms / 1000.0), np.nan)
    df["tokens_per_second"] = tps
    return df


def bucket_freq(f: Filters) -> str:
    hours = f.span.total_seconds() / 3600
    return "h" if hours <= 72 else "D"


def _r(x, nd=6):
    if x is None:
        return None
    try:
        if isinstance(x, float) and np.isnan(x):
            return None
    except TypeError:
        pass
    return round(float(x), nd)


def kpis(df: pd.DataFrame) -> dict:
    if df.empty:
        return {"total_requests": 0, "total_cost": 0.0, "avg_cost_per_request": None, "avg_latency_ms": None,
                "p50_latency_ms": None, "p90_latency_ms": None, "p95_latency_ms": None, "p99_latency_ms": None,
                "input_tokens": 0, "output_tokens": 0, "cached_tokens": 0, "error_rate": None, "success_rate": None,
                "error_count": 0, "unknown_cost_requests": 0, "confirmed_cost_requests": 0, "active_models": 0,
                "active_providers": 0}
    n = len(df)
    priced = df["cost"].notna()
    pct = percentiles(df["latency_ms"].to_numpy())
    errors = int(df["is_error"].sum())
    return {
        "total_requests": n,
        "total_cost": _r(df.loc[priced, "cost"].sum()),
        "avg_cost_per_request": _r(df.loc[priced, "cost"].mean()) if priced.any() else None,
        "avg_latency_ms": _r(df["latency_ms"].mean(), 2),
        **{f"{k}_latency_ms": _r(v, 2) for k, v in pct.items()},
        "input_tokens": int(df["input_tokens"].sum()),
        "output_tokens": int(df["output_tokens"].sum()),
        "cached_tokens": int(df["cached_tokens"].sum()),
        "error_count": errors,
        "error_rate": _r(errors / n),
        "success_rate": _r(1 - errors / n),
        "unknown_cost_requests": int((~priced).sum()),
        "confirmed_cost_requests": int(df["confirmed_cost"].notna().sum()),
        "active_models": int(df["model"].nunique()),
        "active_providers": int(df["provider"].nunique()),
    }


def _pct_change(cur, prev):
    if cur is None or prev in (None, 0):
        return None
    return _r((cur - prev) / prev, 4)


def overview(db: Session, f: Filters) -> dict:
    df = load_frame(db, f)
    prev_df = load_frame(db, f.previous())
    cur, prev = kpis(df), kpis(prev_df)
    changes = {k: _pct_change(cur[k], prev[k]) for k in cur if isinstance(cur[k], (int, float)) and k in prev}
    freq = bucket_freq(f)
    series = []
    if not df.empty:
        g = df.set_index("timestamp").groupby(pd.Grouper(freq=freq))
        for ts, grp in g:
            if grp.empty:
                series.append({"ts": ts.isoformat(), "requests": 0, "cost": 0, "errors": 0, "error_rate": None,
                               "p50": None, "p95": None, "p99": None, "input_tokens": 0, "output_tokens": 0})
                continue
            p = percentiles(grp["latency_ms"].to_numpy())
            series.append({
                "ts": ts.isoformat(), "requests": len(grp), "cost": _r(grp["cost"].sum(min_count=1) or 0),
                "errors": int(grp["is_error"].sum()), "error_rate": _r(grp["is_error"].mean(), 4),
                "p50": _r(p["p50"], 1), "p95": _r(p["p95"], 1), "p99": _r(p["p99"], 1),
                "input_tokens": int(grp["input_tokens"].sum()), "output_tokens": int(grp["output_tokens"].sum()),
            })
    by_provider = []
    tokens_by_model = []
    scatter = []
    if not df.empty:
        for prov, grp in df.groupby("provider"):
            by_provider.append({"provider": prov, "cost": _r(grp["cost"].sum()), "requests": len(grp)})
        for (prov, mod), grp in df.groupby(["provider", "model"]):
            tokens_by_model.append({"provider": prov, "model": mod, "input_tokens": int(grp["input_tokens"].sum()),
                                    "output_tokens": int(grp["output_tokens"].sum()), "cached_tokens": int(grp["cached_tokens"].sum())})
        sample = df[df["cost"].notna()]
        if len(sample) > 600:
            sample = sample.sample(600, random_state=7)
        scatter = [{"id": str(r.id), "model": r.model, "provider": r.provider, "cost": _r(r.cost, 8),
                    "latency_ms": _r(r.latency_ms, 1), "status": r.status} for r in sample.itertuples()]
    return {
        "range": f.describe(), "bucket": "hour" if freq == "h" else "day",
        "kpis": cur, "previous": prev, "changes": changes, "timeseries": series,
        "cost_by_provider": sorted(by_provider, key=lambda r: -(r["cost"] or 0)),
        "tokens_by_model": sorted(tokens_by_model, key=lambda r: -(r["input_tokens"] + r["output_tokens"])),
        "latency_histogram": histogram(df["latency_ms"].to_numpy()) if not df.empty else histogram([]),
        "cost_latency_scatter": scatter,
    }


def latency(db: Session, f: Filters, threshold_ms: float | None = None) -> dict:
    df = load_frame(db, f)
    if df.empty:
        return {"range": f.describe(), "summary": {"count": 0}, "ttft": {}, "tps": {}, "histogram": histogram([]),
                "ttft_histogram": [], "by_model": [], "timeseries": [], "slowest": [], "threshold": None}
    ok = df[~df["is_error"]]
    stream = df[df["is_streaming"] & df["time_to_first_token_ms"].notna()]
    summary = {"count": len(df), "avg_ms": _r(df["latency_ms"].mean(), 2),
               **{f"{k}_ms": _r(v, 2) for k, v in percentiles(df["latency_ms"]).items()}}
    ttft = {"count": len(stream), "avg_ms": _r(stream["time_to_first_token_ms"].mean(), 2) if len(stream) else None,
            **{f"{k}_ms": _r(v, 2) for k, v in percentiles(stream["time_to_first_token_ms"]).items()}}
    tps_vals = df["tokens_per_second"].dropna()
    tps = {"avg": _r(tps_vals.median(), 2) if len(tps_vals) else None,  # median: robust to tiny-duration outliers
           **{k: _r(v, 2) for k, v in percentiles(tps_vals, (50, 95)).items()}}
    by_model = []
    for (prov, mod), grp in df.groupby(["provider", "model"]):
        p = percentiles(grp["latency_ms"])
        s = grp[grp["is_streaming"] & grp["time_to_first_token_ms"].notna()]
        by_model.append({"provider": prov, "model": mod, "count": len(grp), "avg_ms": _r(grp["latency_ms"].mean(), 1),
                         **{f"{k}_ms": _r(v, 1) for k, v in p.items()},
                         "ttft_p50_ms": _r(percentiles(s["time_to_first_token_ms"], (50,))["p50"], 1) if len(s) else None,
                         "tps_avg": _r(grp["tokens_per_second"].median(), 1)})
    freq = bucket_freq(f)
    series = []
    for ts, grp in df.set_index("timestamp").groupby(pd.Grouper(freq=freq)):
        p = percentiles(grp["latency_ms"]) if len(grp) else {"p50": None, "p90": None, "p95": None, "p99": None}
        series.append({"ts": ts.isoformat(), "count": len(grp), **{k: _r(v, 1) for k, v in p.items()}})
    slowest = df.nlargest(20, "latency_ms")
    thr = None
    if threshold_ms:
        breaches = int((df["latency_ms"] > threshold_ms).sum())
        thr = {"threshold_ms": threshold_ms, "breaches": breaches, "breach_rate": _r(breaches / len(df), 4)}
    return {
        "range": f.describe(), "bucket": "hour" if freq == "h" else "day", "summary": summary, "ttft": ttft, "tps": tps,
        "success_only_p95_ms": _r(percentiles(ok["latency_ms"], (95,))["p95"], 2) if len(ok) else None,
        "histogram": histogram(df["latency_ms"].to_numpy()),
        "ttft_histogram": histogram(stream["time_to_first_token_ms"].to_numpy(), [0, 100, 200, 300, 500, 750, 1000, 1500, 2000, 3000, float("inf")]) if len(stream) else [],
        "by_model": sorted(by_model, key=lambda r: r["p95_ms"] or 0, reverse=True),
        "timeseries": series,
        "slowest": [_req_row(r) for r in slowest.itertuples()],
        "threshold": thr,
    }


def _req_row(r) -> dict:
    return {"id": str(r.id), "timestamp": r.timestamp.isoformat(), "provider": r.provider, "model": r.model,
            "application": r.application, "latency_ms": _r(r.latency_ms, 1),
            "ttft_ms": _r(r.time_to_first_token_ms, 1), "input_tokens": int(r.input_tokens),
            "output_tokens": int(r.output_tokens), "cost": _r(r.cost, 8), "status": r.status}


def cost(db: Session, f: Filters, budgets: list[dict] | None = None, project_names: dict | None = None) -> dict:
    from .forecast import monthly_forecast

    df = load_frame(db, f)
    project_names = project_names or {}
    out: dict = {"range": f.describe(), "currency": "USD"}
    if df.empty:
        out.update({"summary": {"total_cost": 0, "estimated_cost": 0, "confirmed_cost": None, "unknown_cost_requests": 0},
                    "daily": [], "weekly": [], "monthly": [], "by_project": [], "by_model": [], "by_provider": [],
                    "most_expensive": [], "forecast": monthly_forecast(db, f), "budgets": budgets or []})
        return out
    priced = df[df["cost"].notna()]
    out["summary"] = {
        "total_cost": _r(priced["cost"].sum()), "estimated_cost": _r(df["estimated_cost"].sum()),
        "confirmed_cost": _r(df["confirmed_cost"].sum()) if df["confirmed_cost"].notna().any() else None,
        "avg_cost_per_request": _r(priced["cost"].mean()) if len(priced) else None,
        "unknown_cost_requests": int(df["cost"].isna().sum()),
        "input_cost_share": None,
    }
    ts = priced.set_index("timestamp")["cost"]
    out["daily"] = [{"ts": t.isoformat(), "cost": _r(v)} for t, v in ts.resample("D").sum().items()]
    out["weekly"] = [{"ts": t.isoformat(), "cost": _r(v)} for t, v in ts.resample("W-MON", label="left", closed="left").sum().items()]
    out["monthly"] = [{"ts": t.isoformat(), "cost": _r(v)} for t, v in ts.resample("MS").sum().items()]

    def _group(cols):
        rows = []
        for key, grp in df.groupby(cols):
            key = key if isinstance(key, tuple) else (key,)
            c = grp["cost"].sum()
            rows.append({**dict(zip(cols, key)), "cost": _r(c), "requests": len(grp),
                         "avg_cost": _r(grp["cost"].mean()), "unknown_cost_requests": int(grp["cost"].isna().sum()),
                         "share": _r(c / priced["cost"].sum(), 4) if priced["cost"].sum() else None})
        return sorted(rows, key=lambda r: -(r["cost"] or 0))

    names = {str(k): v for k, v in project_names.items()}
    out["by_project"] = [{**r, "project_id": str(r["project_id"]), "project": names.get(str(r["project_id"]), str(r["project_id"])[:8])}
                         for r in _group(["project_id"])]
    out["by_model"] = _group(["provider", "model"])
    out["by_provider"] = _group(["provider"])
    out["most_expensive"] = [_req_row(r) for r in priced.nlargest(20, "cost").itertuples()]
    out["forecast"] = monthly_forecast(db, f, frame=df)
    out["budgets"] = budgets or []
    return out


def tokens(db: Session, f: Filters) -> dict:
    df = load_frame(db, f)
    if df.empty:
        return {"range": f.describe(), "summary": {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0},
                "timeseries": [], "by_model": [], "by_application": [], "distribution": []}
    freq = bucket_freq(f)
    series = [{"ts": t.isoformat(), "input_tokens": int(g["input_tokens"].sum()), "output_tokens": int(g["output_tokens"].sum()),
               "cached_tokens": int(g["cached_tokens"].sum())}
              for t, g in df.set_index("timestamp").groupby(pd.Grouper(freq=freq))]

    def _g(cols):
        rows = []
        for key, grp in df.groupby(cols, dropna=False):
            key = key if isinstance(key, tuple) else (key,)
            rows.append({**{c: (None if pd.isna(k) else k) for c, k in zip(cols, key)}, "requests": len(grp),
                         "input_tokens": int(grp["input_tokens"].sum()), "output_tokens": int(grp["output_tokens"].sum()),
                         "cached_tokens": int(grp["cached_tokens"].sum()),
                         "avg_input": _r(grp["input_tokens"].mean(), 1), "avg_output": _r(grp["output_tokens"].mean(), 1),
                         "cache_hit_ratio": _r(grp["cached_tokens"].sum() / max(1, grp["input_tokens"].sum()), 4)})
        return sorted(rows, key=lambda r: -(r["input_tokens"] + r["output_tokens"]))

    total = df["input_tokens"] + df["output_tokens"]
    dist = histogram(total.to_numpy(), [0, 250, 500, 1000, 2000, 4000, 8000, 16000, 32000, 64000, float("inf")])
    for d in dist:
        d["bucket"] = _tok_label(d)
    return {
        "range": f.describe(), "bucket": "hour" if freq == "h" else "day",
        "summary": {"input_tokens": int(df["input_tokens"].sum()), "output_tokens": int(df["output_tokens"].sum()),
                    "cached_tokens": int(df["cached_tokens"].sum()), "avg_input": _r(df["input_tokens"].mean(), 1),
                    "avg_output": _r(df["output_tokens"].mean(), 1),
                    "p95_total": _r(percentiles(total, (95,))["p95"], 0)},
        "timeseries": series, "by_model": _g(["provider", "model"]), "by_application": _g(["application"]),
        "distribution": dist,
    }


def _tok_label(d: dict) -> str:
    def f(v):
        return f"{v / 1000:g}k" if v >= 1000 else f"{v:g}"
    return f"{f(d['min_ms'])}–{f(d['max_ms'])}" if d["max_ms"] is not None else f"≥{f(d['min_ms'])}"


def model_comparison(db: Session, f: Filters) -> dict:
    df = load_frame(db, f)
    rows: list[dict] = []
    if not df.empty:
        for (prov, mod), grp in df.groupby(["provider", "model"]):
            p = percentiles(grp["latency_ms"])
            q = None
            rows.append({
                "provider": prov, "model": mod, "requests": len(grp),
                "avg_cost": _r(grp["cost"].mean()), "total_cost": _r(grp["cost"].sum()),
                "cost_per_1k_output_tokens": _r(grp["cost"].sum() / grp["output_tokens"].sum() * 1000) if grp["output_tokens"].sum() and grp["cost"].notna().any() else None,
                "avg_latency_ms": _r(grp["latency_ms"].mean(), 1),
                "p50_ms": _r(p["p50"], 1), "p95_ms": _r(p["p95"], 1), "p99_ms": _r(p["p99"], 1),
                "tokens_per_second": _r(grp["tokens_per_second"].median(), 1),
                "success_rate": _r(1 - grp["is_error"].mean(), 4),
                "avg_input_tokens": _r(grp["input_tokens"].mean(), 1),
                "avg_output_tokens": _r(grp["output_tokens"].mean(), 1),
                "quality_score": q, "quality_samples": 0,
                "applications": sorted([a for a in grp["application"].dropna().unique()]),
            })
        _attach_quality(db, f, rows)
    front = pareto_frontier(rows, "avg_cost", "p95_ms")
    for i, r in enumerate(rows):
        r["pareto_optimal"] = i in front
    return {"range": f.describe(), "models": sorted(rows, key=lambda r: -r["requests"]),
            "notes": ["Pareto frontier uses average cost and P95 latency only; it does not imply equal response quality.",
                      "Quality scores are shown only when your telemetry includes metadata.quality_score."]}


def _attach_quality(db: Session, f: Filters, rows: list[dict]) -> None:
    q = apply_filters(select(LLMRequest.provider, LLMRequest.model, LLMRequest.metadata_), f)
    scores: dict[tuple[str, str], list[float]] = {}
    for prov, mod, meta in db.execute(q):
        v = (meta or {}).get("quality_score")
        if isinstance(v, (int, float)) and 0 <= v <= 1:
            scores.setdefault((prov, mod), []).append(float(v))
    for r in rows:
        s = scores.get((r["provider"], r["model"]))
        if s:
            r["quality_score"] = _r(float(np.mean(s)), 4)
            r["quality_samples"] = len(s)


def spend_in_window(db: Session, workspace_id, start: datetime, end: datetime, project_id=None) -> Decimal:
    """Exact Decimal spend (confirmed cost when present, else estimate), summed in the database."""
    from sqlalchemy import func

    q = select(func.coalesce(func.sum(func.coalesce(LLMRequest.confirmed_cost, LLMRequest.estimated_cost)), 0))
    q = apply_filters(q, Filters(workspace_id, start, end, [project_id] if project_id else []))
    return Decimal(str(db.scalar(q) or 0))
