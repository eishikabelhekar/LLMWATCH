"""Seed the demo workspace.  Usage:  python -m app.demo.seed [--days 30] [--seed 42] [--reset]"""
from __future__ import annotations

import argparse
import uuid
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..db import SessionLocal, create_all, utcnow
from ..models import AlertEvent, AlertRule, Anomaly, DailyMetric, Recommendation, ApiKey, Budget, LLMRequest, Profile, Project, Workspace, WorkspaceMember
from ..security import DEMO_USER_ID, hash_api_key
from ..services import recommendations
from ..services.alerts import evaluate_rules
from ..services.anomalies import detect
from ..services.pricing import PricingRegistry
from ..services.rollup import rollup_days
from .generator import generate
from .pricing_seed import seed_example_pricing

DEMO_WS_ID = uuid.UUID("00000000-0000-4000-8000-0000000000d1")
DEMO_API_KEY = "lw_test_demo0000000000000000000000000000"  # only valid in the local demo workspace
PROJECTS = {"support-copilot": "Support Copilot", "rag-search": "RAG Search", "agent-platform": "Agent Platform"}


def seed(db: Session, days: int = 30, seed_value: int = 42, reset: bool = False, end=None) -> dict:
    end = end or utcnow().replace(minute=0, second=0, microsecond=0)
    ws = db.get(Workspace, DEMO_WS_ID)
    if ws and reset:
        db.delete(ws)
        db.commit()
        ws = None
    if ws is None:
        ws = Workspace(id=DEMO_WS_ID, name="Demo workspace (synthetic data)", slug="demo", is_demo=True, retention_days=400)
        db.add(ws)
        db.flush()
    if db.get_bind().dialect.name == "postgresql":
        # Supabase: profiles.id references auth.users. For LOCAL demo databases only, register the demo user there.
        from sqlalchemy import text
        if db.execute(text("select to_regclass('auth.users')")).scalar():
            db.execute(text("insert into auth.users (id, email) values (:id, :e) on conflict (id) do nothing"),
                       {"id": str(DEMO_USER_ID), "e": "demo@llmwatch.local"})
    if db.get(Profile, DEMO_USER_ID) is None:
        db.add(Profile(id=DEMO_USER_ID, email="demo@llmwatch.local", display_name="Demo User"))
        db.flush()
    if not db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == ws.id, WorkspaceMember.user_id == DEMO_USER_ID)):
        db.add(WorkspaceMember(workspace_id=ws.id, user_id=DEMO_USER_ID, role="owner"))
    projects = {}
    for slug, name in PROJECTS.items():
        p = db.scalar(select(Project).where(Project.workspace_id == ws.id, Project.slug == slug))
        if p is None:
            p = Project(workspace_id=ws.id, name=name, slug=slug, description="Synthetic demo project")
            db.add(p)
            db.flush()
        projects[slug] = p
    if not db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_api_key(DEMO_API_KEY))):
        db.add(ApiKey(workspace_id=ws.id, project_id=projects["support-copilot"].id, name="Demo SDK key",
                      key_prefix=DEMO_API_KEY[:12], key_hash=hash_api_key(DEMO_API_KEY)))
    db.commit()

    seed_example_pricing(db, price_change_at=end - timedelta(days=15))
    for model in (LLMRequest, Anomaly, AlertEvent, Recommendation, DailyMetric):
        db.execute(delete(model).where(model.workspace_id == ws.id))
    db.commit()

    events = generate(end, days, seed_value)
    reg = PricingRegistry(db)
    rows = []
    for e in events:
        est, pid = reg.estimate(e["provider"], e["model"], e["timestamp"], e["input_tokens"], e["output_tokens"], e["cached_tokens"])
        meta = dict(e["metadata"], cost_status="estimated" if est is not None else "unknown")
        rows.append({"id": uuid.uuid4(), "workspace_id": ws.id, "project_id": projects[e["project"]].id,
                     "estimated_cost": est, "pricing_version_id": pid, "confirmed_cost": None, "metadata_": meta, "created_at": utcnow(),
                     **{k: v for k, v in e.items() if k not in ("project", "metadata")}})
    for i in range(0, len(rows), 2000):
        db.bulk_insert_mappings(LLMRequest, rows[i:i + 2000])
    db.commit()

    # Budgets and alert rules
    if not db.scalar(select(Budget).where(Budget.workspace_id == ws.id)):
        mb = Budget(workspace_id=ws.id, name="Workspace monthly budget", period="monthly", amount=Decimal("70"), warn_thresholds=[50, 80, 100])
        dbud = Budget(workspace_id=ws.id, name="Agent Platform daily budget", period="daily", amount=Decimal("12"),
                      project_id=projects["agent-platform"].id, warn_thresholds=[80, 100])
        db.add_all([mb, dbud])
        db.flush()
        db.add_all([
            AlertRule(workspace_id=ws.id, budget_id=mb.id, name="Monthly budget utilization", rule_type="budget"),
            AlertRule(workspace_id=ws.id, budget_id=dbud.id, project_id=projects["agent-platform"].id, name="Agent daily budget", rule_type="budget"),
            AlertRule(workspace_id=ws.id, name="P95 latency > 6s", rule_type="latency_p95", threshold=6000, window_minutes=60, cooldown_minutes=120),
            AlertRule(workspace_id=ws.id, name="Error rate > 5%", rule_type="error_rate", threshold=0.05, window_minutes=60, cooldown_minutes=60),
            AlertRule(workspace_id=ws.id, name="Spending anomaly", rule_type="spend_anomaly", window_minutes=60 * 24 * 30),
        ])
        db.commit()

    found = detect(db, ws.id, now=end, eval_days=days - 10, history_days=10)
    alerts = evaluate_rules(db, ws.id, now=end)
    rollup_days(db, ws.id, days=days + 1)
    recs = recommendations.refresh(db, ws.id)
    return {"workspace_id": str(ws.id), "requests": len(rows), "anomalies": len(found), "alerts": len(alerts),
            "recommendations": len(recs), "demo_api_key": DEMO_API_KEY}


def main() -> None:
    ap = argparse.ArgumentParser(description="Seed LLMWatch demo data (synthetic)")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--reset", action="store_true")
    args = ap.parse_args()
    create_all()
    db = SessionLocal()
    try:
        print(seed(db, args.days, args.seed, args.reset))
    finally:
        db.close()


if __name__ == "__main__":
    main()
