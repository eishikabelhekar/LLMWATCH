from datetime import datetime, timedelta, timezone

import jwt

from app.config import get_settings
from app.models import LLMRequest
from tests.conftest import add_price, event, make_tenant


# ----------------------------------------------------------------------------- ingestion
def test_ingest_single_and_cost_estimated(client, db):
    t = make_tenant(db)
    add_price(db)
    r = client.post("/api/v1/telemetry", json=event(1, cached_tokens=400), headers=t["ingest"])
    assert r.status_code == 202 and r.json()["accepted"] == 1
    row = db.query(LLMRequest).one()
    # (600*0.15 + 400*0.075 + 200*0.6)/1e6
    assert float(row.estimated_cost) == (600 * 0.15 + 400 * 0.075 + 200 * 0.6) / 1e6
    assert row.pricing_version_id is not None and row.metadata_["cost_status"] == "estimated"


def test_duplicate_events_do_not_duplicate_costs(client, db):
    t = make_tenant(db)
    add_price(db)
    batch = {"events": [event(1), event(2), event(1)]}
    r1 = client.post("/api/v1/telemetry/batch", json=batch, headers=t["ingest"]).json()
    assert r1 == {"accepted": 2, "duplicates": 1, "rejected": 0, "errors": []}
    r2 = client.post("/api/v1/telemetry/batch", json={"events": [event(1), event(3)]}, headers=t["ingest"]).json()
    assert r2["accepted"] == 1 and r2["duplicates"] == 1
    assert db.query(LLMRequest).count() == 3


def test_unknown_pricing_is_null(client, db):
    t = make_tenant(db)
    client.post("/api/v1/telemetry", json=event(1, provider="newco", model="nova"), headers=t["ingest"])
    row = db.query(LLMRequest).one()
    assert row.estimated_cost is None and row.metadata_["cost_status"] == "unknown"


def test_ingest_validation_and_auth(client, db):
    t = make_tenant(db)
    assert client.post("/api/v1/telemetry", json=event(1), headers={"Authorization": "Bearer lw_live_nope"}).status_code == 401
    assert client.post("/api/v1/telemetry", json=event(1)).status_code == 401
    r = client.post("/api/v1/telemetry", json=event(1, cached_tokens=5000), headers=t["ingest"])
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    future = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    r = client.post("/api/v1/telemetry", json=event(2, timestamp=future), headers=t["ingest"]).json()
    assert r["rejected"] == 1 and r["accepted"] == 0
    r = client.post("/api/v1/telemetry", json=event(3, timestamp="2026-01-01T00:00:00"), headers=t["ingest"])
    assert r.status_code == 422  # naive timestamps rejected
    big = {"events": [event(i) for i in range(501)]}
    assert client.post("/api/v1/telemetry/batch", json=big, headers=t["ingest"]).status_code == 413


def test_metadata_redacted_and_prompts_not_stored_by_default(client, db):
    t = make_tenant(db)
    ev = event(1, metadata={"api_key": "x", "user": "alice@example.com", "note": "sk-proj-ABCDEFGHIJKLMNOPQRSTUVWX"}, prompt="my secret prompt")
    client.post("/api/v1/telemetry", json=ev, headers=t["ingest"])
    meta = db.query(LLMRequest).one().metadata_
    assert meta["api_key"] == "[REDACTED]" and meta["user"] == "[REDACTED_EMAIL]" and "sk-proj" not in meta["note"]
    assert "content" not in meta and "my secret prompt" not in str(meta) and len(meta["prompt_hash"]) == 32


def test_revoked_key_rejected(client, db):
    t = make_tenant(db)
    keys = client.get(f"/api/v1/projects/{t['project'].id}/keys", headers=t["auth"]).json()
    client.delete(f"/api/v1/projects/{t['project'].id}/keys/{keys[0]['id']}", headers=t["auth"])
    assert client.post("/api/v1/telemetry", json=event(1), headers=t["ingest"]).status_code == 401


def test_created_api_key_is_returned_once_and_hashed(client, db):
    t = make_tenant(db)
    r = client.post(f"/api/v1/projects/{t['project'].id}/keys", json={"name": "ci"}, headers=t["auth"]).json()
    assert r["key"].startswith("lw_live_")
    from app.models import ApiKey
    stored = db.query(ApiKey).filter_by(name="ci").one()
    assert stored.key_hash != r["key"] and r["key"] not in stored.key_hash
    listed = client.get(f"/api/v1/projects/{t['project'].id}/keys", headers=t["auth"]).json()
    assert all("key" not in k for k in listed)
    assert client.post("/api/v1/telemetry", json=event(9), headers={"Authorization": f"Bearer {r['key']}"}).status_code == 202


