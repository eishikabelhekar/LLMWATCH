"""Telemetry ingestion: validation, redaction, cost estimation and idempotent insert."""
from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import utcnow
from ..models import LLMRequest
from ..sanitize import redact_string, sanitize_metadata
from ..schemas import IngestResult, TelemetryEvent
from ..security import IngestPrincipal
from .pricing import PricingRegistry


def _insert_ignore(db: Session, rows: list[dict]) -> int:
    """INSERT ... ON CONFLICT (workspace_id, event_id) DO NOTHING. Returns inserted row count."""
    if not rows:
        return 0
    dialect = db.get_bind().dialect.name
    table = LLMRequest.__table__
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:  # pragma: no cover
        raise RuntimeError(f"unsupported dialect {dialect}")
    stmt = insert(table).values(rows).on_conflict_do_nothing(index_elements=["workspace_id", "event_id"])
    res = db.execute(stmt.returning(table.c.id))
    return len(res.fetchall())


def ingest_events(db: Session, principal: IngestPrincipal, events: list[TelemetryEvent]) -> IngestResult:
    settings = get_settings()
    ws, project = principal.workspace, principal.project
    now = utcnow()
    oldest = now - timedelta(days=ws.retention_days)
    newest = now + timedelta(seconds=settings.max_future_skew_seconds)
    registry = PricingRegistry(db)

    rows: list[dict] = []
    errors: list[dict] = []
    seen: set[str] = set()
    in_batch_dupes = 0
    for i, ev in enumerate(events):
        if ev.event_id in seen:
            in_batch_dupes += 1
            continue
        seen.add(ev.event_id)
        if ev.timestamp > newest:
            errors.append({"index": i, "event_id": ev.event_id, "error": "timestamp is in the future"})
            continue
        if ev.timestamp < oldest:
            errors.append({"index": i, "event_id": ev.event_id, "error": "timestamp is older than the retention window"})
            continue
        est, pricing_id = registry.estimate(ev.provider, ev.model, ev.timestamp, ev.input_tokens, ev.output_tokens, ev.cached_tokens)
        meta = sanitize_metadata(ev.metadata, settings.max_metadata_bytes)
        if ws.store_prompts and (ev.prompt or ev.response):
            meta["content"] = {
                "prompt": redact_string(ev.prompt or "")[:4000] if ev.prompt else None,
                "response": redact_string(ev.response or "")[:4000] if ev.response else None,
            }
        elif ev.prompt and "prompt_hash" not in meta:
            # Keep only a fingerprint so repeated prompts can be detected for caching analysis.
            meta["prompt_hash"] = hashlib.sha256(ev.prompt.strip().encode()).hexdigest()[:32]
        meta["cost_status"] = "confirmed" if ev.confirmed_cost is not None else ("estimated" if est is not None else "unknown")
        rows.append({
            "id": uuid.uuid4(), "event_id": ev.event_id, "request_id": ev.request_id, "trace_id": ev.trace_id,
            "workspace_id": ws.id, "project_id": project.id, "provider": ev.provider, "model": ev.model,
            "application": ev.application, "endpoint": ev.endpoint, "timestamp": ev.timestamp,
            "input_tokens": ev.input_tokens, "output_tokens": ev.output_tokens, "cached_tokens": ev.cached_tokens,
            "latency_ms": ev.latency_ms, "time_to_first_token_ms": ev.time_to_first_token_ms,
            "is_streaming": ev.is_streaming, "estimated_cost": est, "confirmed_cost": ev.confirmed_cost,
            "pricing_version_id": pricing_id, "status": ev.status, "http_status": ev.http_status,
            "error_type": (ev.error_type or ("unknown" if ev.status == "error" else None)),
            "metadata": meta, "created_at": now,
        })

    # Drop events already stored (cheap pre-check), then rely on the unique constraint for races.
    if rows:
        existing = set(db.scalars(select(LLMRequest.event_id).where(
            LLMRequest.workspace_id == ws.id, LLMRequest.event_id.in_([r["event_id"] for r in rows]))))
        fresh = [r for r in rows if r["event_id"] not in existing]
    else:
        existing, fresh = set(), []
    inserted = 0
    for start in range(0, len(fresh), 200):
        inserted += _insert_ignore(db, fresh[start:start + 200])
    db.commit()
    duplicates = in_batch_dupes + len(existing) + (len(fresh) - inserted)
    return IngestResult(accepted=inserted, duplicates=duplicates, rejected=len(errors), errors=errors)
