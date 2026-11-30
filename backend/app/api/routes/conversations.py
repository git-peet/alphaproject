import json
import logging
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import exists
from sqlalchemy.orm import selectinload
from sqlmodel import col, func, select

from app.api.deps import CurrentUser, SessionDep
from app.audit import (
    REASON_CONFLICT,
    REASON_DUPLICATE,
    REASON_INVALID_DOCUMENT,
    REASON_NO_TRIAGE_RESULT,
    REASON_PROVIDER_ERROR,
    REASON_TIMEOUT,
    REASON_TOO_LARGE,
    record_audit_event,
)
from app.conversation_import import (
    CONVERSATION_ID_UNAVAILABLE,
    MAX_IMPORT_BYTES,
    TOO_LARGE_IMPORT_DOCUMENT,
    ImportConflictError,
    apply_import_document,
    parse_conversation_import,
)
from app.models import (
    CONVERSATION_TRANSCRIPT_MAX_LENGTH,
    AuditAction,
    AuditOutcome,
    AuditTargetType,
    Conversation,
    ConversationCreate,
    ConversationImportResult,
    ConversationPublic,
    ConversationsPublic,
    ConversationSummary,
    ConversationTagLink,
    ConversationTagsPublic,
    ConversationTagsUpdate,
    ConversationTriageFeedbackPublic,
    ConversationTriageHistoryPublic,
    ConversationTriagePublic,
    ConversationUpdate,
    ImportOutcome,
    Message,
    Tag,
    TagPublic,
    TriageFeedbackUpdate,
    TriageRevision,
    TriageRevisionPublic,
    TriageUsage,
    get_datetime_utc,
)
from app.tags import (
    delete_orphaned_tags,
    normalize_tag_names,
    replace_conversation_tags,
)
from app.triage import (
    TriageClientDep,
    TriageRun,
    TriageTimeoutError,
    run_triage,
)
from app.triage_history import (
    apply_revision_feedback,
    backfill_current_revision,
    current_revision,
    list_revisions,
    record_triage_revision,
)

logger = logging.getLogger(__name__)

MAX_CONVERSATION_PAGE_SIZE = 100
CONVERSATION_SEARCH_MAX_LENGTH = 100

EXPORT_FORMAT = "conversation-export"
EXPORT_VERSION = 1
MAX_EXPORT_BYTES = 64 * 1024

router = APIRouter(prefix="/conversations", tags=["conversations"])


def _record_triage_usage(session: SessionDep, run: TriageRun) -> None:
    """Record content-free usage metadata without ever blocking triage.

    Only provider/model identifiers, the outcome, the attempt count, local
    latency, and optional token counts are stored. No conversation, user, or
    content identifier is included.
    """
    try:
        session.add(
            TriageUsage(
                provider=run.provider,
                model=run.model,
                outcome=run.outcome,
                attempts=run.attempts,
                latency_ms=run.latency_ms,
                input_tokens=run.input_tokens,
                output_tokens=run.output_tokens,
            )
        )
        session.commit()
    except Exception:  # noqa: BLE001 - accounting must never break triage
        session.rollback()
        logger.warning("Could not record triage usage metadata")


def _validate_transcript_length(transcript: str | None) -> None:
    """Reject oversized transcripts without echoing their contents.

    The schema deliberately has no max_length so FastAPI's validation handler
    cannot return the submitted text in the 422 body.
    """
    if transcript is None:
        return
    if len(transcript) > CONVERSATION_TRANSCRIPT_MAX_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=(
                "Transcript exceeds the maximum length of "
                f"{CONVERSATION_TRANSCRIPT_MAX_LENGTH} characters"
            ),
        )


def _get_owned_conversation(
    *, session: SessionDep, current_user: CurrentUser, id: uuid.UUID
) -> Conversation:
    """Return the conversation only if the caller owns it.

    Conversations are private: superuser status does not grant cross-user access.
    """
    conversation = session.get(Conversation, id)
    if not conversation:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conversation.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not enough permissions")
    return conversation


def _sorted_tags(tags: Any) -> list[TagPublic]:
    """Return tag projections sorted by name."""
    return sorted(
        (TagPublic.model_validate(tag) for tag in tags), key=lambda tag: tag.name
    )


def _conversation_summary(conversation: Conversation) -> ConversationSummary:
    """Build the list projection with tags sorted by name."""
    return ConversationSummary.model_validate(
        conversation, update={"tags": _sorted_tags(conversation.tags)}
    )


