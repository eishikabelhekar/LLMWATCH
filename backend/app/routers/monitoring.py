"""Anomalies, budgets, alert rules and alert events."""
from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db, utcnow
from ..errors import ERROR_SCHEMA, APIError
from ..models import AlertEvent, AlertRule, Anomaly, Budget, Project
from ..ratelimit import rate_limit
from ..schemas import AlertEventOut, AlertRuleCreate, AlertRuleOut, BudgetCreate, BudgetOut
from ..security import UserContext, get_user_context, require_role
from ..services.alerts import budget_status, evaluate_rules
from ..services.anomalies import detect
from ..services.audit import audit

router = APIRouter(prefix="/api/v1", dependencies=[Depends(rate_limit("api"))], responses={401: ERROR_SCHEMA, 403: ERROR_SCHEMA, 422: ERROR_SCHEMA})


def _check_project(db: Session, ctx: UserContext, project_id):
    if project_id is None:
        return
    p = db.get(Project, project_id)
    if p is None or p.workspace_id != ctx.workspace.id:
        raise APIError(404, "not_found", "Project not found")


# ----------------------------------------------------------------------------- anomalies
@router.get("/anomalies", tags=["anomalies"], summary="Anomaly timeline")
def list_anomalies(days: int = Query(30, ge=1, le=365), status: str | None = Query(None, pattern="^(open|resolved|ignored)$"),
                   metric: str | None = None, severity: str | None = None,
                   ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db)):
    q = select(Anomaly).where(Anomaly.workspace_id == ctx.workspace.id, Anomaly.window_start >= utcnow() - timedelta(days=days))
    if status:
        q = q.where(Anomaly.status == status)
    if metric:
        q = q.where(Anomaly.metric == metric)
    if severity:
        q = q.where(Anomaly.severity == severity)
    items = db.scalars(q.order_by(Anomaly.window_start.desc()).limit(500)).all()
    return {"items": [{"id": str(a.id), "metric": a.metric, "dimension": a.dimension, "window_start": a.window_start.isoformat(),
                       "window_end": a.window_end.isoformat(), "observed": a.observed, "expected": a.expected, "score": a.score,
                       "methods": a.methods, "severity": a.severity, "evidence": a.evidence, "explanation": a.explanation,
                       "status": a.status, "detected_at": a.detected_at.isoformat(),
                       "resolved_at": a.resolved_at.isoformat() if a.resolved_at else None} for a in items]}


@router.post("/anomalies/detect", tags=["anomalies"], summary="Run anomaly detection now")
def run_detection(eval_days: int = Query(7, ge=1, le=60), ctx: UserContext = Depends(require_role("member")), db: Session = Depends(get_db)):
    found = detect(db, ctx.workspace.id, eval_days=eval_days)
    return {"detected": len(found)}


class AnomalyUpdate(BaseModel):
    status: str


@router.patch("/anomalies/{anomaly_id}", tags=["anomalies"], summary="Resolve or ignore an anomaly")
def update_anomaly(anomaly_id: uuid.UUID, body: AnomalyUpdate, ctx: UserContext = Depends(require_role("member")), db: Session = Depends(get_db)):
    if body.status not in ("open", "resolved", "ignored"):
        raise APIError(422, "invalid_status", "status must be open, resolved or ignored")
    a = db.get(Anomaly, anomaly_id)
    if a is None or a.workspace_id != ctx.workspace.id:
        raise APIError(404, "not_found", "Anomaly not found")
    a.status = body.status
    a.resolved_at = utcnow() if body.status != "open" else None
    audit(db, ctx, "anomaly.update", "anomaly", a.id, {"status": body.status})
    db.commit()
    return {"id": str(a.id), "status": a.status}


# ----------------------------------------------------------------------------- budgets
@router.post("/budgets", tags=["budgets"], response_model=BudgetOut, status_code=201, summary="Create a daily or monthly budget")
def create_budget(body: BudgetCreate, create_alert: bool = Query(True, description="Also create a budget alert rule"),
                  ctx: UserContext = Depends(require_role("member")), db: Session = Depends(get_db)):
    _check_project(db, ctx, body.project_id)
    b = Budget(workspace_id=ctx.workspace.id, **body.model_dump())
    db.add(b)
    db.flush()
    if create_alert:
        db.add(AlertRule(workspace_id=ctx.workspace.id, project_id=body.project_id, budget_id=b.id, name=f"{b.name} utilization",
                         rule_type="budget", cooldown_minutes=60))
    audit(db, ctx, "budget.create", "budget", b.id, {"amount": str(b.amount), "period": b.period})
    db.commit()
    return b


