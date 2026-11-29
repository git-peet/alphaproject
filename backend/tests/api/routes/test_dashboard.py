import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session, delete, select

from app import crud
from app.core.config import settings
from app.models import (
    AuditEvent,
    Conversation,
    Item,
    Tag,
    TriageRevision,
    User,
    UserCreate,
    UserUpdate,
    get_datetime_utc,
)
from tests.utils.user import create_random_user, user_authentication_headers
from tests.utils.utils import random_lower_string

SUMMARY_URL = f"{settings.API_V1_STR}/dashboard/summary"

SUMMARY_KEYS = {
    "items_total",
    "conversations_total",
    "conversations_active",
    "conversations_archived",
    "tags_total",
    "triage_revisions_total",
    "feedback_given_total",
}


def _headers_for(client: TestClient, db: Session) -> dict[str, str]:
    user = create_random_user(db)
    password = random_lower_string()
    crud.update_user(session=db, db_user=user, user_in=UserUpdate(password=password))
    return user_authentication_headers(
        client=client, email=str(user.email), password=password
    )


def _owner(client: TestClient, db: Session, headers: dict[str, str]) -> User:
    response = client.get(f"{settings.API_V1_STR}/users/me", headers=headers)
    assert response.status_code == 200
    user = db.get(User, uuid.UUID(response.json()["id"]))
    assert user is not None
    return user


def _seed_item(db: Session, owner: User, title: str = "Item") -> Item:
    item = Item(title=title, description="Description", owner_id=owner.id)
    db.add(item)
    db.commit()
    return item


def _seed_conversation(
    db: Session,
    owner: User,
    *,
    title: str = "Conversation",
    transcript: str = "Transcript",
    archived: bool = False,
) -> Conversation:
    now = get_datetime_utc()
    conversation = Conversation(
        title=title,
        transcript=transcript,
        owner_id=owner.id,
        created_at=now,
        updated_at=now,
        archived_at=now if archived else None,
    )
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    return conversation


def _seed_tag(db: Session, owner: User, name: str = "work") -> Tag:
    tag = Tag(name=name, owner_id=owner.id)
    db.add(tag)
    db.commit()
    return tag


def _seed_revision(
    db: Session,
    conversation: Conversation,
    *,
    revision_number: int = 1,
    feedback: str | None = None,
    is_current: bool = True,
) -> TriageRevision:
    revision = TriageRevision(
        conversation_id=conversation.id,
        revision_number=revision_number,
        is_current=is_current,
        summary="Summary",
        intent="billing_question",
        sentiment="negative",
        next_action="Next action",
        triaged_at=get_datetime_utc(),
        feedback=feedback,
        feedback_at=get_datetime_utc() if feedback else None,
    )
    db.add(revision)
    db.commit()
    return revision


