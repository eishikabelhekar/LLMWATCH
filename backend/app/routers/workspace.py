"""Auth helpers, projects & API keys, workspace settings, pricing registry, insights, audit logs."""
from __future__ import annotations

import re
import secrets
import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db, utcnow
from ..errors import ERROR_SCHEMA, APIError
from ..models import ApiKey, AuditLog, LLMModel, ModelPricing, Profile, Project, Provider, Recommendation, WorkspaceMember
from ..ratelimit import rate_limit
from ..schemas import (ApiKeyCreate, ApiKeyCreated, ApiKeyOut, ChatRequest, ChatResponse, PricingCreate, PricingOut, PricingUpdate,
                       ProjectCreate, ProjectOut, WorkspaceSettingsUpdate)
from ..security import UserContext, generate_api_key, get_user_context, issue_demo_token, require_role
from ..services import insights, recommendations
from ..services.audit import audit
from ..services.pricing import PricingRegistry, pricing_overlaps
from ..services.rollup import enforce_retention

router = APIRouter(prefix="/api/v1", dependencies=[Depends(rate_limit("api"))], responses={401: ERROR_SCHEMA, 403: ERROR_SCHEMA, 422: ERROR_SCHEMA})


# ----------------------------------------------------------------------------- auth
@router.get("/auth/config", tags=["auth"], summary="Public auth configuration for the frontend")
def auth_config():
    s = get_settings()
    return {"demo_mode": s.demo_mode, "supabase_configured": bool(s.supabase_url)}


@router.post("/auth/demo-login", tags=["auth"], summary="Passwordless login to the demo workspace (DEMO_MODE only)")
def demo_login():
    if not get_settings().demo_mode:
        raise APIError(404, "not_found", "Demo mode is disabled")
    return {"access_token": issue_demo_token(), "token_type": "bearer"}


@router.get("/me", tags=["auth"], summary="Current user, role and workspaces")
def me(ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db)):
    from ..models import Workspace

    ms = db.execute(select(WorkspaceMember, Workspace).join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
                    .where(WorkspaceMember.user_id == ctx.user.id)).all()
    return {"user": {"id": str(ctx.user.id), "email": ctx.user.email, "display_name": ctx.user.display_name},
            "workspace": {"id": str(ctx.workspace.id), "name": ctx.workspace.name, "is_demo": ctx.workspace.is_demo,
                          "retention_days": ctx.workspace.retention_days, "store_prompts": ctx.workspace.store_prompts},
            "role": ctx.role,
            "workspaces": [{"id": str(w.id), "name": w.name, "role": m.role, "is_demo": w.is_demo} for m, w in ms]}


# ----------------------------------------------------------------------------- projects & keys
@router.post("/projects", tags=["projects"], response_model=ProjectOut, status_code=201, summary="Create a project")
def create_project(body: ProjectCreate, ctx: UserContext = Depends(require_role("member")), db: Session = Depends(get_db)):
    slug = body.slug or re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-")[:90] or f"project-{secrets.token_hex(2)}"
    if db.scalar(select(Project.id).where(Project.workspace_id == ctx.workspace.id, Project.slug == slug)):
        raise APIError(409, "conflict", f"A project with slug '{slug}' already exists")
    p = Project(workspace_id=ctx.workspace.id, name=body.name, slug=slug, description=body.description, environment=body.environment)
    db.add(p)
    db.flush()
    audit(db, ctx, "project.create", "project", p.id, {"name": p.name})
    db.commit()
    return p


@router.get("/projects", tags=["projects"], response_model=list[ProjectOut], summary="List projects")
def list_projects(ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db)):
    return db.scalars(select(Project).where(Project.workspace_id == ctx.workspace.id).order_by(Project.created_at)).all()


def _project(db, ctx, project_id) -> Project:
    p = db.get(Project, project_id)
    if p is None or p.workspace_id != ctx.workspace.id:
        raise APIError(404, "not_found", "Project not found")
    return p


@router.get("/projects/{project_id}/keys", tags=["projects"], response_model=list[ApiKeyOut])
def list_keys(project_id: uuid.UUID, ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db)):
    _project(db, ctx, project_id)
    return db.scalars(select(ApiKey).where(ApiKey.project_id == project_id).order_by(ApiKey.created_at.desc())).all()


@router.post("/projects/{project_id}/keys", tags=["projects"], response_model=ApiKeyCreated, status_code=201,
             summary="Create an ingestion API key (returned once)")