@router.get("/", response_model=ConversationsPublic)
def read_conversations(
    session: SessionDep,
    current_user: CurrentUser,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=MAX_CONVERSATION_PAGE_SIZE, ge=1, le=MAX_CONVERSATION_PAGE_SIZE),
    search: str | None = Query(
        default=None, max_length=CONVERSATION_SEARCH_MAX_LENGTH
    ),
    archived: bool = Query(default=False),
    tags: list[str] = Query(default=[]),
    has_triage: bool | None = Query(default=None),
    has_feedback: bool | None = Query(default=None),
) -> Any:
    """
    Retrieve conversations owned by the current user.

    `search` is a bounded, case-insensitive title match. It is never logged.
    `archived` selects the lifecycle slice: false (default) lists only active
    conversations, true lists only archived ones. `tags` narrows the page to
    conversations carrying every listed tag; a tag name that can never match
    yields an empty page. `has_triage` filters by stored triage history: true
    keeps conversations with at least one triage revision, false keeps those
    without any, and omitting it applies no filter. `has_feedback` filters by
    rated triage history: true keeps conversations with at least one revision
    carrying feedback, false keeps those without any, and omitting it applies no
    filter. Both are independent, so true with the other false returns an empty
    page. The returned `count` is the filtered total for the owner.
    """
    try:
        tag_filters = normalize_tag_names(tags)
    except ValueError:
        # An unusable filter value cannot name a stored tag, so nothing matches.
        return ConversationsPublic(data=[], count=0)

    filters = [Conversation.owner_id == current_user.id]
    if archived:
        filters.append(col(Conversation.archived_at).is_not(None))
    else:
        filters.append(col(Conversation.archived_at).is_(None))
    term = (search or "").strip()
    if term:
        filters.append(col(Conversation.title).icontains(term, autoescape=True))
    for name in tag_filters:
        filters.append(
            col(Conversation.id).in_(
                select(ConversationTagLink.conversation_id)
                .join(Tag, col(Tag.id) == col(ConversationTagLink.tag_id))
                .where(
                    Tag.owner_id == current_user.id,
                    col(Tag.name) == name,
                )
            )
        )
    if has_triage is not None:
        # Revision-based on purpose: triage history is the source of truth for
        # whether a conversation has been triaged.
        has_revision = exists(
            select(TriageRevision.id).where(
                col(TriageRevision.conversation_id) == col(Conversation.id)
            )
        )
        filters.append(has_revision if has_triage else ~has_revision)
    if has_feedback is not None:
        # Feedback belongs to the revision it rated, so a conversation counts as
        # having feedback when any of its revisions carries a rating, including
        # one archived on a superseded revision.
        has_rated_revision = exists(
            select(TriageRevision.id).where(
                col(TriageRevision.conversation_id) == col(Conversation.id),
                col(TriageRevision.feedback).is_not(None),
            )
        )
        filters.append(has_rated_revision if has_feedback else ~has_rated_revision)

    count_statement = select(func.count()).select_from(Conversation).where(*filters)
    count = session.exec(count_statement).one()

    statement = (
        select(Conversation)
        .options(selectinload(Conversation.tags))
        .where(*filters)
        .order_by(col(Conversation.created_at).desc(), col(Conversation.id).desc())
        .offset(skip)
        .limit(limit)
    )
    conversations = session.exec(statement).all()
    return ConversationsPublic(
        data=[_conversation_summary(item) for item in conversations],
        count=count,
    )


@router.get("/{id}", response_model=ConversationPublic)
def read_conversation(
    session: SessionDep,
    current_user: CurrentUser,
    id: uuid.UUID,
    include_archived: bool = Query(default=False),
) -> Any:
    """
    Get one conversation owned by the current user.

    Archived conversations are hidden unless `include_archived` is true. The
    ownership check runs first, so a non-owner still receives 403.
    """
    conversation = _get_owned_conversation(
        session=session, current_user=current_user, id=id
    )
    if conversation.archived_at is not None and not include_archived:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return ConversationPublic.model_validate(
        conversation, update={"tags": _sorted_tags(conversation.tags)}
    )


