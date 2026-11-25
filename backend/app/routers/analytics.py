from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import distinct, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..errors import ERROR_SCHEMA
from ..models import Budget, LLMRequest, Project
from ..ratelimit import rate_limit
from ..security import UserContext, get_user_context
from ..services import analytics as A
from ..services.alerts import budget_status
from .deps import filters_dep

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"], dependencies=[Depends(rate_limit("api"))],
                   responses={401: ERROR_SCHEMA, 422: ERROR_SCHEMA})


@router.get("/filters", summary="Available filter values for the workspace")
def filter_options(ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db)):
    ws = ctx.workspace.id

    def col(c):
        return sorted(x for x in db.scalars(select(distinct(c)).where(LLMRequest.workspace_id == ws)) if x)

    pairs = db.execute(select(distinct(LLMRequest.provider), LLMRequest.model).where(LLMRequest.workspace_id == ws)).all()
    projects = db.scalars(select(Project).where(Project.workspace_id == ws).order_by(Project.name)).all()
    return {"providers": col(LLMRequest.provider), "models": sorted({m for _, m in pairs}),
            "model_providers": [{"provider": p, "model": m} for p, m in sorted(pairs)],
            "applications": col(LLMRequest.application),
            "projects": [{"id": str(p.id), "name": p.name, "slug": p.slug} for p in projects],
            "workspace": {"id": str(ctx.workspace.id), "name": ctx.workspace.name, "is_demo": ctx.workspace.is_demo, "role": ctx.role}}


@router.get("/overview", summary="KPIs, period-over-period changes and chart series")
def overview(f: A.Filters = Depends(filters_dep), db: Session = Depends(get_db)):
    return A.overview(db, f)


@router.get("/latency", summary="Latency percentiles, TTFT, throughput, histograms and slowest requests")
def latency(f: A.Filters = Depends(filters_dep), threshold_ms: float | None = Query(None, gt=0), db: Session = Depends(get_db)):
    return A.latency(db, f, threshold_ms)


@router.get("/cost", summary="Spend by period / project / model, most expensive requests, budgets and forecast")
def cost(f: A.Filters = Depends(filters_dep), db: Session = Depends(get_db)):
    names = {p.id: p.name for p in db.scalars(select(Project).where(Project.workspace_id == f.workspace_id))}
    budgets = [budget_status(db, b) for b in db.scalars(select(Budget).where(Budget.workspace_id == f.workspace_id, Budget.active.is_(True)))]
    return A.cost(db, f, budgets, names)


@router.get("/tokens", summary="Token usage over time, by model and by application")
def tokens(f: A.Filters = Depends(filters_dep), db: Session = Depends(get_db)):
    return A.tokens(db, f)


@router.get("/models", summary="Model comparison with Pareto frontier (cost vs P95 latency)")
def models(f: A.Filters = Depends(filters_dep), db: Session = Depends(get_db)):
    return A.model_comparison(db, f)