def create_key(project_id: uuid.UUID, body: ApiKeyCreate, ctx: UserContext = Depends(require_role("admin")), db: Session = Depends(get_db)):
    p = _project(db, ctx, project_id)
    raw, prefix, h = generate_api_key()
    k = ApiKey(workspace_id=ctx.workspace.id, project_id=p.id, name=body.name, key_prefix=prefix, key_hash=h, created_by=ctx.user.id)
    db.add(k)
    db.flush()
    audit(db, ctx, "api_key.create", "api_key", k.id, {"project": p.slug, "prefix": prefix})
    db.commit()
    return ApiKeyCreated(**ApiKeyOut.model_validate(k).model_dump(), key=raw)


@router.delete("/projects/{project_id}/keys/{key_id}", tags=["projects"], summary="Revoke an API key")
def revoke_key(project_id: uuid.UUID, key_id: uuid.UUID, ctx: UserContext = Depends(require_role("admin")), db: Session = Depends(get_db)):
    _project(db, ctx, project_id)
    k = db.get(ApiKey, key_id)
    if k is None or k.project_id != project_id:
        raise APIError(404, "not_found", "Key not found")
    k.revoked_at = utcnow()
    audit(db, ctx, "api_key.revoke", "api_key", k.id, {"prefix": k.key_prefix})
    db.commit()
    return {"id": str(k.id), "revoked_at": k.revoked_at.isoformat()}


# ----------------------------------------------------------------------------- workspace settings
@router.patch("/workspace", tags=["workspace"], summary="Update workspace settings (retention, prompt storage)")
def update_workspace(body: WorkspaceSettingsUpdate, ctx: UserContext = Depends(require_role("admin")), db: Session = Depends(get_db)):
    ws = ctx.workspace
    changes = body.model_dump(exclude_none=True)
    for k, v in changes.items():
        setattr(ws, k, v)
    db.add(ws)
    audit(db, ctx, "workspace.update", "workspace", ws.id, changes)
    db.commit()
    return {"id": str(ws.id), "name": ws.name, "retention_days": ws.retention_days, "store_prompts": ws.store_prompts}


@router.post("/workspace/retention/run", tags=["workspace"], summary="Delete telemetry older than the retention window")
def run_retention(ctx: UserContext = Depends(require_role("admin")), db: Session = Depends(get_db)):
    n = enforce_retention(db, ctx.workspace)
    audit(db, ctx, "retention.run", "workspace", ctx.workspace.id, {"deleted": n})
    db.commit()
    return {"deleted": n}


@router.get("/workspace/members", tags=["workspace"])
def members(ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db)):
    rows = db.execute(select(WorkspaceMember, Profile).join(Profile, Profile.id == WorkspaceMember.user_id)
                      .where(WorkspaceMember.workspace_id == ctx.workspace.id)).all()
    return {"items": [{"user_id": str(p.id), "email": p.email, "role": m.role} for m, p in rows]}


@router.get("/audit-logs", tags=["workspace"], summary="Audit log (admin)")
def audit_logs(limit: int = Query(100, ge=1, le=500), ctx: UserContext = Depends(require_role("admin")), db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditLog).where(AuditLog.workspace_id == ctx.workspace.id).order_by(AuditLog.created_at.desc()).limit(limit)).all()
    return {"items": [{"id": str(a.id), "action": a.action, "target_type": a.target_type, "target_id": a.target_id, "details": a.details,
                       "actor_id": str(a.actor_id) if a.actor_id else None, "created_at": a.created_at.isoformat()} for a in rows]}


# ----------------------------------------------------------------------------- pricing registry
def require_pricing_admin(ctx: UserContext = Depends(get_user_context)) -> UserContext:
    s = get_settings()
    allowed = {e.strip().lower() for e in s.pricing_admin_emails.split(",") if e.strip()}
    is_demo_admin = s.demo_mode and ctx.workspace.is_demo and ctx.role in ("owner", "admin")
    if not is_demo_admin and (ctx.user.email or "").lower() not in allowed:
        raise APIError(403, "forbidden", "Editing the shared pricing registry requires a pricing administrator (PRICING_ADMIN_EMAILS)")
    return ctx


def _pricing_out(p: ModelPricing) -> PricingOut:
    return PricingOut(id=p.id, provider=p.model.provider.slug, model=p.model.slug, version=p.version, currency=p.currency,
                      input_per_mtok=p.input_per_mtok, output_per_mtok=p.output_per_mtok, cached_input_per_mtok=p.cached_input_per_mtok,
                      effective_from=p.effective_from, effective_to=p.effective_to, source_url=p.source_url, is_example=p.is_example,
                      rules=p.rules or {}, notes=p.notes)