@router.post("/", response_model=ConversationPublic)
def create_conversation(
    *, session: SessionDep, current_user: CurrentUser, conversation_in: ConversationCreate
) -> Any:
    """
    Create a conversation owned by the current user.
    """
    _validate_transcript_length(conversation_in.transcript)
    conversation = Conversation.model_validate(
        conversation_in, update={"owner_id": current_user.id}
    )
    session.add(conversation)
    session.commit()
    session.refresh(conversation)
    record_audit_event(
        session=session,
        actor_id=current_user.id,
        action=AuditAction.CONVERSATION_CREATE,
        target_type=AuditTargetType.CONVERSATION,
        target_id=conversation.id,
    )
    return conversation


@router.post("/import", response_model=ConversationImportResult)
async def import_conversation(
    request: Request,
    session: SessionDep,
    current_user: CurrentUser,
) -> Any:
    """
    Import one conversation from this application's exported JSON document.

    The document is validated in full before anything is stored, so a rejected
    file creates nothing. Ownership always comes from the authenticated caller:
    the document cannot name an owner, and an id already used by another account
    is refused. Repeating an import of the caller's own document returns the
    stored conversation without overwriting it. Rejections carry a fixed message,
    because neither the document nor its transcript may be echoed or logged.
    """
    declared_length = request.headers.get("content-length")
    if declared_length is not None:
        try:
            declared = int(declared_length)
        except ValueError:
            declared = None
        if declared is not None and declared > MAX_IMPORT_BYTES:
            record_audit_event(
                session=session,
                actor_id=current_user.id,
                action=AuditAction.CONVERSATION_IMPORT,
                target_type=AuditTargetType.CONVERSATION,
                target_id=None,
                outcome=AuditOutcome.FAILED,
                reason_code=REASON_TOO_LARGE,
            )
            raise HTTPException(status_code=413, detail=TOO_LARGE_IMPORT_DOCUMENT)

    raw = await request.body()
    if len(raw) > MAX_IMPORT_BYTES:
        record_audit_event(
            session=session,
            actor_id=current_user.id,
            action=AuditAction.CONVERSATION_IMPORT,
            target_type=AuditTargetType.CONVERSATION,
            target_id=None,
            outcome=AuditOutcome.FAILED,
            reason_code=REASON_TOO_LARGE,
        )
        raise HTTPException(status_code=413, detail=TOO_LARGE_IMPORT_DOCUMENT)

    try:
        document = parse_conversation_import(raw)
    except ValueError as exc:
        record_audit_event(
            session=session,
            actor_id=current_user.id,
            action=AuditAction.CONVERSATION_IMPORT,
            target_type=AuditTargetType.CONVERSATION,
            target_id=None,
            outcome=AuditOutcome.FAILED,
            reason_code=REASON_INVALID_DOCUMENT,
        )
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        outcome, conversation = apply_import_document(
            session=session, owner_id=current_user.id, document=document
        )
    except ImportConflictError as exc:
        record_audit_event(
            session=session,
            actor_id=current_user.id,
            action=AuditAction.CONVERSATION_IMPORT,
            target_type=AuditTargetType.CONVERSATION,
            target_id=document.conversation.id,
            outcome=AuditOutcome.FAILED,
            reason_code=REASON_CONFLICT,
        )
        raise HTTPException(
            status_code=409, detail=CONVERSATION_ID_UNAVAILABLE
        ) from exc

    record_audit_event(
        session=session,
        actor_id=current_user.id,
        action=AuditAction.CONVERSATION_IMPORT,
        target_type=AuditTargetType.CONVERSATION,
        target_id=conversation.id,
        reason_code=REASON_DUPLICATE if outcome == ImportOutcome.EXISTS else None,
    )
    return ConversationImportResult(
        status=outcome,
        conversation=ConversationPublic.model_validate(
            conversation, update={"tags": _sorted_tags(conversation.tags)}
        ),
    )


@router.put("/{id}", response_model=ConversationPublic)
def update_conversation(
    *,
    session: SessionDep,
    current_user: CurrentUser,
    id: uuid.UUID,
    conversation_in: ConversationUpdate,
) -> Any:
    """
    Update a conversation owned by the current user.
    """
    conversation = _get_owned_conversation(
        session=session, current_user=current_user, id=id
    )
    update_dict = conversation_in.model_dump(exclude_unset=True)
    _validate_transcript_length(update_dict.get("transcript"))
    conversation.sqlmodel_update(update_dict)
    conversation.updated_at = get_datetime_utc()
    session.add(conversation)
    session.commit()
    session.refresh(conversation)
    record_audit_event(
        session=session,
        actor_id=current_user.id,
        action=AuditAction.CONVERSATION_UPDATE,
        target_type=AuditTargetType.CONVERSATION,
        target_id=conversation.id,
    )
    return conversation


