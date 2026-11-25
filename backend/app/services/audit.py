from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import AuditLog
from ..sanitize import sanitize


def audit(db: Session, ctx, action: str, target_type: str | None = None, target_id=None, details: dict | None = None) -> None:
    """Append an audit record. Caller commits."""
    db.add(
        AuditLog(
            workspace_id=ctx.workspace.id if ctx else None,
            actor_id=ctx.user.id if ctx else None,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            details=sanitize(details or {}),
            ip_address=getattr(ctx, "ip", None),
        )
    )
