import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlmodel import col, select

from app.api.deps import CurrentUser, SessionDep
from app.models import (
    Message,
    Tag,
    TagCreate,
    TagPublic,
    TagsPublic,
    TagUpdate,
)
from app.tags import (
    TAG_ALREADY_EXISTS,
    list_owned_tag_summaries,
    normalize_tag_name,
)

router = APIRouter(prefix="/tags", tags=["tags"])


def _get_owned_tag(
    *, session: SessionDep, current_user: CurrentUser, id: uuid.UUID
) -> Tag:
    """Return the tag only if the caller owns it.

    Tags are private: superuser status does not grant cross-user access.
    """
    tag = session.get(Tag, id)
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    if tag.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not enough permissions")
    return tag


def _normalized_or_422(raw: str) -> str:
    """Normalize a submitted name without echoing it in the error body."""
    try:
        return normalize_tag_name(raw)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _name_taken(
    *, session: SessionDep, owner_id: uuid.UUID, name: str, exclude_id: uuid.UUID | None = None
) -> bool:
    statement = select(Tag).where(Tag.owner_id == owner_id, col(Tag.name) == name)
    if exclude_id is not None:
        statement = statement.where(col(Tag.id) != exclude_id)
    return session.exec(statement).first() is not None


@router.get("/", response_model=TagsPublic)
def read_tags(session: SessionDep, current_user: CurrentUser) -> Any:
    """
    List the current user's tags alphabetically with conversation counts.

    Only the caller's own tags are returned; the same name in another account
    is a different tag.
    """
    summaries = list_owned_tag_summaries(
        session=session, owner_id=current_user.id
    )
    return TagsPublic(data=summaries, count=len(summaries))


@router.post("/", response_model=TagPublic)
def create_tag(
    *, session: SessionDep, current_user: CurrentUser, tag_in: TagCreate
) -> Any:
    """
    Create an owner-scoped tag. Repeating an existing name is refused.

    The name is normalized before storage; a rejected name is never echoed.
    """
    name = _normalized_or_422(tag_in.name)
    if _name_taken(session=session, owner_id=current_user.id, name=name):
        raise HTTPException(status_code=409, detail=TAG_ALREADY_EXISTS)
    tag = Tag(name=name, owner_id=current_user.id)
    session.add(tag)
    session.commit()
    session.refresh(tag)
    return tag


@router.put("/{id}", response_model=TagPublic)
def update_tag(
    *,
    session: SessionDep,
    current_user: CurrentUser,
    id: uuid.UUID,
    tag_in: TagUpdate,
) -> Any:
    """
    Rename a tag owned by the current user.

    Renaming keeps the tag's conversation links and refuses a name that already
    belongs to another of the caller's tags.
    """
    tag = _get_owned_tag(session=session, current_user=current_user, id=id)
    name = _normalized_or_422(tag_in.name)
    if name != tag.name and _name_taken(
        session=session, owner_id=current_user.id, name=name, exclude_id=tag.id
    ):
        raise HTTPException(status_code=409, detail=TAG_ALREADY_EXISTS)
    tag.name = name
    session.add(tag)
    session.commit()
    session.refresh(tag)
    return tag


@router.delete("/{id}")
def delete_tag(
    session: SessionDep, current_user: CurrentUser, id: uuid.UUID
) -> Message:
    """
    Delete a tag owned by the current user.

    The tag's conversation links are removed by the database cascade; the
    conversations themselves are untouched.
    """
    tag = _get_owned_tag(session=session, current_user=current_user, id=id)
    session.delete(tag)
    session.commit()
    return Message(message="Tag deleted successfully")
