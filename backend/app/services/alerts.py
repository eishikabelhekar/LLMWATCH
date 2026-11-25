"""Alert evaluation with deduplication + cooldowns, and pluggable notification channels."""
from __future__ import annotations

import ipaddress
import logging
import socket
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import as_utc, utcnow
from ..models import AlertEvent, AlertRule, Anomaly, Budget
from .analytics import Filters, load_frame, spend_in_window
from .stats import percentiles

log = logging.getLogger("llmwatch.alerts")


# ----------------------------------------------------------------------------- notifiers
class Notifier:
    channel = "base"

    def send(self, rule: AlertRule, event: AlertEvent) -> dict:  # pragma: no cover - interface
        raise NotImplementedError


class InAppNotifier(Notifier):
    """The persisted alert_event *is* the in-app notification."""

    channel = "in_app"

    def send(self, rule, event):
        return {"status": "delivered"}


def _is_public_host(host: str) -> bool:
    try:
        for info in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        return True
    except Exception:
        return False


class WebhookNotifier(Notifier):
    channel = "webhook"

    def __init__(self, client: httpx.Client | None = None):
        self.client = client

    def send(self, rule, event):
        url = rule.webhook_url
        if not url:
            return {"status": "skipped", "reason": "no webhook_url"}
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname or not _is_public_host(parsed.hostname):
            return {"status": "blocked", "reason": "webhook must be https to a public host"}
        payload = {"type": "llmwatch.alert", "rule": rule.name, "rule_type": rule.rule_type, "severity": event.severity,
                   "title": event.title, "message": event.message, "value": event.value, "threshold": event.threshold,
                   "triggered_at": event.triggered_at.isoformat()}
        try:
            client = self.client or httpx.Client(timeout=5.0)
            r = client.post(url, json=payload, follow_redirects=False)
            return {"status": "delivered" if r.status_code < 300 else "failed", "http_status": r.status_code}
        except Exception as exc:  # never let delivery failures break evaluation
            return {"status": "failed", "error": type(exc).__name__}


class EmailNotifier(Notifier):
    """Extension point: plug an SMTP / transactional email provider here."""

    channel = "email"

    def send(self, rule, event):
        log.info("email alert (not configured) to=%s title=%s", rule.email, event.title)
        return {"status": "not_configured"}


NOTIFIERS: dict[str, Notifier] = {"in_app": InAppNotifier(), "webhook": WebhookNotifier(), "email": EmailNotifier()}


# ----------------------------------------------------------------------------- evaluation
@dataclass
class Breach:
    dedup_key: str
    severity: str
    title: str
    message: str
    value: float | None
    threshold: float | None
    period_scoped: bool = False  # True: fire once per period (budgets); False: respect cooldown


def period_bounds(period: str, now: datetime) -> tuple[datetime, datetime, str]:
    if period == "daily":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return start, start + timedelta(days=1), start.strftime("%Y-%m-%d")
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt, start.strftime("%Y-%m")


def budget_status(db: Session, budget: Budget, now: datetime | None = None) -> dict:
    from .forecast import monthly_forecast

    now = now or utcnow()
    start, end, key = period_bounds(budget.period, now)
    spent = spend_in_window(db, budget.workspace_id, start, now, budget.project_id)
    amount = Decimal(str(budget.amount))
    util = float(spent / amount) if amount else None
    out = {"budget_id": str(budget.id), "name": budget.name, "period": budget.period, "period_key": key,
           "amount": float(amount), "spent": float(spent), "utilization": None if util is None else round(util, 4),
           "thresholds": budget.warn_thresholds, "project_id": str(budget.project_id) if budget.project_id else None,
           "period_start": start.isoformat(), "period_end": end.isoformat()}
    if budget.period == "monthly":
        fc = monthly_forecast(db, Filters(budget.workspace_id, start, now, [budget.project_id] if budget.project_id else []), as_of=now)
        out["forecast_total"] = fc.get("projected_total")
        out["forecast_over_budget"] = fc.get("projected_total") is not None and fc["projected_total"] > float(amount)
    return out


