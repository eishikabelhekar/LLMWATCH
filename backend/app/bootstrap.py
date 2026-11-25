"""Startup bootstrap for hosted deployments (Render, Fly, plain Docker).

* Applies supabase/migrations/*.sql in order, once each (tracked in public.llmwatch_migrations).
* On plain Postgres (no Supabase `auth` schema) first applies the local stand-ins in supabase/local-init.
* With DEMO_MODE=true, seeds the synthetic demo workspace if it is missing or its data is stale.

Run explicitly with `python -m app.bootstrap`, or automatically on API start when DB_BOOTSTRAP=true.
Never set SEED_DEMO on a production Supabase project.
"""
from __future__ import annotations

import logging
import os
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select, text

from .config import get_settings
from .db import SessionLocal, as_utc, create_all, get_engine, utcnow

log = logging.getLogger("llmwatch.bootstrap")


def _sql_root() -> Path:
    for cand in (Path(os.getenv("LLMWATCH_SQL_DIR", "")), Path(__file__).resolve().parents[1] / "supabase",
                 Path(__file__).resolve().parents[2] / "supabase"):
        if cand and (cand / "migrations").is_dir():
            return cand
    raise FileNotFoundError("supabase/migrations not found; set LLMWATCH_SQL_DIR")


def _exec_script(conn, sql: str) -> None:
    # Raw DB-API cursor: no bind-parameter parsing, so '%' in SQL (e.g. format('%I')) is left alone.
    cur = conn.connection.cursor()
    try:
        cur.execute(sql)
    finally:
        cur.close()


def migrate() -> list[str]:
    eng = get_engine()
    if eng.dialect.name != "postgresql":
        create_all()
        return ["sqlite:create_all"]
    root = _sql_root()
    applied: list[str] = []
    with eng.begin() as conn:
        conn.execute(text("select pg_advisory_xact_lock(724242)"))  # one bootstrapper at a time
        conn.execute(text("create table if not exists public.llmwatch_migrations (name text primary key, applied_at timestamptz default now())"))
        done = {r[0] for r in conn.execute(text("select name from public.llmwatch_migrations"))}
        if not conn.execute(text("select to_regclass('auth.users')")).scalar():
            for f in sorted((root / "local-init").glob("*.sql")):
                log.info("applying local stand-in %s (no Supabase auth schema found)", f.name)
                _exec_script(conn, f.read_text())
        for f in sorted((root / "migrations").glob("*.sql")):
            if f.name in done:
                continue
            log.info("applying migration %s", f.name)
            _exec_script(conn, f.read_text())
            conn.execute(text("insert into public.llmwatch_migrations(name) values (:n)"), {"n": f.name})
            applied.append(f.name)
    return applied


def demo_is_stale(max_age_hours: int = 24) -> bool:
    from .demo.seed import DEMO_WS_ID
    from .models import LLMRequest

    db = SessionLocal()
    try:
        newest = db.scalar(select(func.max(LLMRequest.timestamp)).where(LLMRequest.workspace_id == DEMO_WS_ID))
        return newest is None or utcnow() - as_utc(newest) > timedelta(hours=max_age_hours)
    finally:
        db.close()


def seed_demo_if_needed(force: bool = False) -> dict | None:
    if not get_settings().demo_mode:
        return None
    if not force and not demo_is_stale():
        return None
    from .demo.seed import seed

    db = SessionLocal()
    try:
        log.info("seeding demo workspace (synthetic data)")
        return seed(db, reset=False)
    finally:
        db.close()


def run() -> None:
    logging.basicConfig(level=logging.INFO)
    log.info("migrations applied: %s", migrate())
    if os.getenv("SEED_DEMO", "false").lower() == "true":
        log.info("demo seed: %s", seed_demo_if_needed())


if __name__ == "__main__":
    run()
