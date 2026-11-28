"""Owner-scoped conversation tag helpers.

Names are stored normalized so one owner cannot create two tags that differ only
by case or spacing, and so list filters match without a second normalization
step. No helper logs or echoes a submitted name: callers translate the fixed
``ValueError`` messages into HTTP errors themselves.
"""

import re
import uuid
from collections.abc import Iterable

from sqlmodel import Session, col, func, select

from app.models import (
    MAX_TAGS_PER_CONVERSATION,
    TAG_NAME_MAX_LENGTH,
    Conversation,
    ConversationTagLink,
    Tag,
    TagSummary,
)

_WHITESPACE = re.compile(r"\s+")
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")

INVALID_TAG_NAME = (
    f"Tag name must be 1-{TAG_NAME_MAX_LENGTH} characters "
    "without control characters"
)
TOO_MANY_TAGS = f"At most {MAX_TAGS_PER_CONVERSATION} tags per conversation"
TAG_ALREADY_EXISTS = "Tag already exists"


def normalize_tag_name(raw: str) -> str:
    """Return the stored form of a tag name.

    Trims, collapses internal whitespace, and lowercases. Raises ``ValueError``
    with a fixed message when the name is unusable; the submitted value is never
    part of that message.
    """
    if _CONTROL_CHARACTERS.search(raw):
        raise ValueError(INVALID_TAG_NAME)
    name = _WHITESPACE.sub(" ", raw).strip().lower()
    if not name or len(name) > TAG_NAME_MAX_LENGTH:
        raise ValueError(INVALID_TAG_NAME)
    return name


def normalize_tag_names(values: Iterable[str]) -> list[str]:
    """Normalize names in order, dropping duplicates that normalize equal."""
    names: list[str] = []
    seen: set[str] = set()
    for value in values:
        name = normalize_tag_name(value)
        if name not in seen:
            seen.add(name)
            names.append(name)
    return names


def owned_tags_by_name(
    *, session: Session, owner_id: uuid.UUID, names: Iterable[str]
) -> list[Tag]:
    """Return the caller's tags with these normalized names, alphabetically."""
    wanted = list(names)
    if not wanted:
        return []
    return list(
        session.exec(
            select(Tag)
            .where(Tag.owner_id == owner_id, col(Tag.name).in_(wanted))
            .order_by(col(Tag.name))
        ).all()
    )


def get_or_create_tags(
    *, session: Session, owner_id: uuid.UUID, names: Iterable[str]
) -> list[Tag]:
    """Resolve normalized names to this owner's tags, creating missing ones."""
    wanted = list(names)
    existing = {tag.name: tag for tag in owned_tags_by_name(
        session=session, owner_id=owner_id, names=wanted
    )}
    resolved: list[Tag] = []
    for name in wanted:
        tag = existing.get(name)
        if tag is None:
            tag = Tag(name=name, owner_id=owner_id)
            session.add(tag)
            existing[name] = tag
        resolved.append(tag)
    if wanted:
        session.flush()
    return resolved


def delete_orphaned_tags(
    *,
    session: Session,
    owner_id: uuid.UUID,
    candidate_ids: Iterable[uuid.UUID],
) -> None:
    """Delete only candidates that lost their last conversation link.

    A tag this owner created but never attached is not a candidate, so it
    survives unrelated mutations.
    """
    ids = list(candidate_ids)
    if not ids:
        return
    still_linked = select(ConversationTagLink.tag_id).where(
        col(ConversationTagLink.tag_id).in_(ids)
    )
    orphans = list(
        session.exec(
            select(Tag).where(
                Tag.owner_id == owner_id,
                col(Tag.id).in_(ids),
                col(Tag.id).not_in(still_linked),
            )
        ).all()
    )
    for tag in orphans:
        session.delete(tag)
    if orphans:
        session.commit()


def replace_conversation_tags(
    *,
    session: Session,
    conversation: Conversation,
    names: Iterable[str],
) -> list[Tag]:
    """Replace a conversation's tags and clean up tags it dropped."""
    normalized = normalize_tag_names(names)
    if len(normalized) > MAX_TAGS_PER_CONVERSATION:
        raise ValueError(TOO_MANY_TAGS)

    previous_ids = {tag.id for tag in conversation.tags}
    tags = get_or_create_tags(
        session=session, owner_id=conversation.owner_id, names=normalized
    )
    conversation.tags = tags
    session.add(conversation)
    session.commit()

    delete_orphaned_tags(
        session=session,
        owner_id=conversation.owner_id,
        candidate_ids=previous_ids - {tag.id for tag in tags},
    )
    session.refresh(conversation)
    return sorted(conversation.tags, key=lambda tag: tag.name)


def list_owned_tag_summaries(
    *, session: Session, owner_id: uuid.UUID
) -> list[TagSummary]:
    """Return the owner's tags alphabetically with their conversation counts."""
    rows = session.exec(
        select(Tag, func.count(ConversationTagLink.conversation_id))
        .outerjoin(ConversationTagLink, col(ConversationTagLink.tag_id) == col(Tag.id))
        .where(Tag.owner_id == owner_id)
        .group_by(col(Tag.id))
        .order_by(col(Tag.name))
    ).all()
    return [
        TagSummary(id=tag.id, name=tag.name, conversation_count=count)
        for tag, count in rows
    ]
