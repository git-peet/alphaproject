"""Append-only triage revision helpers.

A revision stores result metadata only: no transcript, prompt, or model output
ever reaches it. ``Conversation.triage_*`` stays a projection of the current
revision, so the projection and the current revision are always written in the
same transaction.
"""

import uuid
from datetime import datetime

from sqlmodel import Session, col, func, select

from app.models import (
    Conversation,
    ConversationTriage,
    TriageRevision,
    get_datetime_utc,
)


def current_revision(
    *, session: Session, conversation_id: uuid.UUID
) -> TriageRevision | None:
    return session.exec(
        select(TriageRevision).where(
            TriageRevision.conversation_id == conversation_id,
            col(TriageRevision.is_current).is_(True),
        )
    ).first()


def _next_revision_number(
    *, session: Session, conversation_id: uuid.UUID
) -> int:
    highest = session.exec(
        select(func.max(TriageRevision.revision_number)).where(
            TriageRevision.conversation_id == conversation_id
        )
    ).one()
    return (highest or 0) + 1


def list_revisions(
    *, session: Session, conversation_id: uuid.UUID
) -> list[TriageRevision]:
    """Return the conversation's revisions newest first."""
    return list(
        session.exec(
            select(TriageRevision)
            .where(TriageRevision.conversation_id == conversation_id)
            .order_by(col(TriageRevision.revision_number).desc())
        ).all()
    )


def record_triage_revision(
    *,
    session: Session,
    conversation: Conversation,
    result: ConversationTriage,
    triaged_at: datetime | None = None,
    provider: str | None = None,
    model: str | None = None,
) -> TriageRevision:
    """Append the next revision and make it current.

    The previous current revision keeps its own feedback; only the current flag
    moves. The caller commits together with the projection update. Provider and
    model are optional triage-run metadata: NULL means unknown.
    """
    revision_at = triaged_at or get_datetime_utc()
    previous = current_revision(
        session=session, conversation_id=conversation.id
    )
    if previous is not None:
        previous.is_current = False
        session.add(previous)

    revision = TriageRevision(
        conversation_id=conversation.id,
        revision_number=_next_revision_number(
            session=session, conversation_id=conversation.id
        ),
        is_current=True,
        summary=result.summary,
        intent=result.intent,
        sentiment=result.sentiment.value,
        next_action=result.next_action,
        provider=provider,
        model=model,
        triaged_at=revision_at,
        feedback=None,
        feedback_at=None,
    )
    session.add(revision)
    return revision


def backfill_current_revision(
    *, session: Session, conversation: Conversation
) -> TriageRevision | None:
    """Create a current revision from a projection that has none.

    Only used defensively: a conversation triaged before this feature, or
    imported before its revision was written, still has a rateable result.
    Returns ``None`` when the projection is incomplete.
    """
    if (
        conversation.triage_at is None
        or conversation.triage_summary is None
        or conversation.triage_intent is None
        or conversation.triage_sentiment is None
        or conversation.triage_next_action is None
    ):
        return None
    revision = TriageRevision(
        conversation_id=conversation.id,
        revision_number=_next_revision_number(
            session=session, conversation_id=conversation.id
        ),
        is_current=True,
        summary=conversation.triage_summary,
        intent=conversation.triage_intent,
        sentiment=conversation.triage_sentiment,
        next_action=conversation.triage_next_action,
        triaged_at=conversation.triage_at,
        feedback=conversation.triage_feedback,
        feedback_at=conversation.triage_feedback_at,
    )
    session.add(revision)
    return revision


def apply_revision_feedback(
    *,
    session: Session,
    revision: TriageRevision,
    feedback: str | None,
    feedback_at: datetime | None,
) -> None:
    """Write a rating onto the revision that produced the result."""
    revision.feedback = feedback
    revision.feedback_at = feedback_at
    session.add(revision)