def _summary(client: TestClient, headers: dict[str, str]) -> dict[str, Any]:
    response = client.get(SUMMARY_URL, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_summary_counts_are_correct(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    owner = _owner(client, db, headers)

    for index in range(3):
        _seed_item(db, owner, title=f"Item {index}")
    active = _seed_conversation(db, owner, title="Active")
    archived = _seed_conversation(db, owner, title="Archived", archived=True)
    _seed_tag(db, owner, "work")
    _seed_tag(db, owner, "personal")
    _seed_revision(db, active, revision_number=1, is_current=False)
    _seed_revision(db, active, revision_number=2, feedback="helpful")
    _seed_revision(db, archived, revision_number=1, feedback="not_helpful")

    summary = _summary(client, headers)

    assert summary["items_total"] == 3
    assert summary["conversations_total"] == 2
    assert summary["conversations_active"] == 1
    assert summary["conversations_archived"] == 1
    assert summary["tags_total"] == 2
    assert summary["triage_revisions_total"] == 3
    assert summary["feedback_given_total"] == 2
    assert (
        summary["conversations_active"] + summary["conversations_archived"]
        == summary["conversations_total"]
    )


def test_summary_is_owner_scoped(client: TestClient, db: Session) -> None:
    mine_headers = _headers_for(client, db)
    mine = _owner(client, db, mine_headers)
    _seed_item(db, mine)
    _seed_tag(db, mine)
    my_conversation = _seed_conversation(db, mine)
    _seed_revision(db, my_conversation, feedback="helpful")

    theirs_headers = _headers_for(client, db)
    theirs = _owner(client, db, theirs_headers)
    _seed_item(db, theirs)
    _seed_item(db, theirs)
    _seed_tag(db, theirs, "other")
    their_conversation = _seed_conversation(db, theirs)
    _seed_revision(db, their_conversation, feedback="not_helpful")

    summary = _summary(client, mine_headers)

    assert summary == {
        "items_total": 1,
        "conversations_total": 1,
        "conversations_active": 1,
        "conversations_archived": 0,
        "tags_total": 1,
        "triage_revisions_total": 1,
        "feedback_given_total": 1,
    }


def test_superuser_counts_only_own_data(client: TestClient, db: Session) -> None:
    other_headers = _headers_for(client, db)
    other = _owner(client, db, other_headers)
    _seed_item(db, other)
    _seed_conversation(db, other)

    superuser = crud.create_user(
        session=db,
        user_create=UserCreate(
            email=f"{random_lower_string()}@example.com",
            password=random_lower_string(),
            is_superuser=True,
        ),
    )
    password = random_lower_string()
    crud.update_user(
        session=db, db_user=superuser, user_in=UserUpdate(password=password)
    )
    superuser_headers = user_authentication_headers(
        client=client, email=str(superuser.email), password=password
    )

    summary = _summary(client, superuser_headers)

    assert summary["items_total"] == 0
    assert summary["conversations_total"] == 0


def test_empty_account_returns_zeroes(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)

    summary = _summary(client, headers)

    assert summary == {
        "items_total": 0,
        "conversations_total": 0,
        "conversations_active": 0,
        "conversations_archived": 0,
        "tags_total": 0,
        "triage_revisions_total": 0,
        "feedback_given_total": 0,
    }


def test_summary_is_content_free(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    owner = _owner(client, db, headers)
    marker = "do-not-leak-this-content"
    _seed_item(db, owner, title=f"{marker} item")
    _seed_tag(db, owner, "work")
    conversation = _seed_conversation(
        db, owner, title=f"{marker} title", transcript=f"{marker} transcript"
    )
    revision = _seed_revision(db, conversation, feedback="helpful")
    revision.summary = f"{marker} summary"
    db.add(revision)
    db.commit()

    response = client.get(SUMMARY_URL, headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == SUMMARY_KEYS
    for key, value in body.items():
        assert isinstance(value, int), key
    assert marker not in response.text
    assert "transcript" not in response.text
    assert str(owner.email) not in response.text


def test_summary_requires_authentication(client: TestClient) -> None:
    assert client.get(SUMMARY_URL).status_code == 401


def test_revisions_from_another_account_are_not_counted(
    client: TestClient, db: Session
) -> None:
    mine_headers = _headers_for(client, db)
    mine = _owner(client, db, mine_headers)
    my_conversation = _seed_conversation(db, mine)
    _seed_revision(db, my_conversation)

    theirs_headers = _headers_for(client, db)
    theirs = _owner(client, db, theirs_headers)
    their_conversation = _seed_conversation(db, theirs)
    _seed_revision(
        db, their_conversation, revision_number=1, feedback="helpful", is_current=False
    )
    _seed_revision(db, their_conversation, revision_number=2, feedback="helpful")

    summary = _summary(client, mine_headers)

    assert summary["triage_revisions_total"] == 1
    assert summary["feedback_given_total"] == 0


def test_only_rated_revisions_count_as_feedback_given(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    owner = _owner(client, db, headers)
    conversation = _seed_conversation(db, owner)
    _seed_revision(
        db, conversation, revision_number=1, feedback="helpful", is_current=False
    )
    _seed_revision(
        db, conversation, revision_number=2, feedback="not_helpful", is_current=False
    )
    _seed_revision(db, conversation, revision_number=3, feedback=None)

    summary = _summary(client, headers)

    assert summary["triage_revisions_total"] == 3
    assert summary["feedback_given_total"] == 2


def test_summary_is_read_only(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    owner = _owner(client, db, headers)
    conversation = _seed_conversation(db, owner)
    _seed_revision(db, conversation, feedback="helpful")
    db.exec(delete(AuditEvent))
    db.commit()

    first = _summary(client, headers)
    second = _summary(client, headers)

    assert first == second
    db.expire_all()
    assert db.exec(select(AuditEvent)).all() == []
    assert len(
        db.exec(
            select(TriageRevision).where(
                TriageRevision.conversation_id == conversation.id
            )
        ).all()
    ) == 1
