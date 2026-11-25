"""Daily rollups (daily_metrics) with mergeable latency histograms, plus retention enforcement."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..db import utcnow
from ..models import DailyMetric, LLMRequest, Workspace
from .analytics import Filters, load_frame
from .stats import LogHistogram


def rollup_days(db: Session, workspace_id, days: int = 2) -> int:
    end = utcnow()
    start = (end - timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
    df = load_frame(db, Filters(workspace_id, start, end))
    db.execute(delete(DailyMetric).where(DailyMetric.workspace_id == workspace_id, DailyMetric.day >= start.date()))
    if df.empty:
        db.commit()
        return 0
    df["day"] = df["timestamp"].dt.date
    n = 0
    for (pid, prov, mod, day), g in df.groupby(["project_id", "provider", "model", "day"]):
        db.add(DailyMetric(
            workspace_id=workspace_id, project_id=uuid.UUID(str(pid)), provider=prov, model=mod, day=day,
            request_count=len(g), error_count=int(g["is_error"].sum()),
            input_tokens=int(g["input_tokens"].sum()), output_tokens=int(g["output_tokens"].sum()),
            cached_tokens=int(g["cached_tokens"].sum()),
            estimated_cost=Decimal(str(round(float(g["estimated_cost"].sum()), 10))),
            unknown_cost_count=int(g["estimated_cost"].isna().sum()),
            latency_sum_ms=float(g["latency_ms"].sum()),
            latency_histogram=LogHistogram.from_values(g["latency_ms"]).to_json(),
            updated_at=utcnow(),
        ))
        n += 1
    db.commit()
    return n


def merged_percentile(rows: list[DailyMetric], q: float) -> float | None:
    """Percentile across rollup rows by merging histograms (never by averaging per-row percentiles)."""
    h = LogHistogram()
    for r in rows:
        h = h.merge(LogHistogram.from_json(r.latency_histogram))
    return h.quantile(q)


def enforce_retention(db: Session, workspace: Workspace, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=workspace.retention_days)
    res = db.execute(delete(LLMRequest).where(LLMRequest.workspace_id == workspace.id, LLMRequest.timestamp < cutoff))
    db.commit()
    return res.rowcount or 0


def all_workspaces(db: Session) -> list[Workspace]:
    return list(db.scalars(select(Workspace)))
