import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, delete, select

from app import crud
from app.core.config import settings
from app.main import app
from app.models import (
    AuditAction,
    AuditEvent,
    AuditOutcome,
    Conversation,
    UserUpdate,
)
from app.triage import (
    TriageClientResponse,
    TriageProviderError,
    TriageTimeoutError,
    get_triage_client,
)
from tests.utils.user import create_random_user, user_authentication_headers
from tests.utils.utils import random_lower_string

AUDIT_URL = f"{settings.API_V1_STR}/audit-events/"
AUDIT_COLUMNS = {
    "id",
    "created_at",
    "actor_id",
    "action",
    "target_type",
    "target_id",
    "outcome",
    "reason_code",
}
AUDIT_PAYLOAD_KEYS = AUDIT_COLUMNS | {"data", "count"}


class _ScriptedTriageClient:
    def __init__(self, responses: list[object]) -> None:
        self._responses = responses
        self.calls = 0

    def request_triage(self, *, transcript: str) -> TriageClientResponse:
        self.calls += 1
        response = self._responses[min(self.calls, len(self._responses)) - 1]
        if isinstance(response, Exception):
            raise response
        return TriageClientResponse(
            payload=str(response), provider="fake", model="fake-deterministic"
        )


def _payload(**overrides: str) -> str:
    import json

    data = {
        "summary": "Audited summary",
        "intent": "billing_question",
        "sentiment": "negative",
        "next_action": "Send the invoice",
    }
    data.update(overrides)
    return json.dumps(data)


def _use_triage_client(triage_client: object) -> None:
    app.dependency_overrides[get_triage_client] = lambda: triage_client


def _clear_triage_override() -> None:
    app.dependency_overrides.pop(get_triage_client, None)


def _headers_for(client: TestClient, db: Session) -> dict[str, str]:
    user = create_random_user(db)
    password = random_lower_string()
    crud.update_user(session=db, db_user=user, user_in=UserUpdate(password=password))
    return user_authentication_headers(
        client=client, email=str(user.email), password=password
    )


def _actor_id(client: TestClient, headers: dict[str, str]) -> uuid.UUID:
    response = client.get(f"{settings.API_V1_STR}/users/me", headers=headers)
    assert response.status_code == 200
    return uuid.UUID(response.json()["id"])


