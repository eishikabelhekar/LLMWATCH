from __future__ import annotations

from datetime import datetime

from fastapi import Depends, Query

from ..errors import APIError
from ..security import UserContext, get_user_context
from ..services.analytics import Filters, build_filters


def filters_dep(
    start: datetime | None = Query(None, description="ISO-8601 start (inclusive). Defaults to end - days."),
    end: datetime | None = Query(None, description="ISO-8601 end (exclusive). Defaults to now."),
    days: int = Query(7, ge=1, le=365),
    project_id: str | None = Query(None, description="Comma-separated project UUIDs"),
    provider: str | None = Query(None, description="Comma-separated provider slugs"),
    model: str | None = Query(None, description="Comma-separated model names"),
    application: str | None = Query(None, description="Comma-separated application names"),
    status: str | None = Query(None, pattern="^(success|error)$"),
    ctx: UserContext = Depends(get_user_context),
) -> Filters:
    f = build_filters(ctx.workspace.id, start, end, days, project_id, provider, model, application, status)
    if f.end <= f.start:
        raise APIError(422, "invalid_range", "end must be after start")
    if (f.end - f.start).days > 366:
        raise APIError(422, "invalid_range", "maximum range is 366 days")
    return f
