from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from app.demo.generator import generate
from app.models import AlertEvent, AlertRule, LLMRequest
from app.services.alerts import evaluate_rules
from app.services.anomalies import DetectorConfig, detect, score_series
from app.services.insights import Toolbox, rule_based_answer
from tests.conftest import add_price, event, make_tenant


import pytest


@pytest.fixture
def no_bg_eval(monkeypatch):
    """Ingestion triggers throttled alert evaluation in the background; disable it to evaluate explicitly."""
    from app.routers import telemetry
    monkeypatch.setattr(telemetry, "_maybe_evaluate", lambda ws: None)


def _ingest(client, t, events):
    for i in range(0, len(events), 500):
        r = client.post("/api/v1/telemetry/batch", json={"events": events[i:i + 500]}, headers=t["ingest"])
        assert r.status_code == 202, r.text


# ----------------------------------------------------------------------------- budgets & alerts
def test_budget_alert_fires_once_per_threshold_and_period(client, db, no_bg_eval):
    t = make_tenant(db)
    add_price(db, pin="10", pout="10", pcache=None)  # $0.012 per default event
    b = client.post("/api/v1/budgets", json={"name": "Daily", "period": "daily", "amount": "0.10", "warn_thresholds": [50, 80, 100]},
                    headers=t["auth"]).json()
    now = datetime.now(timezone.utc)
    ts = max(now.replace(hour=0, minute=0, second=1, microsecond=0), now - timedelta(minutes=5)).isoformat()
    _ingest(client, t, [event(i, timestamp=ts) for i in range(7)])  # $0.084 -> 84%
    ev = evaluate_rules(db, t["workspace"].id)
    assert len(ev) == 1 and ev[0].threshold == 80 and ev[0].severity == "warning"
    assert evaluate_rules(db, t["workspace"].id) == []  # deduplicated
    _ingest(client, t, [event(100 + i, timestamp=ts) for i in range(3)])  # 120%
    ev = evaluate_rules(db, t["workspace"].id)
    assert len(ev) == 1 and ev[0].threshold == 100 and ev[0].severity == "critical"
    status = client.get("/api/v1/budgets", headers=t["auth"]).json()["items"][0]["status"]
    assert round(status["utilization"], 2) == 1.2 and status["budget_id"] == b["id"]


def test_latency_and_error_rules_respect_cooldown(client, db, no_bg_eval):
    t = make_tenant(db)
    r = client.post("/api/v1/alerts", json={"name": "slow", "rule_type": "latency_p95", "threshold": 1000, "window_minutes": 60,
                                            "min_requests": 5, "cooldown_minutes": 30}, headers=t["auth"])
    assert r.status_code == 201
    client.post("/api/v1/alerts", json={"name": "errors", "rule_type": "error_rate", "threshold": 0.2, "min_requests": 5}, headers=t["auth"])
    _ingest(client, t, [event(i, latency_ms=3000.0, status="error" if i % 2 else "success") for i in range(10)])
    first = evaluate_rules(db, t["workspace"].id)
    assert {e.title.split(" ")[0] for e in first} == {"P95", "Error"}
    assert evaluate_rules(db, t["workspace"].id) == []
    assert evaluate_rules(db, t["workspace"].id, now=datetime.now(timezone.utc) + timedelta(minutes=20)) == []  # in cooldown
    later = evaluate_rules(db, t["workspace"].id, now=datetime.now(timezone.utc) + timedelta(minutes=31))
    # latency rule (30 min cooldown) re-fires; error-rate rule (default 60 min cooldown) is still suppressed
    assert [e.title.split(" ")[0] for e in later] == ["P95"]
    assert db.query(AlertEvent).count() == 3


def test_ingestion_triggers_background_alert_evaluation(client, db):
    from app.routers import telemetry
    telemetry._last_eval.clear()
    t = make_tenant(db)
    client.post("/api/v1/alerts", json={"name": "slow", "rule_type": "latency_p95", "threshold": 100, "min_requests": 3}, headers=t["auth"])
    _ingest(client, t, [event(i, latency_ms=900.0) for i in range(5)])
    alerts = client.get("/api/v1/alerts", headers=t["auth"]).json()
    assert alerts["unread"] == 1 and alerts["events"][0]["value"] == 900.0


def test_alert_rule_validation(client, db):
    t = make_tenant(db)
    bad = client.post("/api/v1/alerts", json={"name": "x", "rule_type": "error_rate", "threshold": 5}, headers=t["auth"])
    assert bad.status_code == 422
    hook = client.post("/api/v1/alerts", json={"name": "x", "rule_type": "latency_p95", "threshold": 5, "channels": ["webhook"],
                                               "webhook_url": "http://internal/hook"}, headers=t["auth"])
    assert hook.status_code == 422


def test_webhook_blocks_private_targets(db):
    from app.services.alerts import WebhookNotifier
    rule = AlertRule(name="r", rule_type="latency_p95", webhook_url="https://127.0.0.1/hook")
    ev = AlertEvent(severity="warning", title="t", message="m", triggered_at=datetime.now(timezone.utc))
    assert WebhookNotifier().send(rule, ev)["status"] == "blocked"


# ----------------------------------------------------------------------------- anomaly detection
def _hourly(values, start="2026-01-01"):
    return pd.Series(values, index=pd.date_range(start, periods=len(values), freq="h", tz="UTC"), dtype=float)