# ----------------------------------------------------------------------------- auth & isolation
def test_dashboard_requires_valid_token(client, db):
    t = make_tenant(db)
    assert client.get("/api/v1/analytics/overview").status_code == 401
    assert client.get("/api/v1/analytics/overview", headers=t["ingest"]).status_code == 401  # ingest keys can't read
    s = get_settings()
    expired = jwt.encode({"sub": str(t["user_id"]), "aud": s.supabase_jwt_audience, "exp": 1}, s.supabase_jwt_secret, algorithm="HS256")
    r = client.get("/api/v1/me", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "token_expired"
    forged = jwt.encode({"sub": str(t["user_id"]), "aud": s.supabase_jwt_audience}, "wrong-secret", algorithm="HS256")
    assert client.get("/api/v1/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_workspace_isolation(client, db):
    a, b = make_tenant(db, "alpha"), make_tenant(db, "beta")
    client.post("/api/v1/telemetry", json=event(1), headers=a["ingest"])
    client.post("/api/v1/telemetry/batch", json={"events": [event(i, model="gpt-4o") for i in range(1, 4)]}, headers=b["ingest"])
    oa = client.get("/api/v1/analytics/overview?days=1", headers=a["auth"]).json()
    ob = client.get("/api/v1/analytics/overview?days=1", headers=b["auth"]).json()
    assert oa["kpis"]["total_requests"] == 1 and ob["kpis"]["total_requests"] == 3
    # same event_id in different workspaces is not a duplicate
    assert db.query(LLMRequest).count() == 4
    b_req = client.get("/api/v1/requests?days=1", headers=b["auth"]).json()["items"][0]["id"]
    assert client.get(f"/api/v1/requests/{b_req}", headers=a["auth"]).status_code == 404
    assert client.get("/api/v1/me", headers={**a["auth"], "X-Workspace-Id": str(b["workspace"].id)}).status_code == 404
    assert client.get(f"/api/v1/projects/{b['project'].id}/keys", headers=a["auth"]).status_code == 404


def test_rbac_viewer_is_read_only(client, db):
    v = make_tenant(db, "viewer", role="viewer")
    assert client.get("/api/v1/projects", headers=v["auth"]).status_code == 200
    r = client.post("/api/v1/projects", json={"name": "x"}, headers=v["auth"])
    assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    assert client.post("/api/v1/budgets", json={"name": "b", "period": "daily", "amount": 5}, headers=v["auth"]).status_code == 403
    m = make_tenant(db, "member", role="member")
    assert client.post(f"/api/v1/projects/{m['project'].id}/keys", json={"name": "k"}, headers=m["auth"]).status_code == 403


def test_pricing_registry_edit_requires_pricing_admin(client, db):
    t = make_tenant(db)
    body = {"provider": "openai", "model": "gpt-x", "version": "v1", "input_per_mtok": "1", "output_per_mtok": "2",
            "effective_from": "2026-01-01T00:00:00Z"}
    assert client.post("/api/v1/pricing", json=body, headers=t["auth"]).status_code == 403


def test_new_user_gets_personal_workspace(client):
    from app.security import issue_demo_token
    import uuid
    tok = issue_demo_token(uuid.uuid4(), "new@example.com")
    me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {tok}"}).json()
    assert me["role"] == "owner" and len(me["workspaces"]) == 1


# ----------------------------------------------------------------------------- analytics & filters
def test_model_and_provider_filtering(client, db):
    t = make_tenant(db)
    add_price(db)
    add_price(db, provider="anthropic", model="claude-haiku-3.5", pin="0.8", pout="4", pcache=None)
    evs = [event(i, latency_ms=100.0 + i) for i in range(10)] + \
          [event(100 + i, provider="anthropic", model="claude-haiku-3.5", latency_ms=2000.0, status="error" if i < 2 else "success",
                 error_type="rate_limit" if i < 2 else None) for i in range(5)]
    client.post("/api/v1/telemetry/batch", json={"events": evs}, headers=t["ingest"])
    all_ = client.get("/api/v1/analytics/overview?days=1", headers=t["auth"]).json()["kpis"]
    only = client.get("/api/v1/analytics/overview?days=1&model=claude-haiku-3.5", headers=t["auth"]).json()["kpis"]
    prov = client.get("/api/v1/analytics/overview?days=1&provider=openai", headers=t["auth"]).json()["kpis"]
    assert (all_["total_requests"], only["total_requests"], prov["total_requests"]) == (15, 5, 10)
    assert only["error_rate"] == 0.4 and prov["error_rate"] == 0
    models = client.get("/api/v1/analytics/models?days=1", headers=t["auth"]).json()["models"]
    assert {m["model"] for m in models} == {"gpt-4o-mini", "claude-haiku-3.5"}
    reqs = client.get("/api/v1/requests?days=1&model=claude-haiku-3.5&status=error", headers=t["auth"]).json()
    assert reqs["total"] == 2
    lat = client.get("/api/v1/analytics/latency?days=1&provider=openai", headers=t["auth"]).json()
    assert lat["summary"]["p50_ms"] == 104.5


def test_requests_pagination_sorting_and_csv(client, db):
    t = make_tenant(db)
    client.post("/api/v1/telemetry/batch", json={"events": [event(i, latency_ms=float(i * 10 + 1), application="=HYPERLINK(1)") for i in range(25)]}, headers=t["ingest"])
    p = client.get("/api/v1/requests?days=1&page=2&page_size=10&sort=latency_ms&order=desc", headers=t["auth"]).json()
    assert p["total"] == 25 and p["pages"] == 3 and p["items"][0]["latency_ms"] == 141.0
    assert client.get("/api/v1/requests?days=1&sort=DROP", headers=t["auth"]).status_code == 422
    csv = client.get("/api/v1/requests/export.csv?days=1", headers=t["auth"]).text
    assert csv.count("\n") == 26 and "'=HYPERLINK" in csv


def test_structured_errors_and_rate_limit(client, db, monkeypatch):
    t = make_tenant(db)
    r = client.get("/api/v1/requests/not-a-uuid", headers=t["auth"])
    assert r.status_code == 422 and set(r.json()["error"]) == {"code", "message", "details", "request_id"}
    monkeypatch.setattr(get_settings(), "rate_limit_api_per_min", 3)
    from app.ratelimit import get_limiter
    get_limiter().reset()
    codes = [client.get("/api/v1/projects", headers=t["auth"]).status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[-1] == 429
    assert client.get("/openapi.json").json()["info"]["title"] == "LLMWatch API"