@router.get("/pricing", tags=["pricing"], response_model=list[PricingOut], summary="Pricing registry (all versions)")
def list_pricing(ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db)):
    rows = db.scalars(select(ModelPricing).join(LLMModel).join(Provider).order_by(Provider.slug, LLMModel.slug, ModelPricing.effective_from.desc())).all()
    return [_pricing_out(p) for p in rows]


@router.post("/pricing", tags=["pricing"], response_model=PricingOut, status_code=201, summary="Add a price version")
def create_pricing(body: PricingCreate, ctx: UserContext = Depends(require_pricing_admin), db: Session = Depends(get_db)):
    m = PricingRegistry(db).resolve_model(body.provider, body.model)
    if pricing_overlaps(db, m.id, body.effective_from, body.effective_to):
        raise APIError(409, "pricing_overlap", "Another price version overlaps this effective range. Set effective_to on the old version first.")
    p = ModelPricing(model_id=m.id, version=body.version, input_per_mtok=body.input_per_mtok, output_per_mtok=body.output_per_mtok,
                     cached_input_per_mtok=body.cached_input_per_mtok, effective_from=body.effective_from, effective_to=body.effective_to,
                     source_url=str(body.source_url) if body.source_url else None, is_example=body.is_example, rules=body.rules, notes=body.notes)
    db.add(p)
    db.flush()
    audit(db, ctx, "pricing.create", "model_pricing", p.id, {"model": f"{body.provider}/{body.model}", "version": body.version})
    db.commit()
    db.refresh(p)
    return _pricing_out(p)


@router.patch("/pricing/{pricing_id}", tags=["pricing"], response_model=PricingOut, summary="Close or annotate a price version")
def update_pricing(pricing_id: uuid.UUID, body: PricingUpdate, ctx: UserContext = Depends(require_pricing_admin), db: Session = Depends(get_db)):
    p = db.get(ModelPricing, pricing_id)
    if p is None:
        raise APIError(404, "not_found", "Pricing version not found")
    data = body.model_dump(exclude_unset=True)
    if "effective_to" in data and data["effective_to"] is not None and pricing_overlaps(db, p.model_id, p.effective_from, data["effective_to"], exclude=p.id):
        raise APIError(409, "pricing_overlap", "Range would overlap another version")
    for k, v in data.items():
        setattr(p, k, str(v) if k == "source_url" and v else v)
    audit(db, ctx, "pricing.update", "model_pricing", p.id, {k: str(v) for k, v in data.items()})
    db.commit()
    return _pricing_out(p)


# ----------------------------------------------------------------------------- insights
@router.post("/insights/chat", tags=["insights"], response_model=ChatResponse, summary="Ask the optimization assistant")
def chat(body: ChatRequest, ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db)):
    if body.project_id:
        _project(db, ctx, body.project_id)
    res = insights.answer(db, ctx.workspace.id, body.message, [m.model_dump() for m in body.history], body.days, body.project_id)
    return res


@router.get("/recommendations", tags=["insights"], summary="Evidence-based optimization recommendations")
def get_recommendations(days: int = Query(14, ge=1, le=90), refresh: bool = Query(True), status: str | None = Query("open"),
                        ctx: UserContext = Depends(get_user_context), db: Session = Depends(get_db)):
    rows = recommendations.refresh(db, ctx.workspace.id, days) if refresh else db.scalars(
        select(Recommendation).where(Recommendation.workspace_id == ctx.workspace.id)).all()
    if status:
        rows = [r for r in rows if r.status == status]
    return {"items": [{"id": str(r.id), "kind": r.kind, "title": r.title, "detail": r.detail, "evidence": r.evidence,
                       "estimated_monthly_savings": None if r.estimated_monthly_savings is None else float(r.estimated_monthly_savings),
                       "savings_basis": r.savings_basis, "confidence": r.confidence, "status": r.status,
                       "updated_at": r.updated_at.isoformat()} for r in rows]}


class RecUpdate(BaseModel):
    status: str


@router.patch("/recommendations/{rec_id}", tags=["insights"], summary="Dismiss or mark a recommendation as applied")
def update_rec(rec_id: uuid.UUID, body: RecUpdate, ctx: UserContext = Depends(require_role("member")), db: Session = Depends(get_db)):
    if body.status not in ("open", "dismissed", "applied"):
        raise APIError(422, "invalid_status", "status must be open, dismissed or applied")
    r = db.get(Recommendation, rec_id)
    if r is None or r.workspace_id != ctx.workspace.id:
        raise APIError(404, "not_found", "Recommendation not found")
    r.status = body.status
    audit(db, ctx, "recommendation.update", "recommendation", r.id, {"status": body.status})
    db.commit()
    return {"id": str(r.id), "status": r.status}