@router.post("/{id}/archive", response_model=ConversationPublic)
def archive_conversation(
    session: SessionDep, current_user: CurrentUser, id: uuid.UUID
) -> Any:
    """
    Archive a conversation owned by the current user. Safe to repeat.

    Archiving records a timestamp and hides the conversation from the default
    list, search, and detail responses. It never changes `updated_at`.
    """
    conversation = _get_owned_conversation(
        session=session, current_user=current_user, id=id
    )
    if conversation.archived_at is None:
        conversation.archived_at = get_datetime_utc()
        session.add(conversation)
        session.commit()
        session.refresh(conversation)
    record_audit_event(
        session=session,
        actor_id=current_user.id,
        action=AuditAction.CONVERSATION_ARCHIVE,
        target_type=AuditTargetType.CONVERSATION,
        target_id=conversation.id,
    )
    return conversation


@router.post("/{id}/restore", response_model=ConversationPublic)
def restore_conversation(
    session: SessionDep, current_user: CurrentUser, id: uuid.UUID
) -> Any:
    """
    Restore an archived conversation owned by the current user. Safe to repeat.
    """
    conversation = _get_owned_conversation(
        session=session, current_user=current_user, id=id
    )
    if conversation.archived_at is not None:
        conversation.archived_at = None
        session.add(conversation)
        session.commit()
        session.refresh(conversation)
    record_audit_event(
        session=session,
        actor_id=current_user.id,
        action=AuditAction.CONVERSATION_RESTORE,
        target_type=AuditTargetType.CONVERSATION,
        target_id=conversation.id,
    )
    return conversation


@router.get("/{id}/export")
def export_conversation(
    session: SessionDep, current_user: CurrentUser, id: uuid.UUID
) -> Response:
    """
    Export one owned conversation as a downloadable JSON document.

    The document includes only explicitly selected fields: the conversation id,
    title, transcript and timestamps plus the current triage metadata. The owner
    id is deliberately excluded. Export never mutates the stored conversation and
    never logs its content.
    """
    conversation = _get_owned_conversation(
        session=session, current_user=current_user, id=id
    )

    triage: dict[str, Any] | None = None
    if conversation.triage_at is not None:
        triage = {
            "summary": conversation.triage_summary,
            "intent": conversation.triage_intent,
            "sentiment": conversation.triage_sentiment,
            "next_action": conversation.triage_next_action,
            "triage_at": conversation.triage_at.isoformat(),
        }

    document = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported_at": get_datetime_utc().isoformat(),
        "conversation": {
            "id": str(conversation.id),
            "title": conversation.title,
            "transcript": conversation.transcript,
            "created_at": conversation.created_at.isoformat()
            if conversation.created_at
            else None,
            "updated_at": conversation.updated_at.isoformat()
            if conversation.updated_at
            else None,
        },
        "triage": triage,
    }

    body = json.dumps(document, ensure_ascii=False).encode("utf-8")
    if len(body) > MAX_EXPORT_BYTES:
        record_audit_event(
            session=session,
            actor_id=current_user.id,
            action=AuditAction.CONVERSATION_EXPORT,
            target_type=AuditTargetType.CONVERSATION,
            target_id=conversation.id,
            outcome=AuditOutcome.FAILED,
            reason_code=REASON_TOO_LARGE,
        )
        raise HTTPException(
            status_code=413,
            detail="This conversation is too large to export",
        )

    record_audit_event(
        session=session,
        actor_id=current_user.id,
        action=AuditAction.CONVERSATION_EXPORT,
        target_type=AuditTargetType.CONVERSATION,
        target_id=conversation.id,
    )
    return Response(
        content=body,
        media_type="application/json",
        headers={
            "Content-Disposition": (
                f'attachment; filename="conversation-{conversation.id}.json"'
            )
        },
    )


