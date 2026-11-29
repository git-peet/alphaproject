from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlmodel import col, func, select

from app.api.deps import SessionDep, get_current_active_superuser
from app.models import (
    AuditAction,
    AuditEvent,
    AuditEventPublic,
    AuditEventsPublic,
    AuditOutcome,
)

MAX_AUDIT_PAGE_SIZE = 100

router = APIRouter(
    prefix="/audit-events",
    tags=["audit-events"],
    dependencies=[Depends(get_current_active_superuser)],
)


def _as_utc(value: datetime | None) -> datetime | None:
    """Read a naive filter timestamp as UTC, matching the stored timestamps."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


@router.get("/", response_model=AuditEventsPublic)
def read_audit_events(
    session: SessionDep,
    action: AuditAction | None = Query(default=None),
    outcome: AuditOutcome | None = Query(default=None),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=MAX_AUDIT_PAGE_SIZE, ge=1, le=MAX_AUDIT_PAGE_SIZE),
) -> Any:
    """
    List content-free consequential-action audit events, newest first.

    Filterable by action, outcome, and a half-open `[since, until)` time range;
    `count` is the filtered total. Admin only. Rows contain only a timestamp,
    actor id, action, target type/id, outcome, and a reason code.
    """
    filters = []
    if action is not None:
        filters.append(col(AuditEvent.action) == action.value)
    if outcome is not None:
        filters.append(col(AuditEvent.outcome) == outcome.value)
    start = _as_utc(since)
    if start is not None:
        filters.append(col(AuditEvent.created_at) >= start)
    end = _as_utc(until)
    if end is not None:
        filters.append(col(AuditEvent.created_at) < end)

    count = session.exec(
        select(func.count()).select_from(AuditEvent).where(*filters)
    ).one()

    statement = (
        select(AuditEvent)
        .where(*filters)
        .order_by(col(AuditEvent.created_at).desc(), col(AuditEvent.id).desc())
        .offset(skip)
        .limit(limit)
    )
    events = session.exec(statement).all()
    return AuditEventsPublic(
        data=[AuditEventPublic.model_validate(event) for event in events],
        count=count,
    )
