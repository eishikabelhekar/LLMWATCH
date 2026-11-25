from __future__ import annotations

import csv
import io
import uuid

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..errors import ERROR_SCHEMA, APIError
from ..models import LLMRequest, ModelPricing, Project
from ..ratelimit import rate_limit
from ..security import UserContext, get_user_context
from ..services.analytics import Filters, apply_filters
from .deps import filters_dep

router = APIRouter(prefix="/api/v1/requests", tags=["requests"], dependencies=[Depends(rate_limit("api"))],
                   responses={401: ERROR_SCHEMA, 404: ERROR_SCHEMA})

SORTABLE = {"timestamp": LLMRequest.timestamp, "latency_ms": LLMRequest.latency_ms, "estimated_cost": LLMRequest.estimated_cost,
            "input_tokens": LLMRequest.input_tokens, "output_tokens": LLMRequest.output_tokens, "model": LLMRequest.model}


def _query(f: Filters, search: str | None, min_latency: float | None, error_type: str | None):
    q = apply_filters(select(LLMRequest), f)
    if search:
        s = search.strip()[:200]
        q = q.where(or_(LLMRequest.request_id == s, LLMRequest.trace_id == s, LLMRequest.event_id == s,
                        LLMRequest.model.ilike(f"%{s}%"), LLMRequest.application.ilike(f"%{s}%")))
    if min_latency:
        q = q.where(LLMRequest.latency_ms >= min_latency)
    if error_type:
        q = q.where(LLMRequest.error_type == error_type)
    return q


def _row(r: LLMRequest, names: dict) -> dict:
    meta = r.metadata_ or {}
    return {"id": str(r.id), "event_id": r.event_id, "request_id": r.request_id, "trace_id": r.trace_id, "timestamp": r.timestamp.isoformat(),
            "project_id": str(r.project_id), "project": names.get(r.project_id), "provider": r.provider, "model": r.model,
            "application": r.application, "endpoint": r.endpoint, "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
            "cached_tokens": r.cached_tokens, "latency_ms": r.latency_ms, "time_to_first_token_ms": r.time_to_first_token_ms,
            "is_streaming": r.is_streaming,
            "estimated_cost": None if r.estimated_cost is None else float(r.estimated_cost),
            "confirmed_cost": None if r.confirmed_cost is None else float(r.confirmed_cost),
            "cost_status": meta.get("cost_status"), "status": r.status, "http_status": r.http_status, "error_type": r.error_type}


@router.get("", summary="Search, filter, sort and paginate request history")
def list_requests(f: Filters = Depends(filters_dep), page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
                  sort: str = Query("timestamp"), order: str = Query("desc", pattern="^(asc|desc)$"),
                  search: str | None = Query(None, max_length=200), min_latency_ms: float | None = Query(None, ge=0),
                  error_type: str | None = Query(None, max_length=100), db: Session = Depends(get_db)):
    if sort not in SORTABLE:
        raise APIError(422, "invalid_sort", f"sort must be one of {sorted(SORTABLE)}")
    q = _query(f, search, min_latency_ms, error_type)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    col = SORTABLE[sort]
    q = q.order_by(col.desc().nulls_last() if order == "desc" else col.asc().nulls_last(), LLMRequest.id).offset((page - 1) * page_size).limit(page_size)
    names = {p.id: p.name for p in db.scalars(select(Project).where(Project.workspace_id == f.workspace_id))}
    return {"items": [_row(r, names) for r in db.scalars(q)], "page": page, "page_size": page_size, "total": total,
            "pages": (total + page_size - 1) // page_size}


@router.get("/export.csv", summary="Export filtered requests as CSV (max 50,000 rows)")
def export_csv(f: Filters = Depends(filters_dep), search: str | None = Query(None, max_length=200),
               min_latency_ms: float | None = None, error_type: str | None = None, db: Session = Depends(get_db)):
    q = _query(f, search, min_latency_ms, error_type).order_by(LLMRequest.timestamp.desc()).limit(50_000)
    names = {p.id: p.name for p in db.scalars(select(Project).where(Project.workspace_id == f.workspace_id))}
    cols = ["id", "timestamp", "request_id", "trace_id", "project", "provider", "model", "application", "endpoint", "input_tokens",
            "output_tokens", "cached_tokens", "latency_ms", "time_to_first_token_ms", "estimated_cost", "confirmed_cost", "cost_status",
            "status", "http_status", "error_type"]

    def gen():
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        yield buf.getvalue()
        for r in db.scalars(q.execution_options(yield_per=1000)):
            buf.seek(0)
            buf.truncate()
            row = _row(r, names)
            # Neutralise spreadsheet formula injection from untrusted telemetry strings.
            row = {k: (f"'{v}" if isinstance(v, str) and v[:1] in "=+-@" else v) for k, v in row.items()}
            w.writerow(row)
            yield buf.getvalue()

    return StreamingResponse(gen(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=llmwatch-requests.csv"})


@router.get("/{request_id}", summary="Request detail (metadata only; prompts are not stored by default)")
def get_request(request_id: uuid.UUID, ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db)):
    r = db.get(LLMRequest, request_id)
    if r is None or r.workspace_id != ctx.workspace.id:
        raise APIError(404, "not_found", "Request not found")
    names = {p.id: p.name for p in db.scalars(select(Project).where(Project.workspace_id == ctx.workspace.id))}
    out = _row(r, names)
    out["metadata"] = r.metadata_ or {}
    pricing = db.get(ModelPricing, r.pricing_version_id) if r.pricing_version_id else None
    out["pricing"] = None if pricing is None else {
        "id": str(pricing.id), "version": pricing.version, "input_per_mtok": float(pricing.input_per_mtok),
        "output_per_mtok": float(pricing.output_per_mtok),
        "cached_input_per_mtok": None if pricing.cached_input_per_mtok is None else float(pricing.cached_input_per_mtok),
        "is_example": pricing.is_example, "source_url": pricing.source_url}
    out["trace"] = [] if not r.trace_id else [
        {"id": str(x.id), "timestamp": x.timestamp.isoformat(), "model": x.model, "latency_ms": x.latency_ms, "status": x.status,
         "estimated_cost": None if x.estimated_cost is None else float(x.estimated_cost)}
        for x in db.scalars(select(LLMRequest).where(LLMRequest.workspace_id == ctx.workspace.id, LLMRequest.trace_id == r.trace_id)
                            .order_by(LLMRequest.timestamp).limit(50))]
    return out