@router.post("/{id}/triage", response_model=ConversationTriagePublic)
def triage_conversation(
    *,
    session: SessionDep,
    current_user: CurrentUser,
    id: uuid.UUID,
    triage_client: TriageClientDep,
) -> Any:
    """
    Triage a conversation owned by the current user.

    Each successful triage replaces the previous stored result. A failed triage
    stores nothing and leaves any previous result intact.
    """
    conversation = _get_owned_conversation(
        session=session, current_user=current_user, id=id
    )
    if conversation.archived_at is not None:
        raise HTTPException(status_code=409, detail="Conversation is archived")
    run = run_triage(client=triage_client, transcript=conversation.transcript)

    if not run.succeeded:
        _record_triage_usage(session, run)
        timed_out = isinstance(run.error, TriageTimeoutError)
        record_audit_event(
            session=session,
            actor_id=current_user.id,
            action=AuditAction.TRIAGE_RUN,
            target_type=AuditTargetType.TRIAGE,
            target_id=None,
            outcome=AuditOutcome.FAILED,
            reason_code=REASON_TIMEOUT if timed_out else REASON_PROVIDER_ERROR,
        )
        if timed_out:
            raise HTTPException(status_code=504, detail="Triage timed out")
        raise HTTPException(status_code=502, detail="Triage provider failed")

    result = run.result
    if result is None:  # defensive: succeeded implies a validated result
        _record_triage_usage(session, run)
        record_audit_event(
            session=session,
            actor_id=current_user.id,
            action=AuditAction.TRIAGE_RUN,
            target_type=AuditTargetType.TRIAGE,
            target_id=None,
            outcome=AuditOutcome.FAILED,
            reason_code=REASON_PROVIDER_ERROR,
        )
        raise HTTPException(status_code=502, detail="Triage provider failed")

    triaged_at = get_datetime_utc()
    revision = record_triage_revision(
        session=session,
        conversation=conversation,
        result=result,
        triaged_at=triaged_at,
        provider=run.provider,
        model=run.model,
    )
    conversation.sqlmodel_update(
        {
            "triage_summary": result.summary,
            "triage_intent": result.intent,
            "triage_sentiment": result.sentiment.value,
            "triage_next_action": result.next_action,
            "triage_at": triaged_at,
            # The rating belonged to the revision that is no longer current;
            # it stays archived on that revision and is visible in history.
            "triage_feedback": None,
            "triage_feedback_at": None,
        }
    )
    session.add(conversation)
    session.commit()
    record_audit_event(
        session=session,
        actor_id=current_user.id,
        action=AuditAction.TRIAGE_RUN,
        target_type=AuditTargetType.TRIAGE,
        target_id=revision.id,
    )
    _record_triage_usage(session, run)
    return ConversationTriagePublic(
        summary=result.summary,
        intent=result.intent,
        sentiment=result.sentiment,
        next_action=result.next_action,
        triage_at=triaged_at,
    )


@router.get(
    "/{id}/triage/history", response_model=ConversationTriageHistoryPublic
)
def read_triage_history(
    session: SessionDep, current_user: CurrentUser, id: uuid.UUID
) -> Any:
    """
    List the triage revisions of a conversation owned by the current user.

    Newest first, metadata only: revision number, the current flag, the result
    fields, the timestamp, and the rating that belongs to that revision. The
    transcript, prompt, and model output are never part of a revision. Archived
    conversations expose history too, so an archived result stays inspectable.
    """
    conversation = _get_owned_conversation(
        session=session, current_user=current_user, id=id
    )
    revisions = list_revisions(session=session, conversation_id=conversation.id)
    return ConversationTriageHistoryPublic(
        data=[
            TriageRevisionPublic.model_validate(revision)
            for revision in revisions
        ],
        count=len(revisions),
    )


