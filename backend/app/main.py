"""LLMWatch API — FastAPI application."""
from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .db import create_all, get_engine
from .errors import install_error_handlers
from .routers import analytics, monitoring, requests, telemetry, workspace

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

DESCRIPTION = """
**LLMWatch** ingests LLM request telemetry and serves cost, latency, token, reliability and anomaly analytics.

* **Ingestion** (`/api/v1/telemetry*`): authenticate with a project API key — `Authorization: Bearer lw_...`.
  Events are idempotent on `event_id`.
* **Dashboard API** (everything else): authenticate with a Supabase access token — `Authorization: Bearer <jwt>`.
  Optional `X-Workspace-Id` header selects a workspace you belong to.
* Errors use `{"error": {"code", "message", "details", "request_id"}}`.
* Costs are **estimates** from the versioned pricing registry unless `confirmed_cost` is supplied. Missing prices are `null`, never 0.
"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    import os

    if os.getenv("DB_BOOTSTRAP", "false").lower() == "true":
        from . import bootstrap

        await asyncio.to_thread(bootstrap.run)
    elif s.is_sqlite or s.environment != "production":
        create_all()  # Postgres/Supabase production schema is managed by supabase/migrations
    task = None
    if s.run_inline_worker:
        from .worker import run_forever

        task = asyncio.create_task(run_forever())
    yield
    if task:
        task.cancel()


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="LLMWatch API", version="1.0.0", description=DESCRIPTION, lifespan=lifespan,
                  openapi_tags=[{"name": n} for n in ("telemetry", "analytics", "requests", "anomalies", "alerts", "budgets",
                                                      "insights", "projects", "pricing", "workspace", "auth")])
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origin_list, allow_credentials=False,
                       allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
                       allow_headers=["Authorization", "Content-Type", "X-Workspace-Id", "X-LLMWatch-Key", "X-Request-Id"])

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        request.state.request_id = rid[:64]
        response = await call_next(request)
        response.headers["X-Request-Id"] = request.state.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store")
        return response

    install_error_handlers(app)
    for r in (telemetry.router, analytics.router, requests.router, monitoring.router, workspace.router):
        app.include_router(r)

    @app.get("/healthz", tags=["workspace"], summary="Liveness / readiness")
    def health():
        with get_engine().connect() as c:
            c.exec_driver_sql("SELECT 1")
        return {"status": "ok"}

    return app


app = create_app()
