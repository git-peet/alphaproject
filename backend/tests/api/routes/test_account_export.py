import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, delete, select

from app import crud
from app.account_export import (
    ACCOUNT_EXPORT_TOO_LARGE,
    AccountExportDocument,
)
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
from app.tags import replace_conversation_tags
from tests.utils.user import create_random_user, user_authentication_headers
from tests.utils.utils import random_lower_string

EXPORT_URL = f"{settings.API_V1_STR}/users/me/export"

DOCUMENT_KEYS = {
    "format",
    "version",
    "exported_at",
    "user",
    "items",
    "tags",
    "conversations",
}
USER_KEYS = {
    "id",
    "email",
    "full_name",
    "is_active",
    "is_superuser",
    "created_at",
}
ITEM_KEYS = {"id", "title", "description", "priority", "created_at"}
TAG_KEYS = {"id", "name", "created_at"}
CONVERSATION_KEYS = {
    "id",
    "title",
    "transcript",
    "created_at",
    "updated_at",
    "archived_at",
    "tags",
    "triage",
    "triage_history",
}
TRIAGE_KEYS = {
    "summary",
    "intent",
    "sentiment",
    "next_action",
    "triaged_at",
    "feedback",
    "feedback_at",
}
REVISION_KEYS = {
    "revision_number",
    "is_current",
    "summary",
    "intent",
    "sentiment",
    "next_action",
    "triaged_at",
    "feedback",
    "feedback_at",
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


def _seed_item(db: Session, owner: User, title: str = "Seeded item") -> Item:
    item = Item(title=title, description="Item description", owner_id=owner.id)
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _seed_conversation(
    db: Session,
    owner: User,
    *,
    title: str = "Seeded conversation",
    transcript: str = "Seeded transcript",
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


def _seed_triage(
    db: Session,
    conversation: Conversation,
    *,
    revisions: int = 1,
    feedback: str | None = None,
) -> None:
    for index in range(1, revisions + 1):
        is_current = index == revisions
        db.add(
            TriageRevision(
                conversation_id=conversation.id,
                revision_number=index,
                is_current=is_current,
                summary=f"Summary {index}",
                intent="billing_question",
                sentiment="negative",
                next_action=f"Next action {index}",
                triaged_at=get_datetime_utc(),
                feedback=feedback if is_current else None,
                feedback_at=get_datetime_utc() if (is_current and feedback) else None,
            )
        )
    conversation.triage_summary = f"Summary {revisions}"
    conversation.triage_intent = "billing_question"
    conversation.triage_sentiment = "negative"
    conversation.triage_next_action = f"Next action {revisions}"
    conversation.triage_at = get_datetime_utc()
    conversation.triage_feedback = feedback
    conversation.triage_feedback_at = get_datetime_utc() if feedback else None
    db.add(conversation)
    db.commit()


def _export(client: TestClient, headers: dict[str, str]):
    return client.get(EXPORT_URL, headers=headers)


def test_export_returns_documented_bundle(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    owner = _owner(client, db, headers)
    _seed_item(db, owner, title="First item")
    _seed_item(db, owner, title="Second item")
    tag = Tag(name="work", owner_id=owner.id)
    db.add(tag)
    db.commit()

    triaged = _seed_conversation(db, owner, title="Triaged conversation")
    replace_conversation_tags(
        session=db, conversation=triaged, names=["work"]
    )
    _seed_triage(db, triaged, revisions=2, feedback="helpful")
    archived = _seed_conversation(
        db, owner, title="Archived conversation", archived=True
    )

    response = _export(client, headers)

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json")
    disposition = response.headers["content-disposition"]
    assert f'filename="account-export-{owner.id}.json"' in disposition

    document = json.loads(response.content)
    assert set(document) == DOCUMENT_KEYS
    assert document["format"] == "account-export"
    assert document["version"] == 1
    assert document["exported_at"]
    assert set(document["user"]) == USER_KEYS
    assert document["user"]["id"] == str(owner.id)
    assert document["user"]["email"] == owner.email

    assert [item["title"] for item in document["items"]] == [
        "First item",
        "Second item",
    ]
    assert set(document["items"][0]) == ITEM_KEYS

    assert [entry["name"] for entry in document["tags"]] == ["work"]
    assert set(document["tags"][0]) == TAG_KEYS

    conversations = {
        entry["id"]: entry for entry in document["conversations"]
    }
    assert set(conversations) == {str(triaged.id), str(archived.id)}
    assert set(document["conversations"][0]) == CONVERSATION_KEYS

    triaged_entry = conversations[str(triaged.id)]
    assert triaged_entry["tags"] == ["work"]
    assert set(triaged_entry["triage"]) == TRIAGE_KEYS
    assert triaged_entry["triage"]["summary"] == "Summary 2"
    assert triaged_entry["triage"]["feedback"] == "helpful"
    history = triaged_entry["triage_history"]
    assert [entry["revision_number"] for entry in history] == [2, 1]
    assert set(history[0]) == REVISION_KEYS
    assert history[0]["is_current"] is True
    assert history[0]["feedback"] == "helpful"
    assert history[1]["is_current"] is False
    assert history[1]["feedback"] is None

    archived_entry = conversations[str(archived.id)]
    assert archived_entry["archived_at"] is not None
    assert archived_entry["triage"] is None
    assert archived_entry["triage_history"] == []

    # The generated bundle validates against the exported contract.
    assert isinstance(AccountExportDocument.model_validate(document), AccountExportDocument)


def test_export_is_owner_scoped(client: TestClient, db: Session) -> None:
    mine_headers = _headers_for(client, db)
    mine = _owner(client, db, mine_headers)
    mine_conversation = _seed_conversation(db, mine, title="Mine")
    _seed_item(db, mine, title="Mine item")

    theirs_headers = _headers_for(client, db)
    theirs = _owner(client, db, theirs_headers)
    theirs_conversation = _seed_conversation(db, theirs, title="Theirs")
    _seed_item(db, theirs, title="Theirs item")

    response = _export(client, mine_headers)

    assert response.status_code == 200
    document = json.loads(response.content)
    assert [entry["id"] for entry in document["conversations"]] == [
        str(mine_conversation.id)
    ]
    assert [item["title"] for item in document["items"]] == ["Mine item"]
    assert str(theirs_conversation.id) not in response.text
    assert "Theirs item" not in response.text
    assert theirs.email not in response.text


def test_superuser_export_contains_only_their_own_data(
    client: TestClient, db: Session
) -> None:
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
    headers = user_authentication_headers(
        client=client, email=str(superuser.email), password=password
    )
    other_headers = _headers_for(client, db)
    other = _owner(client, db, other_headers)
    _seed_conversation(db, other, title="Not the superuser's")

    response = _export(client, headers)

    assert response.status_code == 200
    document = json.loads(response.content)
    assert document["conversations"] == []
    assert "Not the superuser's" not in response.text


def _keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        keys = set(value)
        for item in value.values():
            keys |= _keys(item)
        return keys
    if isinstance(value, list):
        keys: set[str] = set()
        for item in value:
            keys |= _keys(item)
        return keys
    return set()


def test_export_excludes_secret_fields(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    owner = _owner(client, db, headers)
    conversation = _seed_conversation(db, owner)
    _seed_triage(db, conversation, feedback="helpful")

    response = _export(client, headers)

    assert response.status_code == 200
    keys = _keys(response.json())
    for forbidden in (
        "hashed_password",
        "password",
        "access_token",
        "refresh_token",
        "token",
        "secret",
        "credential",
        "api_key",
    ):
        assert forbidden not in keys, forbidden
    assert "hashed_password" not in response.text
    assert owner.hashed_password not in response.text


def test_export_of_empty_account_is_valid(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    owner = _owner(client, db, headers)

    response = _export(client, headers)

    assert response.status_code == 200
    document = json.loads(response.content)
    assert set(document) == DOCUMENT_KEYS
    assert document["items"] == []
    assert document["tags"] == []
    assert document["conversations"] == []
    assert document["user"]["id"] == str(owner.id)
    assert AccountExportDocument.model_validate(document)


def test_export_rejects_oversized_bundle_without_echo(
    client: TestClient,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = _headers_for(client, db)
    owner = _owner(client, db, headers)
    marker = "do-not-leak-this-transcript"
    _seed_conversation(db, owner, transcript=f"{marker} " * 100)
    # Force the cap branch deterministically instead of seeding megabytes.
    monkeypatch.setattr("app.api.routes.users.MAX_ACCOUNT_EXPORT_BYTES", 256)

    response = _export(client, headers)

    assert response.status_code == 413
    assert response.json()["detail"] == ACCOUNT_EXPORT_TOO_LARGE
    assert marker not in response.text
    assert "transcript" not in response.text


def test_export_requires_authentication(client: TestClient) -> None:
    assert client.get(EXPORT_URL).status_code == 401


def test_export_is_read_only(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    owner = _owner(client, db, headers)
    conversation = _seed_conversation(db, owner)
    _seed_triage(db, conversation, revisions=2, feedback="helpful")
    db.exec(delete(AuditEvent))
    db.commit()

    first = _export(client, headers)
    second = _export(client, headers)

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(_revisions(db, conversation.id)) == 2
    db.expire_all()
    assert db.exec(select(AuditEvent)).all() == []
    assert db.get(Conversation, conversation.id) is not None


def _revisions(db: Session, conversation_id: uuid.UUID) -> list[TriageRevision]:
    db.expire_all()
    return list(
        db.exec(
            select(TriageRevision).where(
                TriageRevision.conversation_id == conversation_id
            )
        ).all()
    )
