"""Hybrid anomaly detection.

For each hourly series (cost, requests, tokens, P95 latency, error rate, and per-model P95 latency):

1. Seasonal baseline: median of the same hour-of-day over the previous 7 days (handles diurnal traffic).
2. Median absolute deviation of residuals over the trailing 7 days -> robust z-score (primary signal).
3. Rolling mean / standard deviation of residuals (classic z-score) -> corroboration.
4. Trailing P99 percentile threshold -> corroboration.
5. Isolation Forest over the multivariate hourly feature vector, used only when >= 10 days of history exist.

A point is anomalous when robust z >= 4 and at least one other method agrees (or robust z >= 8), and the
change is practically meaningful (>= 30% above baseline). Consecutive anomalous hours are merged into one
event with supporting evidence and a plain-language explanation.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import utcnow
from ..models import Anomaly
from .analytics import Filters, load_frame

WEEK = 24 * 7
METRIC_LABEL = {
    "cost": "Hourly spend", "requests": "Request volume", "tokens": "Token consumption",
    "latency_p95": "P95 latency", "error_rate": "Error rate", "multivariate": "Combined traffic profile",
}
UNITS = {"cost": "$", "requests": " req", "tokens": " tok", "latency_p95": " ms", "error_rate": ""}


@dataclass
class DetectorConfig:
    robust_z: float = 4.5
    strong_z: float = 8.0
    min_ratio: float = 1.3
    min_history_hours: int = 48
    min_requests_for_rates: int = 10
    min_requests_per_model_latency: int = 5
    iforest_min_hours: int = 24 * 10
    iforest_contamination: float = 0.01


def hourly_frame(df: pd.DataFrame, start: datetime, end: datetime) -> pd.DataFrame:
    idx = pd.date_range(pd.Timestamp(start).floor("h"), pd.Timestamp(end).floor("h"), freq="h", tz="UTC")
    if df.empty:
        return pd.DataFrame(index=idx, columns=["cost", "requests", "tokens", "latency_p95", "error_rate"], dtype=float)
    g = df.set_index("timestamp").groupby(pd.Grouper(freq="h"))
    out = pd.DataFrame({
        "cost": g["cost"].sum(min_count=1),
        "requests": g.size(),
        "tokens": g["input_tokens"].sum() + g["output_tokens"].sum(),
        "latency_p95": g["latency_ms"].quantile(0.95),
        "errors": g["is_error"].sum(),
    }).reindex(idx)
    out[["cost", "requests", "tokens", "errors"]] = out[["cost", "requests", "tokens", "errors"]].fillna(0)
    out["error_rate"] = np.where(out["requests"] > 0, out["errors"] / out["requests"].clip(lower=1), np.nan)
    return out


def score_series(s: pd.Series, cfg: DetectorConfig, metric: str = "cost", n: pd.Series | None = None) -> pd.DataFrame:
    s = s.astype(float)
    hour = s.index.hour
    baseline = s.groupby(hour).transform(lambda g: g.shift(1).rolling(7, min_periods=3).median())
    resid = s - baseline
    hist = resid.shift(1)
    mad = hist.abs().rolling(WEEK, min_periods=cfg.min_history_hours).median()
    # Noise floors stop near-zero MADs (quiet hours, zero-error baselines) from producing huge z-scores.
    if metric == "error_rate" and n is not None:
        pbar = s.shift(1).rolling(WEEK, min_periods=cfg.min_history_hours).mean().clip(lower=0.005)
        floor = np.sqrt(pbar * (1 - pbar) / n.clip(lower=1))
    elif metric == "requests":
        floor = np.sqrt(baseline.abs().clip(lower=1))
    elif metric in ("cost", "tokens"):
        floor = 0.10 * baseline.abs() + 1e-9
    else:
        floor = 0.05 * baseline.abs() + 1e-9
    robust_z = 0.6745 * resid / np.maximum(mad, floor)
    mean = hist.rolling(WEEK, min_periods=cfg.min_history_hours).mean()
    std = hist.rolling(WEEK, min_periods=cfg.min_history_hours).std()
    classic_z = (resid - mean) / std.replace(0, np.nan)
    p99 = s.shift(1).rolling(WEEK, min_periods=cfg.min_history_hours).quantile(0.99)
    return pd.DataFrame({"value": s, "baseline": baseline, "robust_z": robust_z, "classic_z": classic_z, "p99": p99})


def _severity(z: float, ratio: float) -> str:
    if z >= 12 or (z >= 6 and ratio >= 3):
        return "critical"
    if z >= 8 or (z >= 5 and ratio >= 2):
        return "high"
    if z >= 5:
        return "medium"
    return "low"


def _fmt(metric: str, v: float | None) -> str:
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "n/a"
    if metric == "cost":
        return f"${v:,.4f}"
    if metric == "error_rate":
        return f"{v * 100:.1f}%"
    if metric == "latency_p95":
        return f"{v:,.0f} ms"
    return f"{v:,.0f}{UNITS.get(metric, '')}"


def _contributors(df: pd.DataFrame, metric: str, ws: pd.Timestamp, we: pd.Timestamp) -> list[dict]:
    if metric not in ("cost", "tokens", "requests") or df.empty:
        return []
    col = {"cost": "cost", "tokens": None, "requests": None}[metric]
    d = df.copy()
    d["v"] = d["cost"] if col else (d["input_tokens"] + d["output_tokens"] if metric == "tokens" else 1)
    d["hour"] = d["timestamp"].dt.floor("h")
    win = d[(d["hour"] >= ws) & (d["hour"] <= we)]
    hours = int((we - ws) / pd.Timedelta(hours=1)) + 1
    base_parts = []
    for k in range(1, 8):
        o = pd.Timedelta(days=k)
        base_parts.append(d[(d["hour"] >= ws - o) & (d["hour"] <= we - o)])
    base = pd.concat(base_parts) if base_parts else d.iloc[0:0]
    cur = win.groupby(["provider", "model"])["v"].sum()
    prev = base.groupby(["provider", "model"])["v"].sum() / 7
    delta = (cur.sub(prev, fill_value=0)).sort_values(ascending=False)
    out = []
    for (prov, mod), dv in delta.head(3).items():
        if dv <= 0:
            continue
        out.append({"provider": prov, "model": mod, "observed": round(float(cur.get((prov, mod), 0)), 6),
                    "typical": round(float(prev.get((prov, mod), 0)), 6), "increase": round(float(dv), 6), "window_hours": hours})
    return out


def _flags(sc: pd.DataFrame, metric: str, frame: pd.DataFrame, cfg: DetectorConfig, iso_flags: pd.Series | None,
           min_requests: int | None = None) -> pd.Series:
    v, b = sc["value"], sc["baseline"]
    methods = pd.DataFrame(index=sc.index)
    methods["mad"] = sc["robust_z"] >= cfg.robust_z
    methods["rolling_mean"] = sc["classic_z"] >= 3
    methods["percentile"] = v > sc["p99"]
    methods["isolation_forest"] = iso_flags.reindex(sc.index).fillna(False).astype(bool) if iso_flags is not None else False
    agree = methods[["rolling_mean", "percentile", "isolation_forest"]].sum(axis=1)
    ok = (methods["mad"] & (agree >= 1)) | (sc["robust_z"] >= cfg.strong_z)
    ok &= v >= b * cfg.min_ratio
    if metric in ("error_rate", "latency_p95"):
        ok &= frame["requests"].reindex(sc.index).fillna(0) >= (min_requests or cfg.min_requests_for_rates)
    if metric == "error_rate":
        ok &= (v - b) >= 0.05
    sc["methods"] = methods.apply(lambda r: [m for m in methods.columns if bool(r[m])], axis=1)
    return ok.fillna(False)


def _isolation_forest(frame: pd.DataFrame, cfg: DetectorConfig) -> pd.Series | None:
    feats = frame[["cost", "requests", "tokens", "latency_p95", "error_rate"]].copy()
    feats = feats.dropna()
    if len(feats) < cfg.iforest_min_hours:
        return None
    from sklearn.ensemble import IsolationForest
    from sklearn.preprocessing import StandardScaler

    X = np.log1p(feats.clip(lower=0).to_numpy())
    hr = feats.index.hour.to_numpy()
    X = np.column_stack([X, np.sin(2 * np.pi * hr / 24), np.cos(2 * np.pi * hr / 24)])
    X = StandardScaler().fit_transform(X)
    model = IsolationForest(n_estimators=200, contamination=cfg.iforest_contamination, random_state=0).fit(X)
    pred = model.predict(X)
    return pd.Series(pred == -1, index=feats.index)


def _segments(mask: pd.Series) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    segs, start, prev = [], None, None
    for ts, flag in mask.items():
        if flag and start is None:
            start = ts
        if not flag and start is not None:
            segs.append((start, prev))
            start = None
        prev = ts
    if start is not None:
        segs.append((start, prev))
    return segs


def detect(db: Session, workspace_id, now: datetime | None = None, eval_days: int = 7, history_days: int = 14,
           cfg: DetectorConfig | None = None, persist: bool = True) -> list[dict]:
    cfg = cfg or DetectorConfig()
    now = now or utcnow()
    start = now - timedelta(days=eval_days + history_days)
    eval_start = pd.Timestamp(now - timedelta(days=eval_days)).floor("h")
    df = load_frame(db, Filters(workspace_id, start, now))
    if df.empty:
        return []
    frame = hourly_frame(df, start, now)
    frame = frame.iloc[:-1]  # drop the in-progress hour
    iso = _isolation_forest(frame, cfg)

    found: list[dict] = []
    series_specs: list[tuple[str, dict, pd.Series, pd.DataFrame, int | None]] = [
        (m, {}, frame[m], frame, None) for m in ("cost", "requests", "tokens", "latency_p95", "error_rate")
    ]
    # Per-model latency, per-provider error rate and per-application tokens localize incidents that are
    # diluted in workspace totals.
    for (prov, mod), g in df.groupby(["provider", "model"]):
        if len(g) >= 24 * 7:
            mf = hourly_frame(g, start, now).iloc[:-1]
            series_specs.append(("latency_p95", {"provider": prov, "model": mod}, mf["latency_p95"], mf, cfg.min_requests_per_model_latency))
    for prov, g in df.groupby("provider"):
        if len(g) >= 24 * 7:
            pf = hourly_frame(g, start, now).iloc[:-1]
            series_specs.append(("error_rate", {"provider": prov}, pf["error_rate"], pf, 5))
    for app, g in df.dropna(subset=["application"]).groupby("application"):
        if len(g) >= 24 * 7:
            af = hourly_frame(g, start, now).iloc[:-1]
            series_specs.append(("tokens", {"application": app}, af["tokens"], af, None))

    for metric, dim, s, fr, min_req in series_specs:
        sc = score_series(s, cfg, metric, fr["requests"])
        flags = _flags(sc, metric, fr, cfg, iso if not dim else None, min_req)
        flags &= sc.index >= eval_start
        for ws, we in _segments(flags):
            seg = sc.loc[ws:we]
            peak_ts = seg["robust_z"].idxmax()
            peak = seg.loc[peak_ts]
            z = float(np.nan_to_num(peak["robust_z"], nan=0.0, posinf=99.0))
            z = min(z, 99.0)
            obs, exp = float(peak["value"]), float(peak["baseline"])
            ratio = obs / exp if exp > 0 else float("inf")
            methods = sorted({m for ms in seg["methods"] for m in ms})
            sub = df
            for k, v in dim.items():
                sub = sub[sub[k] == v]
            contributors = _contributors(sub, metric, ws, we)
            dim_label = (" for " + "/".join(str(v) for v in dim.values())) if dim else ""
            expl = (f"{METRIC_LABEL[metric]}{dim_label} reached {_fmt(metric, obs)} at {peak_ts:%Y-%m-%d %H:00} UTC, "
                    f"versus a typical {_fmt(metric, exp)} for that hour of day over the previous week "
                    f"({'%.1f×' % ratio if np.isfinite(ratio) else 'from ~0'} baseline, robust z = {z:.1f}). "
                    f"Detected by: {', '.join(methods)}.")
            if contributors:
                c = contributors[0]
                expl += f" Largest contributor: {c['provider']}/{c['model']} ({_fmt(metric, c['observed'])} vs typical {_fmt(metric, c['typical'])})."
            item = {
                "metric": metric, "dimension": dim, "window_start": ws.to_pydatetime(),
                "window_end": (we + pd.Timedelta(hours=1)).to_pydatetime(), "observed": round(obs, 6),
                "expected": round(exp, 6), "score": round(min(z, 999.0), 3), "methods": methods,
                "severity": _severity(z, ratio if np.isfinite(ratio) else 10),
                "evidence": {"peak_hour": peak_ts.isoformat(), "ratio_to_baseline": round(ratio, 3) if np.isfinite(ratio) else None,
                             "robust_z": round(z, 3), "classic_z": None if pd.isna(peak["classic_z"]) else round(float(peak["classic_z"]), 3),
                             "trailing_p99": None if pd.isna(peak["p99"]) else round(float(peak["p99"]), 6),
                             "hours": len(seg), "contributors": contributors,
                             "baseline_method": "same hour-of-day median, previous 7 days",
                             "isolation_forest_active": iso is not None},
                "explanation": expl,
                "dedup_key": f"{metric}:{','.join(f'{k}={v}' for k, v in sorted(dim.items())) or '*'}:{ws.isoformat()}",
            }
            found.append(item)

    if persist:
        existing = set(db.scalars(select(Anomaly.dedup_key).where(Anomaly.workspace_id == workspace_id,
                                                                  Anomaly.dedup_key.in_([f["dedup_key"] for f in found] or [""]))))
        for item in found:
            if item["dedup_key"] in existing:
                continue
            db.add(Anomaly(workspace_id=workspace_id, detected_at=utcnow(), **item))
        db.commit()
    return found
