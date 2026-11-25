"""Evidence-based optimization recommendations.

Rules:
* Savings are reported only when directly measurable from telemetry (e.g. cost of exact repeat requests).
  Scenario figures (e.g. "per 10% fewer input tokens") are labelled as scenarios, not predictions.
* Model-switch suggestions are framed as *evaluations*; quality is never assumed equivalent.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import utcnow
from ..models import Budget, LLMRequest, Recommendation
from .alerts import budget_status
from .analytics import Filters, apply_filters, load_frame
from .stats import percentiles


def _monthly(x: float, days: float) -> float:
    return x * 30.0 / max(days, 1e-9)


def generate(db: Session, workspace_id, days: int = 14) -> list[dict]:
    now = utcnow()
    f = Filters(workspace_id, now - timedelta(days=days), now)
    df = load_frame(db, f)
    recs: list[dict] = []
    if df.empty:
        return recs
    total_cost = float(df["cost"].sum())

    # 1) Caching: exact repeated prompts (by fingerprint) on the same model
    rows = db.execute(apply_filters(select(LLMRequest.id, LLMRequest.metadata_), f)).all()
    hashes = {str(i): (m or {}).get("prompt_hash") for i, m in rows}
    df["prompt_hash"] = df["id"].astype(str).map(hashes)
    dup = df[df["prompt_hash"].notna() & ~df["is_error"]]
    if not dup.empty:
        grp = dup.groupby(["provider", "model", "prompt_hash"]).agg(n=("id", "size"), cost=("cost", "sum"), avg=("cost", "mean"))
        rep = grp[grp["n"] >= 3]
        if not rep.empty:
            repeat_cost = float(((rep["n"] - 1) * rep["avg"]).sum())
            n_repeats = int((rep["n"] - 1).sum())
            top = rep.sort_values("cost", ascending=False).head(5).reset_index()
            recs.append({
                "kind": "caching", "dedup_key": "caching:exact_repeats",
                "title": f"{n_repeats:,} repeated identical prompts could be served from a cache",
                "detail": (f"Over the last {days} days, {len(rep):,} distinct prompts were sent 3+ times with identical content "
                           f"(matched by prompt fingerprint). Repeats after the first call cost ${repeat_cost:,.2f}. "
                           "Validate that these responses are deterministic or tolerate staleness before caching."),
                "evidence": {"window_days": days, "repeat_requests": n_repeats, "distinct_prompts": int(len(rep)),
                             "repeat_cost": round(repeat_cost, 4),
                             "top": [{"provider": r.provider, "model": r.model, "prompt_hash": r.prompt_hash, "count": int(r.n),
                                      "cost": round(float(r.cost), 4)} for r in top.itertuples()]},
                "estimated_monthly_savings": round(_monthly(repeat_cost, days), 2),
                "savings_basis": "Upper bound: cost of repeat calls in the window, scaled to 30 days, assuming a 100% cache hit rate.",
                "confidence": "medium",
            })

    # 2) Prompt compression: input-dominated spend
    if total_cost > 0:
        for (prov, mod), g in df.groupby(["provider", "model"]):
            gc = float(g["cost"].sum())
            if gc < 0.1 * total_cost or g["output_tokens"].sum() == 0:
                continue
            ratio = g["input_tokens"].sum() / max(1, g["output_tokens"].sum())
            if ratio < 8:
                continue
            # share of cost from input tokens, using actual stored pricing ratios is not possible per row cheaply;
            # use token ratio as evidence and a scenario estimate scaled by token share.
            p95_in = percentiles(g["input_tokens"], (95,))["p95"]
            recs.append({
                "kind": "prompt_compression", "dedup_key": f"compression:{prov}/{mod}",
                "title": f"{prov}/{mod}: prompts are {ratio:.0f}× longer than responses",
                "detail": (f"{mod} accounts for {gc / total_cost:.0%} of spend in the last {days} days, with an average of "
                           f"{g['input_tokens'].mean():,.0f} input vs {g['output_tokens'].mean():,.0f} output tokens per request "
                           f"(P95 input {p95_in:,.0f}). Review system prompts, retrieved context size and conversation history "
                           "truncation. Measure response quality before and after any change."),
                "evidence": {"window_days": days, "model_cost": round(gc, 4), "cost_share": round(gc / total_cost, 4),
                             "avg_input_tokens": round(float(g["input_tokens"].mean()), 1),
                             "avg_output_tokens": round(float(g["output_tokens"].mean()), 1),
                             "input_output_ratio": round(float(ratio), 2), "p95_input_tokens": p95_in},
                "estimated_monthly_savings": None,
                "savings_basis": "Not estimated: depends on how much context can be removed without hurting quality.",
                "confidence": "low",
            })

    # 3) Model evaluation: within the SAME application, a markedly cheaper model already serves traffic
    priced = df[df["cost"].notna() & df["application"].notna()]
    for app, ga in priced.groupby("application"):
        app_cost = float(ga["cost"].sum())
        if app_cost < 0.05 * total_cost:
            continue
        bm = ga.groupby(["provider", "model"]).agg(avg_cost=("cost", "mean"), n=("id", "size"), cost=("cost", "sum"), err=("is_error", "mean"))
        if len(bm) < 2:
            continue
        (prov, mod), row = next(bm.sort_values("cost", ascending=False).iterrows())
        cheaper = bm[(bm["avg_cost"] <= 0.4 * row["avg_cost"]) & (bm["n"] >= 100) & (bm["err"] <= row["err"] + 0.02)]
        if cheaper.empty or row["cost"] < 0.3 * app_cost:
            continue
        (cprov, cmod), crow = next(cheaper.sort_values("avg_cost").iterrows())
        recs.append({
            "kind": "model_evaluation", "dedup_key": f"model_eval:{app}:{prov}/{mod}->{cprov}/{cmod}",
            "title": f"{app}: evaluate {cmod} for part of the {mod} traffic",
            "detail": (f"In {app}, {mod} averages ${row['avg_cost']:.5f}/request and drove ${row['cost']:,.2f} over {days} days, while "
                       f"{cmod} already serves {int(crow['n']):,} requests of the same application at ${crow['avg_cost']:.5f}/request "
                       f"({1 - crow['err']:.1%} success). Request mixes may differ between models. Run an offline evaluation on "
                       "representative tasks against your quality bar before routing more traffic; LLMWatch never switches models automatically."),
            "evidence": {"window_days": days, "application": app,
                         "current": {"provider": prov, "model": mod, "avg_cost": round(float(row["avg_cost"]), 8),
                                     "requests": int(row["n"]), "success_rate": round(1 - float(row["err"]), 4)},
                         "candidate": {"provider": cprov, "model": cmod, "avg_cost": round(float(crow["avg_cost"]), 8),
                                       "requests": int(crow["n"]), "success_rate": round(1 - float(crow["err"]), 4)},
                         "scenario_10pct_traffic_monthly": round(_monthly(0.1 * float(row["n"]) * (float(row["avg_cost"]) - float(crow["avg_cost"])), days), 2)},
            "estimated_monthly_savings": None,
            "savings_basis": "Not estimated: depends on how much traffic can move without losing quality. Evidence includes a 10%-of-traffic scenario computed from observed averages.",
            "confidence": "low",
        })

    # 4) Latency degradation per model: last 24h P95 vs previous 7 days
    last = df[df["timestamp"] >= now - timedelta(hours=24)]
    prior = df[(df["timestamp"] < now - timedelta(hours=24)) & (df["timestamp"] >= now - timedelta(days=8))]
    for (prov, mod), g in last.groupby(["provider", "model"]):
        p = prior[(prior["provider"] == prov) & (prior["model"] == mod)]
        if len(g) < 50 or len(p) < 200:
            continue
        cur95 = percentiles(g["latency_ms"], (95,))["p95"]
        old95 = percentiles(p["latency_ms"], (95,))["p95"]
        if cur95 and old95 and cur95 > 1.5 * old95:
            recs.append({
                "kind": "latency", "dedup_key": f"latency:{prov}/{mod}:{now:%Y-%m-%d}",
                "title": f"{mod} P95 latency rose {cur95 / old95:.1f}× in the last 24h",
                "detail": f"P95 latency for {prov}/{mod} is {cur95:,.0f} ms over the last 24 hours ({len(g)} requests) vs {old95:,.0f} ms over the prior 7 days ({len(p)} requests). Check provider status, prompt length changes and rate limiting.",
                "evidence": {"current_p95_ms": round(cur95, 1), "baseline_p95_ms": round(old95, 1), "current_requests": int(len(g)),
                             "baseline_requests": int(len(p)), "avg_input_tokens_now": round(float(g["input_tokens"].mean()), 1),
                             "avg_input_tokens_before": round(float(p["input_tokens"].mean()), 1)},
                "estimated_monthly_savings": None, "savings_basis": None, "confidence": "high",
            })

    # 5) Budget overrun forecast
    for b in db.scalars(select(Budget).where(Budget.workspace_id == workspace_id, Budget.active.is_(True), Budget.period == "monthly")):
        st = budget_status(db, b, now)
        if st.get("forecast_over_budget"):
            recs.append({
                "kind": "budget", "dedup_key": f"budget_forecast:{b.id}:{st['period_key']}",
                "title": f"{b.name} is forecast to exceed its ${st['amount']:,.0f} budget",
                "detail": f"Month-to-date spend is ${st['spent']:,.2f} ({(st['utilization'] or 0):.0%}). The linear forecast projects ${st['forecast_total']:,.2f} by month end.",
                "evidence": st, "estimated_monthly_savings": None, "savings_basis": None, "confidence": "medium",
            })
    return recs


def refresh(db: Session, workspace_id, days: int = 14) -> list[Recommendation]:
    recs = generate(db, workspace_id, days)
    now = utcnow()
    existing = {r.dedup_key: r for r in db.scalars(select(Recommendation).where(Recommendation.workspace_id == workspace_id))}
    for r in recs:
        sav = r.pop("estimated_monthly_savings")
        row = existing.get(r["dedup_key"])
        if row is None:
            row = Recommendation(workspace_id=workspace_id, created_at=now, **r)
            db.add(row)
        else:
            for k, v in r.items():
                setattr(row, k, v)
        row.estimated_monthly_savings = None if sav is None or np.isnan(sav) else Decimal(str(sav))
        row.updated_at = now
    db.commit()
    return list(db.scalars(select(Recommendation).where(Recommendation.workspace_id == workspace_id).order_by(Recommendation.updated_at.desc())))