def _create(
    client: TestClient,
    headers: dict[str, str],
    title: str = "Audit me",
    transcript: str = "Audit transcript",
) -> dict:
    response = client.post(
        f"{settings.API_V1_STR}/conversations/",
        headers=headers,
        json={"title": title, "transcript": transcript},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _import(
    client: TestClient, headers: dict[str, str], document: dict | bytes
):
    payload = (
        document if isinstance(document, bytes) else __import__("json").dumps(document)
    )
    content = payload if isinstance(payload, bytes) else payload.encode("utf-8")
    return client.post(
        f"{settings.API_V1_STR}/conversations/import",
        headers={**headers, "Content-Type": "application/json"},
        content=content,
    )


def _import_document(*, conversation_id: uuid.UUID | None = None) -> dict:
    return {
        "format": "conversation-export",
        "version": 1,
        "exported_at": "2026-11-28T10:00:00+00:00",
        "conversation": {
            "id": str(conversation_id or uuid.uuid4()),
            "title": "Imported audit",
            "transcript": "Imported audit transcript",
            "created_at": None,
            "updated_at": None,
        },
        "triage": None,
    }


def _reset(db: Session) -> None:
    db.exec(delete(AuditEvent))
    db.commit()


def _rows(db: Session, action: AuditAction | None = None) -> list[AuditEvent]:
    db.expire_all()
    statement = select(AuditEvent)
    if action is not None:
        statement = statement.where(AuditEvent.action == action.value)
    return list(db.exec(statement).all())


def _events(client: TestClient, headers: dict[str, str], **params: Any) -> dict:
    response = client.get(AUDIT_URL, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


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


# --- event creation --------------------------------------------------------


def test_create_conversation_records_event(
    client: TestClient, db: Session
) -> None:
    _reset(db)
    headers = _headers_for(client, db)
    actor = _actor_id(client, headers)

    created = _create(client, headers)

    [event] = _rows(db)
    assert event.action == AuditAction.CONVERSATION_CREATE.value
    assert event.target_type == "conversation"
    assert str(event.target_id) == created["id"]
    assert event.actor_id == actor
    assert event.outcome == AuditOutcome.SUCCEEDED.value
    assert event.reason_code is None
    assert event.created_at is not None


def test_update_conversation_records_event(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    created = _create(client, headers)
    _reset(db)

    response = client.put(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=headers,
        json={"title": "Renamed"},
    )

    assert response.status_code == 200
    [event] = _rows(db)
    assert event.action == AuditAction.CONVERSATION_UPDATE.value
    assert str(event.target_id) == created["id"]
    assert event.outcome == AuditOutcome.SUCCEEDED.value


def test_archive_and_restore_record_events(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    created = _create(client, headers)
    _reset(db)

    assert (
        client.post(
            f"{settings.API_V1_STR}/conversations/{created['id']}/archive",
            headers=headers,
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"{settings.API_V1_STR}/conversations/{created['id']}/restore",
            headers=headers,
        ).status_code
        == 200
    )

    rows = _rows(db)
    assert [row.action for row in rows] == [
        AuditAction.CONVERSATION_ARCHIVE.value,
        AuditAction.CONVERSATION_RESTORE.value,
    ]
    assert all(row.reason_code is None for row in rows)


def test_delete_conversation_records_event_after_removal(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _create(client, headers)
    _reset(db)

    deleted = client.delete(
        f"{settings.API_V1_STR}/conversations/{created['id']}", headers=headers
    )

    assert deleted.status_code == 200
    db.expire_all()
    assert db.get(Conversation, created["id"]) is None
    [event] = _rows(db)
    assert event.action == AuditAction.CONVERSATION_DELETE.value
    assert str(event.target_id) == created["id"]


def test_export_records_success_and_oversize_failure(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _create(client, headers)
    # 20000 emoji exceed the 64 KiB encoded-body cap.
    huge = _create(client, headers, title="Huge", transcript="\U0001F600" * 20_000)
    _reset(db)

    assert (
        client.get(
            f"{settings.API_V1_STR}/conversations/{created['id']}/export",
            headers=headers,
        ).status_code
        == 200
    )

    too_large = client.get(
        f"{settings.API_V1_STR}/conversations/{huge['id']}/export", headers=headers
    )
    assert too_large.status_code == 413

    rows = _rows(db)
    assert [row.action for row in rows] == [
        AuditAction.CONVERSATION_EXPORT.value,
        AuditAction.CONVERSATION_EXPORT.value,
    ]
    assert rows[0].outcome == AuditOutcome.SUCCEEDED.value
    assert rows[1].outcome == AuditOutcome.FAILED.value
    assert rows[1].reason_code == "too_large"
    assert str(rows[1].target_id) == huge["id"]


def test_triage_success_records_event_with_revision_target(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _create(client, headers)
    _reset(db)
    _use_triage_client(_ScriptedTriageClient([_payload()]))
    try:
        triaged = client.post(
            f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
            headers=headers,
        )
    finally:
        _clear_triage_override()

    assert triaged.status_code == 200, triaged.text
    [event] = _rows(db)
    assert event.action == AuditAction.TRIAGE_RUN.value
    assert event.target_type == "triage"
    assert event.target_id is not None
    assert event.outcome == AuditOutcome.SUCCEEDED.value
    assert event.reason_code is None


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TriageProviderError("boom"), "provider_error"),
        (TriageTimeoutError("slow"), "timeout"),
    ],
)
def test_triage_failure_records_reason(
    client: TestClient,
    db: Session,
    error: Exception,
    reason: str,
) -> None:
    headers = _headers_for(client, db)
    created = _create(client, headers)
    _reset(db)
    _use_triage_client(_ScriptedTriageClient([error]))
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
            headers=headers,
        )
    finally:
        _clear_triage_override()

    assert response.status_code in (502, 504)
    [event] = _rows(db)
    assert event.action == AuditAction.TRIAGE_RUN.value
    assert event.target_type == "triage"
    assert event.target_id is None
    assert event.outcome == AuditOutcome.FAILED.value
    assert event.reason_code == reason


def test_feedback_set_and_clear_record_events(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _create(client, headers)
    _use_triage_client(_ScriptedTriageClient([_payload()]))
    try:
        client.post(
            f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
            headers=headers,
        )
    finally:
        _clear_triage_override()
    _reset(db)

    rated = client.put(
        f"{settings.API_V1_STR}/conversations/{created['id']}/triage/feedback",
        headers=headers,
        json={"feedback": "helpful"},
    )
    assert rated.status_code == 200
    cleared = client.delete(
        f"{settings.API_V1_STR}/conversations/{created['id']}/triage/feedback",
        headers=headers,
    )
    assert cleared.status_code == 200

    rows = _rows(db)
    assert [row.action for row in rows] == [
        AuditAction.TRIAGE_FEEDBACK_SET.value,
        AuditAction.TRIAGE_FEEDBACK_CLEAR.value,
    ]
    assert all(row.target_type == "triage_feedback" for row in rows)
    assert all(row.target_id is not None for row in rows)
    assert all(row.outcome == AuditOutcome.SUCCEEDED.value for row in rows)


def test_feedback_without_result_records_failure(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _create(client, headers)
    _reset(db)

    response = client.put(
        f"{settings.API_V1_STR}/conversations/{created['id']}/triage/feedback",
        headers=headers,
        json={"feedback": "helpful"},
    )

    assert response.status_code == 409
    [event] = _rows(db)
    assert event.action == AuditAction.TRIAGE_FEEDBACK_SET.value
    assert event.outcome == AuditOutcome.FAILED.value
    assert event.reason_code == "no_triage_result"
    assert event.target_id is None


def test_import_records_created_and_duplicate(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    document = _import_document()
    _reset(db)

    first = _import(client, headers, document)
    second = _import(client, headers, document)

    assert first.status_code == 200
    assert second.status_code == 200
    rows = _rows(db)
    assert [row.action for row in rows] == [
        AuditAction.CONVERSATION_IMPORT.value,
        AuditAction.CONVERSATION_IMPORT.value,
    ]
    assert rows[0].reason_code is None
    assert rows[1].reason_code == "duplicate"
    assert str(rows[0].target_id) == document["conversation"]["id"]


def test_import_failures_record_reasons(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    other_headers = _headers_for(client, db)
    owned = _create(client, other_headers)
    _reset(db)

    invalid = _import(client, headers, b'{"format": "nope"}')
    assert invalid.status_code == 422

    oversized = _import(
        client,
        headers,
        b'{"padding": "' + b"a" * (64 * 1024 + 1024) + b'"}',
    )
    assert oversized.status_code == 413

    conflict = _import(
        client,
        headers,
        _import_document(conversation_id=uuid.UUID(owned["id"])),
    )
    assert conflict.status_code == 409

    rows = _rows(db)
    assert [row.reason_code for row in rows] == [
        "invalid_document",
        "too_large",
        "conflict",
    ]
    assert all(row.outcome == AuditOutcome.FAILED.value for row in rows)
    assert rows[2].target_id is not None


# --- content-free guarantees ----------------------------------------------


def test_event_rows_are_content_free(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    marker = "do-not-leak-this-content"
    created = _create(
        client, headers, title=f"{marker} title", transcript=f"{marker} transcript"
    )
    _use_triage_client(_ScriptedTriageClient([_payload(summary=f"{marker} summary")]))
    try:
        client.post(
            f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
            headers=headers,
        )
    finally:
        _clear_triage_override()

    assert set(AuditEvent.__table__.columns.keys()) == AUDIT_COLUMNS
    for row in _rows(db):
        for value in vars(row).values():
            if isinstance(value, str):
                assert marker not in value


def test_endpoint_is_authorized_and_content_free(
    client: TestClient,
    db: Session,
    superuser_token_headers: dict[str, str],
    normal_user_token_headers: dict[str, str],
) -> None:
    headers = _headers_for(client, db)
    marker = "do-not-leak-this-payload"
    created = _create(
        client, headers, title=f"{marker} title", transcript=f"{marker} transcript"
    )
    _reset(db)
    _create(client, headers, title=f"{marker} second", transcript=f"{marker} body")

    forbidden = client.get(AUDIT_URL, headers=normal_user_token_headers)
    assert forbidden.status_code == 403
    assert "reason_code" not in forbidden.text

    assert client.get(AUDIT_URL).status_code == 401

    response = client.get(AUDIT_URL, headers=superuser_token_headers)
    assert response.status_code == 200
    assert _keys(response.json()) == AUDIT_PAYLOAD_KEYS
    assert marker not in response.text
    assert created["id"] not in response.text


# --- filtering, ordering, pagination --------------------------------------


def test_filter_by_action_and_outcome(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    headers = _headers_for(client, db)
    _reset(db)
    created = _create(client, headers)
    client.put(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=headers,
        json={"title": "Renamed"},
    )

    creates = _events(
        client,
        superuser_token_headers,
        action=AuditAction.CONVERSATION_CREATE.value,
    )
    assert creates["count"] == 1
    assert creates["data"][0]["action"] == "conversation.create"

    successes = _events(client, superuser_token_headers, outcome="succeeded")
    assert successes["count"] == 2

    failures = _events(client, superuser_token_headers, outcome="failed")
    assert failures == {"data": [], "count": 0}


def test_filter_by_date_range_is_half_open(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    from datetime import UTC, datetime, timedelta

    headers = _headers_for(client, db)
    _reset(db)
    before = datetime.now(UTC) - timedelta(seconds=1)
    _create(client, headers, title="Windowed")
    after = datetime.now(UTC) + timedelta(seconds=1)

    assert (
        _events(client, superuser_token_headers, since=before.isoformat())["count"]
        == 1
    )
    assert (
        _events(client, superuser_token_headers, until=after.isoformat())["count"]
        == 1
    )
    assert (
        _events(client, superuser_token_headers, until=before.isoformat())["count"]
        == 0
    )
    assert (
        _events(client, superuser_token_headers, since=after.isoformat())["count"]
        == 0
    )


def test_pagination_and_ordering(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    headers = _headers_for(client, db)
    _reset(db)
    for index in range(3):
        _create(client, headers, title=f"Paged {index}")

    first = _events(client, superuser_token_headers, limit=2)
    second = _events(client, superuser_token_headers, skip=2, limit=2)

    assert first["count"] == 3
    assert len(first["data"]) == 2
    assert len(second["data"]) == 1
    created_at = [row["created_at"] for row in first["data"]]
    assert created_at == sorted(created_at, reverse=True)


# --- audit failure isolation ----------------------------------------------


def test_audit_failure_does_not_undo_create(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = _headers_for(client, db)
    actor = _actor_id(client, headers)
    _reset(db)

    def boom(**kwargs: Any) -> Any:
        raise RuntimeError("audit unavailable")

    # Fail the audit row construction inside the writer's own try/except, so the
    # real best-effort path is exercised rather than bypassed.
    monkeypatch.setattr("app.audit.AuditEvent", boom)

    created = _create(client, headers, title="Survives audit failure")

    assert created["title"] == "Survives audit failure"
    db.expire_all()
    stored = db.get(Conversation, created["id"])
    assert stored is not None
    assert stored.owner_id == actor
    assert _rows(db) == []


def test_audit_failure_does_not_undo_delete(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = _headers_for(client, db)
    created = _create(client, headers, title="Deletes despite audit failure")
    _reset(db)

    def boom(**kwargs: Any) -> Any:
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr("app.audit.AuditEvent", boom)

    deleted = client.delete(
        f"{settings.API_V1_STR}/conversations/{created['id']}", headers=headers
    )

    assert deleted.status_code == 200
    db.expire_all()
    assert db.get(Conversation, created["id"]) is None
    assert _rows(db) == []
