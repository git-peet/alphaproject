from typing import Any

from fastapi import APIRouter
from sqlmodel import col, func, select

from app.api.deps import CurrentUser, SessionDep
from app.models import (
    Conversation,
    DashboardSummary,
    Item,
    Tag,
    TriageRevision,
)

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary", response_model=DashboardSummary)
def read_dashboard_summary(
    session: SessionDep, current_user: CurrentUser
) -> Any:
    """
    Read the current user's product counts.

    Counts only, always scoped to the authenticated owner: items, conversations
    (with the active/archived split), tags, triage revisions, and the revisions
    that carry a rating. Revisions and ratings are counted through a join to the
    caller's conversations because a revision has no user column, so another
    account's data can never be included. The endpoint writes nothing and its
    payload contains no strings, so no content can leak.
    """
    items_total = session.exec(
        select(func.count())
        .select_from(Item)
        .where(Item.owner_id == current_user.id)
    ).one()
    conversations_total = session.exec(
        select(func.count())
        .select_from(Conversation)
        .where(Conversation.owner_id == current_user.id)
    ).one()
    conversations_active = session.exec(
        select(func.count())
        .select_from(Conversation)
        .where(
            Conversation.owner_id == current_user.id,
            col(Conversation.archived_at).is_(None),
        )
    ).one()
    conversations_archived = session.exec(
        select(func.count())
        .select_from(Conversation)
        .where(
            Conversation.owner_id == current_user.id,
            col(Conversation.archived_at).is_not(None),
        )
    ).one()
    tags_total = session.exec(
        select(func.count())
        .select_from(Tag)
        .where(Tag.owner_id == current_user.id)
    ).one()

    owned_conversations = select(Conversation.id).where(
        Conversation.owner_id == current_user.id
    )
    triage_revisions_total = session.exec(
        select(func.count())
        .select_from(TriageRevision)
        .where(col(TriageRevision.conversation_id).in_(owned_conversations))
    ).one()
    feedback_given_total = session.exec(
        select(func.count())
        .select_from(TriageRevision)
        .where(
            col(TriageRevision.conversation_id).in_(owned_conversations),
            col(TriageRevision.feedback).is_not(None),
        )
    ).one()

    return DashboardSummary(
        items_total=int(items_total or 0),
        conversations_total=int(conversations_total or 0),
        conversations_active=int(conversations_active or 0),
        conversations_archived=int(conversations_archived or 0),
        tags_total=int(tags_total or 0),
        triage_revisions_total=int(triage_revisions_total or 0),
        feedback_given_total=int(feedback_given_total or 0),
    )
