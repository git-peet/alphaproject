"""Owner-scoped conversation import helpers.

The exported document contains user text, so every rejection is translated into
one fixed message. A pydantic validation error renders the offending input,
which could be the transcript, and must never reach a response body or a log.
"""

import json
import uuid

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from app.models import (
    Conversation,
    ConversationImportDocument,
    ImportOutcome,
    TriageRevision,
    get_datetime_utc,
)

# Matches MAX_EXPORT_BYTES: only documents this application produced can be
# imported, so a larger body is not a valid export.
MAX_IMPORT_BYTES = 64 * 1024

INVALID_IMPORT_DOCUMENT = "Invalid import document"
TOO_LARGE_IMPORT_DOCUMENT = "This import document is too large"
CONVERSATION_ID_UNAVAILABLE = (
    "This conversation id is already used by another account"
)


class ImportConflictError(Exception):
    """The document's conversation id belongs to another account."""


def parse_conversation_import(raw: bytes) -> ConversationImportDocument:
    """Decode and validate one exported document.

    Raises ``ValueError`` carrying a fixed message; the document content is
    never part of it.
    """
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError(INVALID_IMPORT_DOCUMENT) from None
    try:
        return ConversationImportDocument.model_validate(payload)
    except ValidationError:
        raise ValueError(INVALID_IMPORT_DOCUMENT) from None


def _conversation_from_document(
    *, document: ConversationImportDocument, owner_id: uuid.UUID
) -> Conversation:
    now = get_datetime_utc()
    imported = document.conversation
    triage = document.triage
    return Conversation(
        id=imported.id,
        title=imported.title,
        transcript=imported.transcript,
        owner_id=owner_id,
        created_at=imported.created_at or now,
        updated_at=imported.updated_at or now,
        archived_at=None,
        triage_summary=triage.summary if triage else None,
        triage_intent=triage.intent if triage else None,
        triage_sentiment=triage.sentiment.value if triage else None,
        triage_next_action=triage.next_action if triage else None,
        triage_at=triage.triage_at if triage else None,
        triage_feedback=None,
        triage_feedback_at=None,
    )


def _resolve_existing(
    *, session: Session, owner_id: uuid.UUID, conversation_id: uuid.UUID
) -> Conversation | None:
    existing = session.get(Conversation, conversation_id)
    if existing is None:
        return None
    if existing.owner_id != owner_id:
        raise ImportConflictError
    return existing


def apply_import_document(
    *,
    session: Session,
    owner_id: uuid.UUID,
    document: ConversationImportDocument,
) -> tuple[ImportOutcome, Conversation]:
    """Create the imported conversation, or return the caller's existing one.

    Import never overwrites: a repeat import reports ``exists`` and leaves the
    stored row untouched. An id owned by another account is refused.
    """
    conversation_id = document.conversation.id
    existing = _resolve_existing(
        session=session, owner_id=owner_id, conversation_id=conversation_id
    )
    if existing is not None:
        return ImportOutcome.EXISTS, existing

    conversation = _conversation_from_document(
        document=document, owner_id=owner_id
    )
    session.add(conversation)
    triage = document.triage
    if triage is not None:
        # An imported result is the conversation's first revision, so the
        # projection and its current revision always agree.
        session.add(
            TriageRevision(
                conversation_id=conversation.id,
                revision_number=1,
                is_current=True,
                summary=triage.summary,
                intent=triage.intent,
                sentiment=triage.sentiment.value,
                next_action=triage.next_action,
                triaged_at=triage.triage_at,
                feedback=None,
                feedback_at=None,
            )
        )
    try:
        session.commit()
    except IntegrityError:
        # A concurrent import created the same id first.
        session.rollback()
        existing = _resolve_existing(
            session=session, owner_id=owner_id, conversation_id=conversation_id
        )
        if existing is None:
            raise
        return ImportOutcome.EXISTS, existing
    session.refresh(conversation)
    return ImportOutcome.CREATED, conversation