def _evaluate_rule(db: Session, rule: AlertRule, now: datetime) -> list[Breach]:
    window_start = now - timedelta(minutes=rule.window_minutes)
    if rule.rule_type == "budget":
        budget = db.get(Budget, rule.budget_id) if rule.budget_id else None
        if budget is None or not budget.active:
            return []
        st = budget_status(db, budget, now)
        util = (st["utilization"] or 0) * 100
        crossed = [t for t in sorted(budget.warn_thresholds) if util >= t]
        if not crossed:
            return []
        t = crossed[-1]  # only the highest crossed threshold; lower ones were (or are now) superseded
        sev = "critical" if t >= 100 else ("warning" if t >= 80 else "info")
        return [Breach(f"budget:{budget.id}:{st['period_key']}:{t}", sev,
                       f"{budget.name}: {t}% of {budget.period} budget reached",
                       f"Spent ${st['spent']:,.2f} of ${st['amount']:,.2f} ({util:.1f}%) for {st['period_key']}.",
                       round(util, 2), float(t), period_scoped=True)]

    if rule.rule_type in ("latency_p95", "error_rate"):
        f = Filters(rule.workspace_id, window_start, now, [rule.project_id] if rule.project_id else [],
                    [rule.filters["provider"]] if rule.filters.get("provider") else [],
                    [rule.filters["model"]] if rule.filters.get("model") else [],
                    [rule.filters["application"]] if rule.filters.get("application") else [])
        df = load_frame(db, f)
        if len(df) < rule.min_requests:
            return []
        scope = " / ".join(v for v in (rule.filters.get("provider"), rule.filters.get("model")) if v) or "all models"
        if rule.rule_type == "latency_p95":
            p95 = percentiles(df["latency_ms"], (95,))["p95"]
            if p95 is not None and p95 > float(rule.threshold):
                sev = "critical" if p95 > 2 * float(rule.threshold) else "warning"
                return [Breach(f"latency:{rule.id}", sev, f"P95 latency above {float(rule.threshold):,.0f} ms ({scope})",
                               f"P95 latency was {p95:,.0f} ms over the last {rule.window_minutes} min across {len(df)} requests.",
                               round(p95, 2), float(rule.threshold))]
        else:
            er = float(df["is_error"].mean())
            if er > float(rule.threshold):
                sev = "critical" if er > 2 * float(rule.threshold) else "warning"
                return [Breach(f"error_rate:{rule.id}", sev, f"Error rate above {float(rule.threshold) * 100:.1f}% ({scope})",
                               f"{int(df['is_error'].sum())} of {len(df)} requests failed ({er * 100:.1f}%) in the last {rule.window_minutes} min.",
                               round(er, 4), float(rule.threshold))]
        return []

    if rule.rule_type in ("spend_anomaly", "token_anomaly"):
        metric = "cost" if rule.rule_type == "spend_anomaly" else "tokens"
        since = as_utc(rule.last_evaluated_at) or window_start
        q = select(Anomaly).where(Anomaly.workspace_id == rule.workspace_id, Anomaly.metric == metric,
                                  Anomaly.detected_at >= since, Anomaly.status == "open")
        out = []
        for a in db.scalars(q):
            sev = "critical" if a.severity in ("critical", "high") else "warning"
            out.append(Breach(f"anomaly:{a.id}", sev, f"{'Spending' if metric == 'cost' else 'Token'} anomaly detected",
                              a.explanation, float(a.observed), float(a.expected) if a.expected is not None else None,
                              period_scoped=True))
        return out
    return []


def evaluate_rules(db: Session, workspace_id, now: datetime | None = None, notifiers: dict[str, Notifier] | None = None) -> list[AlertEvent]:
    now = now or utcnow()
    notifiers = notifiers or NOTIFIERS
    created: list[AlertEvent] = []
    rules = db.scalars(select(AlertRule).where(AlertRule.workspace_id == workspace_id, AlertRule.enabled.is_(True))).all()
    for rule in rules:
        try:
            breaches = _evaluate_rule(db, rule, now)
        except Exception:  # pragma: no cover - one bad rule must not block others
            log.exception("alert rule %s failed", rule.id)
            continue
        for b in breaches:
            q = select(AlertEvent).where(AlertEvent.rule_id == rule.id, AlertEvent.dedup_key == b.dedup_key)
            if not b.period_scoped:
                q = q.where(AlertEvent.triggered_at >= now - timedelta(minutes=rule.cooldown_minutes))
            if db.scalar(q.limit(1)) is not None:
                continue  # deduplicated / in cooldown
            ev = AlertEvent(workspace_id=workspace_id, rule_id=rule.id, dedup_key=b.dedup_key, severity=b.severity,
                            title=b.title, message=b.message, value=b.value, threshold=b.threshold, triggered_at=now)
            db.add(ev)
            db.flush()
            ev.delivery = {ch: notifiers[ch].send(rule, ev) for ch in (rule.channels or ["in_app"]) if ch in notifiers}
            created.append(ev)
        rule.last_evaluated_at = now
    db.commit()
    return created