@router.get("/budgets", tags=["budgets"], summary="Budgets with current utilization")
def list_budgets(ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db)):
    items = db.scalars(select(Budget).where(Budget.workspace_id == ctx.workspace.id).order_by(Budget.created_at)).all()
    return {"items": [{**BudgetOut.model_validate(b).model_dump(mode="json"), "status": budget_status(db, b)} for b in items]}


@router.delete("/budgets/{budget_id}", tags=["budgets"], status_code=204)
def delete_budget(budget_id: uuid.UUID, ctx: UserContext = Depends(require_role("member")), db: Session = Depends(get_db)):
    b = db.get(Budget, budget_id)
    if b is None or b.workspace_id != ctx.workspace.id:
        raise APIError(404, "not_found", "Budget not found")
    audit(db, ctx, "budget.delete", "budget", b.id)
    db.delete(b)
    db.commit()


# ----------------------------------------------------------------------------- alerts
@router.post("/alerts", tags=["alerts"], response_model=AlertRuleOut, status_code=201, summary="Create an alert rule")
def create_alert(body: AlertRuleCreate, ctx: UserContext = Depends(require_role("member")), db: Session = Depends(get_db)):
    _check_project(db, ctx, body.project_id)
    if body.budget_id:
        b = db.get(Budget, body.budget_id)
        if b is None or b.workspace_id != ctx.workspace.id:
            raise APIError(404, "not_found", "Budget not found")
    data = body.model_dump(mode="json")
    data["webhook_url"] = str(body.webhook_url) if body.webhook_url else None
    for k in ("budget_id", "project_id"):
        data[k] = getattr(body, k)
    rule = AlertRule(workspace_id=ctx.workspace.id, **data)
    db.add(rule)
    audit(db, ctx, "alert_rule.create", "alert_rule", None, {"name": body.name, "type": body.rule_type})
    db.commit()
    return rule


@router.get("/alerts", tags=["alerts"], summary="Alert rules and recent alert events")
def list_alerts(ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db),
                status: str | None = Query(None, pattern="^(open|acknowledged)$"), limit: int = Query(100, ge=1, le=500)):
    rules = db.scalars(select(AlertRule).where(AlertRule.workspace_id == ctx.workspace.id).order_by(AlertRule.created_at)).all()
    q = select(AlertEvent).where(AlertEvent.workspace_id == ctx.workspace.id)
    if status:
        q = q.where(AlertEvent.status == status)
    events = db.scalars(q.order_by(AlertEvent.triggered_at.desc()).limit(limit)).all()
    unread = sum(1 for e in events if e.status == "open")
    return {"rules": [AlertRuleOut.model_validate(r).model_dump(mode="json") for r in rules],
            "events": [AlertEventOut.model_validate(e).model_dump(mode="json") for e in events], "unread": unread}


class RuleToggle(BaseModel):
    enabled: bool


@router.patch("/alerts/{rule_id}", tags=["alerts"], summary="Enable or disable a rule")
def toggle_rule(rule_id: uuid.UUID, body: RuleToggle, ctx: UserContext = Depends(require_role("member")), db: Session = Depends(get_db)):
    r = db.get(AlertRule, rule_id)
    if r is None or r.workspace_id != ctx.workspace.id:
        raise APIError(404, "not_found", "Rule not found")
    r.enabled = body.enabled
    audit(db, ctx, "alert_rule.update", "alert_rule", r.id, {"enabled": body.enabled})
    db.commit()
    return AlertRuleOut.model_validate(r)


@router.delete("/alerts/{rule_id}", tags=["alerts"], status_code=204)
def delete_rule(rule_id: uuid.UUID, ctx: UserContext = Depends(require_role("member")), db: Session = Depends(get_db)):
    r = db.get(AlertRule, rule_id)
    if r is None or r.workspace_id != ctx.workspace.id:
        raise APIError(404, "not_found", "Rule not found")
    audit(db, ctx, "alert_rule.delete", "alert_rule", r.id)
    db.delete(r)
    db.commit()


@router.post("/alerts/evaluate", tags=["alerts"], summary="Evaluate all alert rules now")
def evaluate_now(ctx: UserContext = Depends(require_role("member")), db: Session = Depends(get_db)):
    created = evaluate_rules(db, ctx.workspace.id)
    return {"triggered": [AlertEventOut.model_validate(e).model_dump(mode="json") for e in created]}


@router.post("/alerts/events/{event_id}/ack", tags=["alerts"], summary="Acknowledge a notification")
def ack_event(event_id: uuid.UUID, ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db)):
    e = db.get(AlertEvent, event_id)
    if e is None or e.workspace_id != ctx.workspace.id:
        raise APIError(404, "not_found", "Alert event not found")
    e.status, e.acknowledged_at = "acknowledged", utcnow()
    db.commit()
    return {"id": str(e.id), "status": e.status}
