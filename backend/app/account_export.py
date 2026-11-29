"""Owner-scoped account data bundle.

One versioned JSON document contains everything the authenticated user owns:
profile, items, tags, and conversations with their tags, current triage result,
and triage history. Nothing else is included: no password hash, no credential,
no other account's rows, no audit rows, and no usage rows (``triage_usage``
stores no user or conversation identifier, so usage cannot be attributed).

The document is built through strict models and re-validated before it is
returned, so a malformed bundle cannot leave the API.
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import ConfigDict
from sqlalchemy.orm import selectinload
from sqlmodel import Session, SQLModel, col, select

from app.models import (
    Conversation,
    Item,
    ItemPriority,
    Tag,
    TriageFeedback,
    TriageRevision,
    TriageSentiment,
    User,
    get_datetime_utc,
)

ACCOUNT_EXPORT_FORMAT = "account-export"
ACCOUNT_EXPORT_VERSION = 1

# 4 MiB of UTF-8 JSON: roughly 64 maximal single-conversation exports, and far
# above a realistic lab account.
MAX_ACCOUNT_EXPORT_BYTES = 4 * 1024 * 1024

ACCOUNT_EXPORT_TOO_LARGE = "This account export is too large"


class AccountExportUser(SQLModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    email: str
    full_name: str | None = None
    is_active: bool
    is_superuser: bool
    created_at: datetime | None = None


class AccountExportItem(SQLModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str
    description: str | None = None
    priority: str
    created_at: datetime | None = None


class AccountExportTag(SQLModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    name: str
    created_at: datetime | None = None


class AccountExportTriage(SQLModel):
    model_config = ConfigDict(extra="forbid")

    summary: str
    intent: str
    sentiment: TriageSentiment
    next_action: str
    triaged_at: datetime
    feedback: TriageFeedback | None = None
    feedback_at: datetime | None = None


class AccountExportRevision(SQLModel):
    model_config = ConfigDict(extra="forbid")

    revision_number: int
    is_current: bool
    summary: str
    intent: str
    sentiment: TriageSentiment
    next_action: str
    triaged_at: datetime
    feedback: TriageFeedback | None = None
    feedback_at: datetime | None = None


class AccountExportConversation(SQLModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str
    transcript: str
    created_at: datetime | None = None
    updated_at: datetime | None = None
    archived_at: datetime | None = None
    tags: list[str]
    triage: AccountExportTriage | None = None
    triage_history: list[AccountExportRevision]


class AccountExportDocument(SQLModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["account-export"]
    version: Literal[1]
    exported_at: datetime
    user: AccountExportUser
    items: list[AccountExportItem]
    tags: list[AccountExportTag]
    conversations: list[AccountExportConversation]


def _triage_projection(conversation: Conversation) -> AccountExportTriage | None:
    if (
        conversation.triage_at is None
        or conversation.triage_summary is None
        or conversation.triage_intent is None
        or conversation.triage_sentiment is None
        or conversation.triage_next_action is None
    ):
        return None
    return AccountExportTriage(
        summary=conversation.triage_summary,
        intent=conversation.triage_intent,
        sentiment=TriageSentiment(conversation.triage_sentiment),
        next_action=conversation.triage_next_action,
        triaged_at=conversation.triage_at,
        feedback=(
            TriageFeedback(conversation.triage_feedback)
            if conversation.triage_feedback
            else None
        ),
        feedback_at=conversation.triage_feedback_at,
    )


def _revision(revision: TriageRevision) -> AccountExportRevision:
    return AccountExportRevision(
        revision_number=revision.revision_number,
        is_current=revision.is_current,
        summary=revision.summary,
        intent=revision.intent,
        sentiment=TriageSentiment(revision.sentiment),
        next_action=revision.next_action,
        triaged_at=revision.triaged_at,
        feedback=TriageFeedback(revision.feedback) if revision.feedback else None,
        feedback_at=revision.feedback_at,
    )


def build_account_export(*, session: Session, user: User) -> AccountExportDocument:
    """Build and validate the caller's complete account bundle.

    Every query is keyed by the owner id, so another account's rows cannot be
    pulled in. Archived conversations are included: they are still the user's
    data.
    """
    items = session.exec(
        select(Item)
        .where(Item.owner_id == user.id)
        .order_by(col(Item.created_at), col(Item.id))
    ).all()
    tags = session.exec(
        select(Tag)
        .where(Tag.owner_id == user.id)
        .order_by(col(Tag.name), col(Tag.id))
    ).all()
    conversations = session.exec(
        select(Conversation)
        .options(selectinload(Conversation.tags))
        .where(Conversation.owner_id == user.id)
        .order_by(col(Conversation.created_at), col(Conversation.id))
    ).all()

    revisions: dict[uuid.UUID, list[TriageRevision]] = {}
    conversation_ids = [conversation.id for conversation in conversations]
    if conversation_ids:
        rows = session.exec(
            select(TriageRevision)
            .where(col(TriageRevision.conversation_id).in_(conversation_ids))
            .order_by(
                col(TriageRevision.conversation_id),
                col(TriageRevision.revision_number),
            )
        ).all()
        for row in rows:
            revisions.setdefault(row.conversation_id, []).append(row)

    document = AccountExportDocument(
        format=ACCOUNT_EXPORT_FORMAT,
        version=ACCOUNT_EXPORT_VERSION,
        exported_at=get_datetime_utc(),
        user=AccountExportUser(
            id=user.id,
            email=str(user.email),
            full_name=user.full_name,
            is_active=user.is_active,
            is_superuser=user.is_superuser,
            created_at=user.created_at,
        ),
        items=[
            AccountExportItem(
                id=item.id,
                title=item.title,
                description=item.description,
                priority=ItemPriority(item.priority).value,
                created_at=item.created_at,
            )
            for item in items
        ],
        tags=[
            AccountExportTag(id=tag.id, name=tag.name, created_at=tag.created_at)
            for tag in tags
        ],
        conversations=[
            AccountExportConversation(
                id=conversation.id,
                title=conversation.title,
                transcript=conversation.transcript,
                created_at=conversation.created_at,
                updated_at=conversation.updated_at,
                archived_at=conversation.archived_at,
                tags=sorted(tag.name for tag in conversation.tags),
                triage=_triage_projection(conversation),
                triage_history=[
                    _revision(revision)
                    for revision in reversed(revisions.get(conversation.id, []))
                ],
            )
            for conversation in conversations
        ],
    )
    # Re-validate the generated document: a bundle that does not match the
    # contract must never be returned.
    return AccountExportDocument.model_validate(document.model_dump())


__all__ = [
    "ACCOUNT_EXPORT_FORMAT",
    "ACCOUNT_EXPORT_TOO_LARGE",
    "ACCOUNT_EXPORT_VERSION",
    "MAX_ACCOUNT_EXPORT_BYTES",
    "AccountExportConversation",
    "AccountExportDocument",
    "AccountExportItem",
    "AccountExportRevision",
    "AccountExportTag",
    "AccountExportTriage",
    "AccountExportUser",
    "build_account_export",
]