@router.put(
    "/{id}/triage/feedback", response_model=ConversationTriageFeedbackPublic
)
def set_triage_feedback(
    *,
    session: SessionDep,
    current_user: CurrentUser,
    id: uuid.UUID,
    feedback_in: TriageFeedbackUpdate,
) -> Any:
    """
    Rate the current triage revision of a conversation owned by the current user.

    The rating is stored on the revision it judges and mirrored onto the
    conversation projection. Feedback never changes the triage result itself.
    """
    conversation = _get_owned_conversation(
        session=session, current_user=current_user, id=id
    )
    if conversation.triage_at is None:
        record_audit_event(
            session=session,
            actor_id=current_user.id,
            action=AuditAction.TRIAGE_FEEDBACK_SET,
            target_type=AuditTargetType.TRIAGE_FEEDBACK,
            target_id=None,
            outcome=AuditOutcome.FAILED,
            reason_code=REASON_NO_TRIAGE_RESULT,
        )
        raise HTTPException(status_code=409, detail="No triage result to rate")

    revision = current_revision(session=session, conversation_id=conversation.id)
    if revision is None:
        # A projection without a revision predates the history table.
        revision = backfill_current_revision(
            session=session, conversation=conversation
        )
    if revision is None:
        record_audit_event(
            session=session,
            actor_id=current_user.id,
            action=AuditAction.TRIAGE_FEEDBACK_SET,
            target_type=AuditTargetType.TRIAGE_FEEDBACK,
            target_id=None,
            outcome=AuditOutcome.FAILED,
            reason_code=REASON_NO_TRIAGE_RESULT,
        )
        raise HTTPException(status_code=409, detail="No triage result to rate")

    feedback_at = get_datetime_utc()
    apply_revision_feedback(
        session=session,
        revision=revision,
        feedback=feedback_in.feedback.value,
        feedback_at=feedback_at,
    )
    conversation.sqlmodel_update(
        {
            "triage_feedback": feedback_in.feedback.value,
            "triage_feedback_at": feedback_at,
        }
    )
    session.add(conversation)
    session.commit()
    record_audit_event(
        session=session,
        actor_id=current_user.id,
        action=AuditAction.TRIAGE_FEEDBACK_SET,
        target_type=AuditTargetType.TRIAGE_FEEDBACK,
        target_id=revision.id,
    )
    return ConversationTriageFeedbackPublic(
        feedback=feedback_in.feedback, feedback_at=feedback_at
    )


@router.delete(
    "/{id}/triage/feedback", response_model=ConversationTriageFeedbackPublic
)
def clear_triage_feedback(
    session: SessionDep, current_user: CurrentUser, id: uuid.UUID
) -> Any:
    """
    Clear the feedback on the current triage revision. Safe to repeat.

    Only the current revision loses its rating; archived revisions keep theirs.
    """
    conversation = _get_owned_conversation(
        session=session, current_user=current_user, id=id
    )
    revision = current_revision(session=session, conversation_id=conversation.id)
    if revision is not None:
        apply_revision_feedback(
            session=session, revision=revision, feedback=None, feedback_at=None
        )
    conversation.sqlmodel_update(
        {"triage_feedback": None, "triage_feedback_at": None}
    )
    session.add(conversation)
    session.commit()
    record_audit_event(
        session=session,
        actor_id=current_user.id,
        action=AuditAction.TRIAGE_FEEDBACK_CLEAR,
        target_type=AuditTargetType.TRIAGE_FEEDBACK,
        target_id=revision.id if revision is not None else None,
    )
    return ConversationTriageFeedbackPublic(feedback=None, feedback_at=None)


@router.put("/{id}/tags", response_model=ConversationTagsPublic)
def set_conversation_tags(
    *,
    session: SessionDep,
    current_user: CurrentUser,
    id: uuid.UUID,
    tags_in: ConversationTagsUpdate,
) -> Any:
    """
    Replace the tags of a conversation owned by the current user.

    Names are normalized and de-duplicated, at most 8 are kept, and missing
    names are created as the caller's own tags. Tags this call drops are
    deleted when they no longer label any conversation. Rejected input never
    echoes a submitted name.
    """
    conversation = _get_owned_conversation(
        session=session, current_user=current_user, id=id
    )
    try:
        tags = replace_conversation_tags(
            session=session, conversation=conversation, names=tags_in.tags
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ConversationTagsPublic(
        tags=[TagPublic.model_validate(tag) for tag in tags]
    )


@router.delete("/{id}")
def delete_conversation(
    session: SessionDep, current_user: CurrentUser, id: uuid.UUID
) -> Message:
    """
    Delete a conversation owned by the current user.

    Tags that only labelled this conversation are deleted afterwards; tags
    still used elsewhere are kept.
    """
    conversation = _get_owned_conversation(
        session=session, current_user=current_user, id=id
    )
    conversation_id = conversation.id
    tag_ids = [tag.id for tag in conversation.tags]
    session.delete(conversation)
    session.commit()
    record_audit_event(
        session=session,
        actor_id=current_user.id,
        action=AuditAction.CONVERSATION_DELETE,
        target_type=AuditTargetType.CONVERSATION,
        target_id=conversation_id,
    )
    delete_orphaned_tags(
        session=session, owner_id=current_user.id, candidate_ids=tag_ids
    )
    return Message(message="Conversation deleted successfully")
