import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

TEST_DB = os.environ.get("TEST_DATABASE_URL", "sqlite://")
os.environ.update({"DATABASE_URL": TEST_DB, "DEMO_MODE": "true", "ENVIRONMENT": "test",
                   "RATE_LIMIT_API_PER_MIN": "100000", "RATE_LIMIT_INGEST_PER_MIN": "100000"})

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db as dbmod  # noqa: E402
from app.config import get_settings  # noqa: E402

get_settings.cache_clear()
dbmod.init_engine(TEST_DB)

from app.main import create_app  # noqa: E402
from app.models import ApiKey, Base, LLMModel, ModelPricing, Profile, Project, Provider, Workspace, WorkspaceMember  # noqa: E402
from app.ratelimit import get_limiter  # noqa: E402
from app.security import generate_api_key, issue_demo_token  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(dbmod.get_engine())
    Base.metadata.create_all(dbmod.get_engine())
    get_limiter().reset()
    from app.services.analytics import clear_frame_cache
    clear_frame_cache()
    yield


@pytest.fixture
def db():
    s = dbmod.SessionLocal()
    yield s
    s.close()


@pytest.fixture
def client():
    with TestClient(create_app()) as c:
        yield c


def make_tenant(db, name="acme", role="owner", email=None):
    uid = uuid.uuid4()
    db.add(Profile(id=uid, email=email or f"{name}@example.com", display_name=name))
    ws = Workspace(name=name, slug=f"{name}-{uid.hex[:6]}")
    db.add(ws)
    db.flush()
    db.add(WorkspaceMember(workspace_id=ws.id, user_id=uid, role=role))
    p = Project(workspace_id=ws.id, name=f"{name} app", slug="app")
    db.add(p)
    db.flush()
    raw, prefix, h = generate_api_key()
    db.add(ApiKey(workspace_id=ws.id, project_id=p.id, name="k", key_prefix=prefix, key_hash=h))
    db.commit()
    return {"user_id": uid, "workspace": ws, "project": p, "key": raw,
            "auth": {"Authorization": f"Bearer {issue_demo_token(uid, email or f'{name}@example.com')}"},
            "ingest": {"Authorization": f"Bearer {raw}"}}


def add_price(db, provider="openai", model="gpt-4o-mini", pin="0.15", pout="0.60", pcache="0.075",
              start=datetime(2024, 1, 1, tzinfo=timezone.utc), end=None, version="v1", rules=None):
    prov = db.query(Provider).filter_by(slug=provider).one_or_none() or Provider(slug=provider, name=provider)
    db.add(prov)
    db.flush()
    m = db.query(LLMModel).filter_by(provider_id=prov.id, slug=model).one_or_none() or LLMModel(provider_id=prov.id, slug=model)
    db.add(m)
    db.flush()
    p = ModelPricing(model_id=m.id, version=version, input_per_mtok=Decimal(pin), output_per_mtok=Decimal(pout),
                     cached_input_per_mtok=Decimal(pcache) if pcache else None, effective_from=start, effective_to=end, rules=rules or {})
    db.add(p)
    db.commit()
    return p


def event(i=0, **kw):
    base = {"event_id": f"evt-{i:08d}", "provider": "openai", "model": "gpt-4o-mini",
            "timestamp": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
            "input_tokens": 1000, "output_tokens": 200, "cached_tokens": 0, "latency_ms": 800.0, "status": "success"}
    base.update(kw)
    return base
