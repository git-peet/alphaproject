from collections.abc import Sequence

from sqlmodel import Session

from app.models import Conversation, Tag, User
from app.tags import replace_conversation_tags
from tests.utils.user import create_random_user
from tests.utils.utils import random_lower_string


def create_random_tag(db: Session, owner: User | None = None) -> Tag:
    if owner is None:
        owner = create_random_user(db)
    tag = Tag(name=random_lower_string()[:12], owner_id=owner.id)
    db.add(tag)
    db.commit()
    db.refresh(tag)
    return tag


def create_random_tags(db: Session, owner: User, count: int) -> list[Tag]:
    return [create_random_tag(db=db, owner=owner) for _ in range(count)]


def attach_tags(
    db: Session, conversation: Conversation, names: Sequence[str]
) -> list[Tag]:
    return replace_conversation_tags(
        session=db, conversation=conversation, names=names
    )
