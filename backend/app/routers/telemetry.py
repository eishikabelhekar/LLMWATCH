from __future__ import annotations

import time

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal, get_db
from ..errors import ERROR_SCHEMA, APIError
from ..ratelimit import rate_limit
from ..schemas import IngestResult, TelemetryBatch, TelemetryEvent
from ..security import IngestPrincipal, require_ingest_key
from ..services.alerts import evaluate_rules
from ..services.ingest import ingest_events

router = APIRouter(prefix="/api/v1/telemetry", tags=["telemetry"], responses={401: ERROR_SCHEMA, 422: ERROR_SCHEMA, 429: ERROR_SCHEMA})

_last_eval: dict[str, float] = {}


def _maybe_evaluate(workspace_id) -> None:
    """Throttled near-real-time alert evaluation after ingestion (at most once a minute per workspace)."""
    key = str(workspace_id)
    now = time.monotonic()
    if now - _last_eval.get(key, 0) < 60:
        return
    _last_eval[key] = now
    db = SessionLocal()
    try:
        evaluate_rules(db, workspace_id)
    finally:
        db.close()


@router.post("", response_model=IngestResult, status_code=202, summary="Ingest one telemetry event",
             dependencies=[Depends(rate_limit("ingest"))])
def ingest_one(event: TelemetryEvent, bg: BackgroundTasks, principal: IngestPrincipal = Depends(require_ingest_key),
               db: Session = Depends(get_db)):
    """Authenticate with the project API key (`Authorization: Bearer lw_...`). Re-sending the same
    `event_id` is safe: duplicates are counted and ignored."""
    res = ingest_events(db, principal, [event])
    bg.add_task(_maybe_evaluate, principal.workspace.id)
    return res


@router.post("/batch", response_model=IngestResult, status_code=202, summary="Ingest a batch of telemetry events",
             dependencies=[Depends(rate_limit("ingest"))])
def ingest_batch(batch: TelemetryBatch, bg: BackgroundTasks, principal: IngestPrincipal = Depends(require_ingest_key),
                 db: Session = Depends(get_db)):
    if len(batch.events) > get_settings().max_batch_size:
        raise APIError(413, "batch_too_large", f"At most {get_settings().max_batch_size} events per batch")
    res = ingest_events(db, principal, batch.events)
    bg.add_task(_maybe_evaluate, principal.workspace.id)
    return res
