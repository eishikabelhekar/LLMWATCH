"""Background worker: rollups, anomaly detection, alert evaluation, recommendations and retention.

Run standalone:  python -m app.worker            (loops every WORKER_INTERVAL_SECONDS)
                 python -m app.worker --once
Or inline in the API process with RUN_INLINE_WORKER=true.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import time

from .config import get_settings
from .db import SessionLocal, create_all
from .services import recommendations
from .services.alerts import evaluate_rules
from .services.anomalies import detect
from .services.rollup import all_workspaces, enforce_retention, rollup_days

log = logging.getLogger("llmwatch.worker")


def run_once() -> dict:
    if get_settings().demo_mode:
        try:
            from .bootstrap import seed_demo_if_needed

            seed_demo_if_needed()  # re-generates synthetic data once it is >24 h old
        except Exception:
            log.exception("demo refresh failed")
    db = SessionLocal()
    stats = {"workspaces": 0, "anomalies": 0, "alerts": 0, "purged": 0}
    try:
        for ws in all_workspaces(db):
            stats["workspaces"] += 1
            try:
                rollup_days(db, ws.id, days=2)
                stats["anomalies"] += len(detect(db, ws.id, eval_days=2))
                stats["alerts"] += len(evaluate_rules(db, ws.id))
                recommendations.refresh(db, ws.id)
                if not ws.is_demo:
                    stats["purged"] += enforce_retention(db, ws)
            except Exception:
                db.rollback()
                log.exception("worker failed for workspace %s", ws.id)
    finally:
        db.close()
    log.info("worker pass: %s", stats)
    return stats


async def run_forever() -> None:
    interval = get_settings().worker_interval_seconds
    while True:
        await asyncio.to_thread(run_once)
        await asyncio.sleep(interval)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()
    create_all()
    if args.once:
        run_once()
    else:
        while True:
            run_once()
            time.sleep(get_settings().worker_interval_seconds)
