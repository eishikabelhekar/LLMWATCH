"""Authentication and authorization.

* Dashboard users: Supabase Auth JWTs (HS256 project secret or asymmetric JWKS), verified server-side.
* SDK ingestion: project API keys, stored only as HMAC-SHA256 hashes.
* RBAC: viewer < member < admin < owner, enforced on the backend for every workspace-scoped route.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta
from functools import lru_cache

import jwt
from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db, utcnow
from .errors import APIError
from .models import ApiKey, Profile, Project, Workspace, WorkspaceMember

ROLE_RANK = {"viewer": 0, "member": 1, "admin": 2, "owner": 3}
DEMO_USER_ID = uuid.UUID("00000000-0000-4000-8000-00000000d3e0")


# ---------------------------------------------------------------- API keys
def hash_api_key(raw: str) -> str:
    pepper = get_settings().api_key_pepper.encode()
    return hmac.new(pepper, raw.encode(), hashlib.sha256).hexdigest()


def generate_api_key(live: bool = True) -> tuple[str, str, str]:
    """Returns (raw_key, prefix, hash). The raw key is shown once and never stored."""
    raw = f"lw_{'live' if live else 'test'}_{secrets.token_urlsafe(32).replace('-', '').replace('_', '')[:40]}"
    return raw, raw[:12], hash_api_key(raw)


@dataclass
class IngestPrincipal:
    workspace: Workspace
    project: Project
    api_key: ApiKey


def _extract_key(authorization: str | None, x_key: str | None) -> str | None:
    if x_key:
        return x_key.strip()
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def require_ingest_key(
    authorization: str | None = Header(default=None),
    x_llmwatch_key: str | None = Header(default=None, alias="X-LLMWatch-Key"),
    db: Session = Depends(get_db),
) -> IngestPrincipal:
    raw = _extract_key(authorization, x_llmwatch_key)
    if not raw or not raw.startswith("lw_"):
        raise APIError(401, "invalid_api_key", "A valid project API key is required")
    key = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_api_key(raw)))
    if key is None or key.revoked_at is not None:
        raise APIError(401, "invalid_api_key", "API key is invalid or revoked")
    project = db.get(Project, key.project_id)
    workspace = db.get(Workspace, key.workspace_id)
    if project is None or workspace is None:
        raise APIError(401, "invalid_api_key", "API key is not bound to an active project")
    now = utcnow()
    if key.last_used_at is None or (now - _aware(key.last_used_at)) > timedelta(minutes=1):
        key.last_used_at = now
        db.commit()
    return IngestPrincipal(workspace=workspace, project=project, api_key=key)


def _aware(dt):
    from .db import as_utc

    return as_utc(dt)


# ---------------------------------------------------------------- JWT users
@lru_cache
def _jwks_client(url: str):
    return jwt.PyJWKClient(url, cache_keys=True)


def decode_user_token(token: str) -> dict:
    settings = get_settings()
    try:
        header = jwt.get_unverified_header(token)
        alg = header.get("alg", "HS256")
        if alg == "HS256":
            return jwt.decode(token, settings.supabase_jwt_secret, algorithms=["HS256"], audience=settings.supabase_jwt_audience)
        if not settings.supabase_url:
            raise APIError(401, "invalid_token", "Asymmetric JWT received but SUPABASE_URL is not configured")
        signing_key = _jwks_client(f"{settings.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json").get_signing_key_from_jwt(token)
        return jwt.decode(token, signing_key.key, algorithms=["RS256", "ES256"], audience=settings.supabase_jwt_audience)
    except APIError:
        raise
    except jwt.ExpiredSignatureError:
        raise APIError(401, "token_expired", "Session expired; please sign in again")
    except Exception:
        raise APIError(401, "invalid_token", "Invalid authentication token")


def issue_demo_token(user_id: uuid.UUID = DEMO_USER_ID, email: str = "demo@llmwatch.local", hours: int = 12) -> str:
    """Only used when DEMO_MODE=true. Mirrors the claims Supabase puts in access tokens."""
    now = utcnow()
    payload = {
        "sub": str(user_id),
        "email": email,
        "aud": get_settings().supabase_jwt_audience,
        "role": "authenticated",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=hours)).timestamp()),
        "app_metadata": {"provider": "llmwatch-demo"},
    }
    return jwt.encode(payload, get_settings().supabase_jwt_secret, algorithm="HS256")


@dataclass
class UserContext:
    user: Profile
    workspace: Workspace
    role: str
    ip: str | None = None

    def require(self, role: str) -> None:
        if ROLE_RANK[self.role] < ROLE_RANK[role]:
            raise APIError(403, "forbidden", f"This action requires the '{role}' role or higher")


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "workspace"


def _ensure_profile_and_workspace(db: Session, claims: dict) -> Profile:
    user_id = uuid.UUID(claims["sub"])
    profile = db.get(Profile, user_id)
    if profile is None:
        profile = Profile(id=user_id, email=claims.get("email"), display_name=(claims.get("email") or "user").split("@")[0])
        db.add(profile)
        db.flush()
    has_ws = db.scalar(select(WorkspaceMember.id).where(WorkspaceMember.user_id == user_id).limit(1))
    if not has_ws:
        ws = Workspace(name=f"{profile.display_name}'s workspace", slug=f"{_slugify(profile.display_name or 'ws')}-{secrets.token_hex(3)}")
        db.add(ws)
        db.flush()
        db.add(WorkspaceMember(workspace_id=ws.id, user_id=user_id, role="owner"))
        db.add(Project(workspace_id=ws.id, name="Default project", slug="default"))
    db.commit()
    return profile


def get_user_context(
    request: Request,
    authorization: str | None = Header(default=None),
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
    db: Session = Depends(get_db),
) -> UserContext:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise APIError(401, "unauthorized", "Missing bearer token")
    token = authorization[7:].strip()
    if token.startswith("lw_"):
        raise APIError(401, "unauthorized", "Ingestion API keys cannot access dashboard endpoints")
    claims = decode_user_token(token)
    if "sub" not in claims:
        raise APIError(401, "invalid_token", "Token has no subject")
    profile = _ensure_profile_and_workspace(db, claims)

    q = select(WorkspaceMember).where(WorkspaceMember.user_id == profile.id)
    if x_workspace_id:
        try:
            q = q.where(WorkspaceMember.workspace_id == uuid.UUID(x_workspace_id))
        except ValueError:
            raise APIError(400, "bad_workspace", "X-Workspace-Id must be a UUID")
    membership = db.scalar(q.order_by(WorkspaceMember.created_at))
    if membership is None:
        # Do not reveal whether the workspace exists.
        raise APIError(404, "not_found", "Workspace not found")
    ws = db.get(Workspace, membership.workspace_id)
    ip = request.client.host if request.client else None
    return UserContext(user=profile, workspace=ws, role=membership.role, ip=ip)


def require_role(role: str):
    def _dep(ctx: UserContext = Depends(get_user_context)) -> UserContext:
        ctx.require(role)
        return ctx

    return _dep