def test_mad_detector_flags_spike_not_diurnal_pattern():
    rng = np.random.default_rng(0)
    hours = np.arange(24 * 14)
    base = 100 + 60 * np.sin(2 * np.pi * (hours % 24) / 24)
    vals = base + rng.normal(0, 5, len(hours))
    vals[-5] = base[-5] * 3
    sc = score_series(_hourly(vals), DetectorConfig(), "requests")
    flagged = sc.index[sc["robust_z"] >= 4.5]
    assert list(flagged) == [sc.index[-5]]


def test_detect_end_to_end_finds_injected_cost_spike(client, db):
    t = make_tenant(db)
    add_price(db)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    rng = np.random.default_rng(3)
    evs, i = [], 0
    for h in range(24 * 12, 0, -1):
        ts = now - timedelta(hours=h)
        n = 8 if h != 30 else 80  # spike 30 hours ago
        for _ in range(n):
            evs.append(event(i, timestamp=(ts + timedelta(minutes=int(rng.integers(0, 59)))).isoformat(),
                             input_tokens=int(rng.normal(1000, 50)), latency_ms=float(rng.normal(800, 40))))
            i += 1
    t["workspace"].retention_days = 400
    db.commit()
    _ingest(client, t, evs)
    found = detect(db, t["workspace"].id, now=now, eval_days=3, history_days=9)
    metrics = {(f["metric"], f["window_start"].replace(tzinfo=timezone.utc)) for f in found if not f["dimension"]}
    spike_hour = now - timedelta(hours=30)
    assert ("cost", spike_hour) in metrics and ("requests", spike_hour) in metrics
    assert not any(f["metric"] == "latency_p95" and not f["dimension"] for f in found)
    a = next(f for f in found if f["metric"] == "cost" and not f["dimension"])
    assert a["severity"] in ("high", "critical") and "mad" in a["methods"] and a["evidence"]["contributors"]
    # idempotent persistence
    detect(db, t["workspace"].id, now=now, eval_days=3, history_days=9)
    from app.models import Anomaly
    assert db.query(Anomaly).count() == len(found)
    api = client.get("/api/v1/anomalies?days=30", headers=t["auth"]).json()["items"]
    assert len(api) == len(found) and api[0]["explanation"]


def test_flat_series_has_no_anomalies():
    rng = np.random.default_rng(1)
    sc = score_series(_hourly(100 + rng.normal(0, 3, 24 * 14)), DetectorConfig(), "cost")
    assert not (sc["robust_z"] >= DetectorConfig().strong_z).any()


# ----------------------------------------------------------------------------- insights
def test_assistant_uses_scoped_tools_with_real_numbers(client, db):
    a, b = make_tenant(db, "a"), make_tenant(db, "b")
    add_price(db)
    _ingest(client, a, [event(i) for i in range(10)])
    _ingest(client, b, [event(i, model="gpt-4o") for i in range(50)])
    tb = Toolbox(db, a["workspace"].id)
    assert "execute_sql" not in tb.registry() and set(tb.registry()) >= {
        "get_cost_breakdown", "compare_models", "get_latency_percentiles", "find_expensive_requests",
        "get_token_usage", "get_budget_status", "get_cost_forecast", "get_anomalies"}
    cb = tb.call("get_cost_breakdown", {"days": 7, "group_by": "model", "sql": "DROP TABLE x"})
    expected = 10 * (1000 * 0.15 + 200 * 0.6) / 1e6
    assert abs(cb["total_cost"] - round(expected, 4)) < 1e-9 and [r["key"] for r in cb["rows"]] == ["openai/gpt-4o-mini"]
    text, calls = rule_based_answer(tb, "Which model is slowing down my application?", 7)
    assert calls[0]["name"] == "get_latency_percentiles" and "ms" in text
    r = client.post("/api/v1/insights/chat", json={"message": "What is my projected monthly spending?"}, headers=a["auth"]).json()
    assert r["engine"] == "rule-based" and {c["name"] for c in r["tool_calls"]} == {"get_cost_forecast", "get_budget_status"}


def test_recommendations_never_invent_savings(client, db):
    t = make_tenant(db)
    add_price(db)
    evs = [event(i, metadata={"prompt_hash": "same" if i % 2 else f"u{i}"}) for i in range(40)]
    _ingest(client, t, evs)
    items = client.get("/api/v1/recommendations", headers=t["auth"]).json()["items"]
    cache = next(r for r in items if r["kind"] == "caching")
    per = (1000 * 0.15 + 200 * 0.6) / 1e6
    assert cache["evidence"]["repeat_requests"] == 19
    assert abs(cache["estimated_monthly_savings"] - round(19 * per * 30 / 14, 2)) < 0.011
    assert all(r["estimated_monthly_savings"] is None for r in items if r["kind"] in ("model_evaluation", "prompt_compression"))


# ----------------------------------------------------------------------------- demo data
def test_demo_generator_is_reproducible_and_large_enough():
    end = datetime(2026, 11, 1, tzinfo=timezone.utc)
    a, b = generate(end, 30, 42), generate(end, 30, 42)
    assert len(a) >= 10_000 and a[:50] == b[:50] and a[-1]["event_id"] == b[-1]["event_id"]
    assert len({e["provider"] for e in a}) >= 5 and any(e["status"] == "error" for e in a)
    assert all(e["metadata"]["synthetic"] for e in a[:100])
    assert generate(end, 30, 7)[0] != a[0]
