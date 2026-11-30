import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, delete, select

from app import crud
from app.conversation_import import (
    CONVERSATION_ID_UNAVAILABLE,
    INVALID_IMPORT_DOCUMENT,
    MAX_IMPORT_BYTES,
    TOO_LARGE_IMPORT_DOCUMENT,
)
from app.core.config import settings
from app.main import app
from app.models import (
    CONVERSATION_TITLE_MAX_LENGTH,
    CONVERSATION_TRANSCRIPT_MAX_LENGTH,
    Conversation,
    ConversationTriagePublic,
    TriageFeedback,
    TriageRevision,
    TriageUsage,
    TriageUsageOutcome,
    User,
    UserUpdate,
)
from app.triage import (
    TriageClientResponse,
    TriageProviderError,
    TriageTimeoutError,
    get_triage_client,
)
from tests.utils.conversation import create_random_conversation
from tests.utils.user import create_random_user, user_authentication_headers
from tests.utils.utils import random_lower_string


def _headers_for(client: TestClient, db: Session) -> dict[str, str]:
    user = create_random_user(db)
    password = random_lower_string()
    crud.update_user(session=db, db_user=user, user_in=UserUpdate(password=password))
    return user_authentication_headers(
        client=client, email=str(user.email), password=password
    )


def _create_owned(
    client: TestClient, headers: dict[str, str], title: str = "Owned chat"
) -> dict[str, str]:
    response = client.post(
        f"{settings.API_V1_STR}/conversations/",
        headers=headers,
        json={"title": title, "transcript": "Hello there"},
    )
    assert response.status_code == 200
    return response.json()


def test_create_conversation(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    data = {"title": "First chat", "transcript": "Hello there"}
    response = client.post(
        f"{settings.API_V1_STR}/conversations/",
        headers=superuser_token_headers,
        json=data,
    )
    assert response.status_code == 200
    content = response.json()
    assert content["title"] == data["title"]
    assert content["transcript"] == data["transcript"]
    assert content["owner_id"]
    assert content["created_at"]
    assert content["updated_at"]


def test_create_conversation_requires_auth(client: TestClient) -> None:
    response = client.post(
        f"{settings.API_V1_STR}/conversations/",
        json={"title": "No auth", "transcript": "text"},
    )
    assert response.status_code == 401


def test_create_conversation_rejects_empty_fields(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.post(
        f"{settings.API_V1_STR}/conversations/",
        headers=superuser_token_headers,
        json={"title": "", "transcript": ""},
    )
    assert response.status_code == 422


def test_create_conversation_rejects_long_transcript_without_echo(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    secret_marker = "private-transcript-marker"
    transcript = secret_marker * (CONVERSATION_TRANSCRIPT_MAX_LENGTH // 10 + 50)
    assert len(transcript) > CONVERSATION_TRANSCRIPT_MAX_LENGTH
    response = client.post(
        f"{settings.API_V1_STR}/conversations/",
        headers=superuser_token_headers,
        json={"title": "Too long", "transcript": transcript},
    )
    assert response.status_code == 422
    assert secret_marker not in response.text
    assert str(CONVERSATION_TRANSCRIPT_MAX_LENGTH) in response.json()["detail"]


def test_read_conversation(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    created = _create_owned(client, superuser_token_headers)
    response = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=superuser_token_headers,
    )
    assert response.status_code == 200
    content = response.json()
    assert content["title"] == created["title"]
    assert content["transcript"] == created["transcript"]
    assert content["id"] == created["id"]


def test_read_conversation_not_found(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.get(
        f"{settings.API_V1_STR}/conversations/{uuid.uuid4()}",
        headers=superuser_token_headers,
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation not found"


def test_read_conversation_not_enough_permissions(
    client: TestClient, normal_user_token_headers: dict[str, str], db: Session
) -> None:
    conversation = create_random_conversation(db)
    response = client.get(
        f"{settings.API_V1_STR}/conversations/{conversation.id}",
        headers=normal_user_token_headers,
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Not enough permissions"


def test_superuser_cannot_read_other_users_conversation(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    conversation = create_random_conversation(db)
    response = client.get(
        f"{settings.API_V1_STR}/conversations/{conversation.id}",
        headers=superuser_token_headers,
    )
    assert response.status_code == 403


def test_read_conversations_scoped_to_owner(
    client: TestClient, db: Session
) -> None:
    owner_headers = _headers_for(client, db)
    created = client.post(
        f"{settings.API_V1_STR}/conversations/",
        headers=owner_headers,
        json={"title": "Mine", "transcript": "Only mine"},
    )
    assert created.status_code == 200

    other_headers = _headers_for(client, db)
    other = client.get(
        f"{settings.API_V1_STR}/conversations/", headers=other_headers
    )
    assert other.status_code == 200
    assert other.json()["count"] == 0
    assert other.json()["data"] == []

    mine = client.get(f"{settings.API_V1_STR}/conversations/", headers=owner_headers)
    assert mine.status_code == 200
    assert mine.json()["count"] == 1
    assert mine.json()["data"][0]["title"] == "Mine"
    assert "transcript" not in mine.json()["data"][0]


def _create_conversation(
    client: TestClient, headers: dict[str, str], title: str
) -> dict[str, str]:
    response = client.post(
        f"{settings.API_V1_STR}/conversations/",
        headers=headers,
        json={"title": title, "transcript": "Transcript body"},
    )
    assert response.status_code == 200
    return response.json()


def _list(
    client: TestClient,
    headers: dict[str, str],
    *,
    search: str | None = None,
    archived: bool | None = None,
    skip: int = 0,
    limit: int = 100,
    tags: list[str] | None = None,
    has_triage: bool | None = None,
    has_feedback: bool | None = None,
) -> dict:
    params: dict[str, object] = {"skip": skip, "limit": limit}
    if search is not None:
        params["search"] = search
    if archived is not None:
        params["archived"] = archived
    if tags is not None:
        params["tags"] = tags
    if has_triage is not None:
        params["has_triage"] = has_triage
    if has_feedback is not None:
        params["has_feedback"] = has_feedback
    response = client.get(
        f"{settings.API_V1_STR}/conversations/", headers=headers, params=params
    )
    assert response.status_code == 200, response.text
    return response.json()


def _tag_conversation(
    client: TestClient, headers: dict[str, str], conversation_id: str, names: list[str]
) -> None:
    response = client.put(
        f"{settings.API_V1_STR}/conversations/{conversation_id}/tags",
        headers=headers,
        json={"tags": names},
    )
    assert response.status_code == 200, response.text


def test_search_matches_owner_titles_case_insensitively(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    _create_conversation(client, headers, "Invoice dispute")
    _create_conversation(client, headers, "Shipping question")
    _create_conversation(client, headers, "invoice follow up")

    result = _list(client, headers, search="INVOICE")

    titles = [item["title"] for item in result["data"]]
    assert sorted(titles) == ["Invoice dispute", "invoice follow up"]
    assert result["count"] == 2
    assert "transcript" not in result["data"][0]


def test_search_no_match_returns_empty_page_and_zero_count(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    _create_conversation(client, headers, "Billing question")

    result = _list(client, headers, search="nothing matches this")

    assert result["data"] == []
    assert result["count"] == 0


def test_blank_search_behaves_like_no_filter(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    _create_conversation(client, headers, "Alpha")
    _create_conversation(client, headers, "Beta")

    assert _list(client, headers, search="   ")["count"] == 2
    assert _list(client, headers)["count"] == 2


def test_search_treats_wildcards_literally(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    _create_conversation(client, headers, "100% complete")
    _create_conversation(client, headers, "plain title")
    _create_conversation(client, headers, "under_score")

    percent = _list(client, headers, search="100%")
    assert [item["title"] for item in percent["data"]] == ["100% complete"]
    assert percent["count"] == 1

    underscore = _list(client, headers, search="under_")
    assert [item["title"] for item in underscore["data"]] == ["under_score"]
    assert underscore["count"] == 1

    every_title = _list(client, headers, search="%")
    assert every_title["count"] == 1


def test_search_is_scoped_to_the_owner(client: TestClient, db: Session) -> None:
    owner_headers = _headers_for(client, db)
    _create_conversation(client, owner_headers, "Shared secret plan")

    other_headers = _headers_for(client, db)
    _create_conversation(client, other_headers, "Shared secret plan of mine")

    owner_result = _list(client, owner_headers, search="secret")
    assert owner_result["count"] == 1
    assert owner_result["data"][0]["title"] == "Shared secret plan"

    other_result = _list(client, other_headers, search="secret")
    assert other_result["count"] == 1
    assert other_result["data"][0]["title"] == "Shared secret plan of mine"

    _create_conversation(client, other_headers, "Unrelated")
    owner_titles = [
        item["title"] for item in _list(client, owner_headers)["data"]
    ]
    assert all("Unrelated" not in title for title in owner_titles)


def test_tag_filter_matches_a_single_tag(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    tagged = _create_conversation(client, headers, "Tagged chat")
    _create_conversation(client, headers, "Untagged chat")
    _tag_conversation(client, headers, tagged["id"], ["Work"])

    filtered = _list(client, headers, tags=["work"])
    assert filtered["count"] == 1
    assert filtered["data"][0]["title"] == "Tagged chat"
    assert [tag["name"] for tag in filtered["data"][0]["tags"]] == ["work"]

    everything = _list(client, headers)
    assert everything["count"] == 2


def test_tag_filter_requires_every_listed_tag(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    both = _create_conversation(client, headers, "Both tags")
    only_work = _create_conversation(client, headers, "Only work")
    _tag_conversation(client, headers, both["id"], ["work", "urgent"])
    _tag_conversation(client, headers, only_work["id"], ["work"])

    filtered = _list(client, headers, tags=["work", "urgent"])
    assert filtered["count"] == 1
    assert filtered["data"][0]["title"] == "Both tags"

    single = _list(client, headers, tags=["work"])
    assert single["count"] == 2


def test_tag_filter_normalizes_duplicates_and_unknown_names(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    tagged = _create_conversation(client, headers, "Normalized")
    _tag_conversation(client, headers, tagged["id"], ["work"])

    duplicated = _list(client, headers, tags=["WORK", " work "])
    assert duplicated["count"] == 1

    unknown = _list(client, headers, tags=["missing"])
    assert unknown == {"data": [], "count": 0}

    unusable = _list(client, headers, tags=["a" * 40])
    assert unusable == {"data": [], "count": 0}


def test_tag_filter_is_scoped_to_the_owner(
    client: TestClient, db: Session
) -> None:
    owner_headers = _headers_for(client, db)
    other_headers = _headers_for(client, db)
    mine = _create_conversation(client, owner_headers, "Mine")
    _tag_conversation(client, owner_headers, mine["id"], ["shared"])
    theirs = _create_conversation(client, other_headers, "Theirs")
    _tag_conversation(client, other_headers, theirs["id"], ["shared"])

    owner_result = _list(client, owner_headers, tags=["shared"])
    assert owner_result["count"] == 1
    assert owner_result["data"][0]["title"] == "Mine"


def test_tag_filter_composes_with_search_and_archive(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    matching = _create_conversation(client, headers, "Invoice alpha")
    wrong_title = _create_conversation(client, headers, "Shipping alpha")
    _tag_conversation(client, headers, matching["id"], ["work"])
    _tag_conversation(client, headers, wrong_title["id"], ["work"])

    combined = _list(client, headers, tags=["work"], search="invoice")
    assert combined["count"] == 1
    assert combined["data"][0]["title"] == "Invoice alpha"

    response = client.post(
        f"{settings.API_V1_STR}/conversations/{matching['id']}/archive",
        headers=headers,
    )
    assert response.status_code == 200

    active = _list(client, headers, tags=["work"])
    assert active["count"] == 1
    assert active["data"][0]["title"] == "Shipping alpha"

    archived = _list(client, headers, tags=["work"], archived=True)
    assert archived["count"] == 1
    assert archived["data"][0]["title"] == "Invoice alpha"


def test_tag_filter_keeps_the_filtered_pagination_count(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    tagged_ids = []
    for index in range(3):
        conversation = _create_conversation(client, headers, f"Tagged {index}")
        _tag_conversation(client, headers, conversation["id"], ["work"])
        tagged_ids.append(conversation["id"])
    _create_conversation(client, headers, "Untagged")

    page = _list(client, headers, tags=["work"], skip=0, limit=2)
    assert page["count"] == 3
    assert len(page["data"]) == 2
    assert {item["id"] for item in page["data"]}.issubset(set(tagged_ids))


def test_pagination_slices_with_filtered_count(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    for index in range(5):
        _create_conversation(client, headers, f"Paged item {index}")

    first = _list(client, headers, skip=0, limit=2)
    second = _list(client, headers, skip=2, limit=2)

    assert first["count"] == 5
    assert second["count"] == 5
    assert len(first["data"]) == 2
    assert len(second["data"]) == 2
    assert {item["id"] for item in first["data"]}.isdisjoint(
        {item["id"] for item in second["data"]}
    )


def test_pagination_ordering_is_deterministic(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    for index in range(4):
        _create_conversation(client, headers, f"Ordered item {index}")

    full = _list(client, headers, limit=10)["data"]
    again = _list(client, headers, limit=10)["data"]
    assert [item["id"] for item in full] == [item["id"] for item in again]

    page_one = _list(client, headers, skip=0, limit=2)["data"]
    page_two = _list(client, headers, skip=2, limit=2)["data"]
    assert [item["id"] for item in page_one + page_two] == [
        item["id"] for item in full
    ]


def test_search_and_pagination_combine(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    for index in range(4):
        _create_conversation(client, headers, f"Match me {index}")
    _create_conversation(client, headers, "Different subject")

    page = _list(client, headers, search="match me", skip=0, limit=1)
    assert page["count"] == 4
    assert len(page["data"]) == 1


def test_pagination_parameters_are_validated(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    base = f"{settings.API_V1_STR}/conversations/"

    assert client.get(base, headers=headers, params={"limit": 101}).status_code == 422
    assert client.get(base, headers=headers, params={"limit": 0}).status_code == 422
    assert client.get(base, headers=headers, params={"skip": -1}).status_code == 422
    assert (
        client.get(base, headers=headers, params={"search": "x" * 101}).status_code
        == 422
    )


# ---------------------------------------------------------------------------
# Archive and restore
# ---------------------------------------------------------------------------


def _archive_url(conversation_id: str) -> str:
    return f"{settings.API_V1_STR}/conversations/{conversation_id}/archive"


def _restore_url(conversation_id: str) -> str:
    return f"{settings.API_V1_STR}/conversations/{conversation_id}/restore"


def _archive(
    client: TestClient, headers: dict[str, str], conversation_id: str
) -> dict:
    response = client.post(_archive_url(conversation_id), headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _restore(
    client: TestClient, headers: dict[str, str], conversation_id: str
) -> dict:
    response = client.post(_restore_url(conversation_id), headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_archive_sets_archived_at_without_touching_updated_at(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _create_conversation(client, headers, "Archive me")
    assert created["archived_at"] is None

    archived = _archive(client, headers, created["id"])

    assert archived["archived_at"] is not None
    assert archived["updated_at"] == created["updated_at"]
    assert archived["transcript"] == "Transcript body"

    db.expire_all()
    stored = db.get(Conversation, created["id"])
    assert stored is not None
    assert stored.archived_at is not None
    assert stored.transcript == "Transcript body"


def test_archive_is_idempotent(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    created = _create_conversation(client, headers, "Archive twice")

    first = _archive(client, headers, created["id"])
    second = _archive(client, headers, created["id"])

    assert second["archived_at"] == first["archived_at"]


def test_restore_clears_archived_at_and_is_idempotent(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _create_conversation(client, headers, "Restore me")
    _archive(client, headers, created["id"])

    restored = _restore(client, headers, created["id"])
    assert restored["archived_at"] is None
    assert restored["updated_at"] == created["updated_at"]

    again = _restore(client, headers, created["id"])
    assert again["archived_at"] is None

    db.expire_all()
    stored = db.get(Conversation, created["id"])
    assert stored is not None
    assert stored.archived_at is None


def test_default_list_excludes_archived_conversations(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    active = _create_conversation(client, headers, "Active chat")
    archived = _create_conversation(client, headers, "Archived chat")
    _archive(client, headers, archived["id"])

    result = _list(client, headers)

    assert result["count"] == 1
    assert [item["id"] for item in result["data"]] == [active["id"]]
    assert result["data"][0]["archived_at"] is None


def test_archived_list_returns_only_archived_conversations(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    _create_conversation(client, headers, "Active chat")
    archived = _create_conversation(client, headers, "Archived chat")
    _archive(client, headers, archived["id"])

    result = _list(client, headers, archived=True)

    assert result["count"] == 1
    assert [item["id"] for item in result["data"]] == [archived["id"]]
    assert result["data"][0]["archived_at"] is not None
    assert "transcript" not in result["data"][0]

    explicit_active = _list(client, headers, archived=False)
    assert explicit_active["count"] == 1
    assert explicit_active["data"][0]["title"] == "Active chat"


def test_archived_list_is_scoped_to_the_owner(
    client: TestClient, db: Session
) -> None:
    owner_headers = _headers_for(client, db)
    mine = _create_conversation(client, owner_headers, "My archived chat")
    _archive(client, owner_headers, mine["id"])

    other_headers = _headers_for(client, db)
    theirs = _create_conversation(client, other_headers, "Their archived chat")
    _archive(client, other_headers, theirs["id"])

    owner_archived = _list(client, owner_headers, archived=True)
    assert owner_archived["count"] == 1
    assert owner_archived["data"][0]["title"] == "My archived chat"

    other_archived = _list(client, other_headers, archived=True)
    assert other_archived["count"] == 1
    assert other_archived["data"][0]["title"] == "Their archived chat"


def test_search_excludes_archived_by_default_and_matches_when_archived(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    _create_conversation(client, headers, "Invoice active")
    archived = _create_conversation(client, headers, "Invoice archived")
    _archive(client, headers, archived["id"])

    default_search = _list(client, headers, search="invoice")
    assert default_search["count"] == 1
    assert default_search["data"][0]["title"] == "Invoice active"

    archived_search = _list(client, headers, search="invoice", archived=True)
    assert archived_search["count"] == 1
    assert archived_search["data"][0]["title"] == "Invoice archived"


def test_default_detail_hides_archived_conversation(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _create_conversation(client, headers, "Hidden when archived")
    _archive(client, headers, created["id"])

    hidden = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}", headers=headers
    )
    assert hidden.status_code == 404
    assert hidden.json()["detail"] == "Conversation not found"
    assert "Hidden when archived" not in hidden.text

    included = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=headers,
        params={"include_archived": True},
    )
    assert included.status_code == 200
    assert included.json()["title"] == "Hidden when archived"
    assert included.json()["archived_at"] is not None


def test_archived_detail_still_denies_a_non_owner(
    client: TestClient, normal_user_token_headers: dict[str, str], db: Session
) -> None:
    owner_headers = _headers_for(client, db)
    created = _create_conversation(client, owner_headers, "Archived private")
    _archive(client, owner_headers, created["id"])

    response = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=normal_user_token_headers,
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Not enough permissions"
    assert "Archived private" not in response.text


def test_triage_rejects_archived_conversation(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _create_conversation(client, headers, "Cannot triage")
    _archive(client, headers, created["id"])
    _clear_usage(db)
    scripted = ScriptedTriageClient([_triage_payload()])
    _use_triage_client(scripted)
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
            headers=headers,
        )
    finally:
        _clear_triage_override()

    assert response.status_code == 409
    assert response.json()["detail"] == "Conversation is archived"
    assert scripted.calls == 0

    db.expire_all()
    stored = db.get(Conversation, created["id"])
    assert stored is not None
    assert stored.triage_at is None
    assert stored.triage_summary is None
    assert _usage_rows(db) == []


def test_restore_allows_triage_again(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    created = _create_conversation(client, headers, "Triage after restore")
    _archive(client, headers, created["id"])
    _restore(client, headers, created["id"])

    response = client.post(
        f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["summary"] == "Fake triage summary"


def test_export_still_works_for_archived_conversation(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _create_conversation(client, headers, "Export archived")
    _archive(client, headers, created["id"])

    response = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}/export",
        headers=headers,
    )

    assert response.status_code == 200
    assert json.loads(response.content)["conversation"]["title"] == "Export archived"


def test_archive_and_restore_require_owner(
    client: TestClient, db: Session
) -> None:
    owner_headers = _headers_for(client, db)
    created = _create_conversation(client, owner_headers, "Owner only")

    other_headers = _headers_for(client, db)
    assert (
        client.post(_archive_url(created["id"]), headers=other_headers).status_code
        == 403
    )
    assert (
        client.post(_restore_url(created["id"]), headers=other_headers).status_code
        == 403
    )

    db.expire_all()
    stored = db.get(Conversation, created["id"])
    assert stored is not None
    assert stored.archived_at is None


def test_superuser_cannot_archive_another_users_conversation(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    conversation = create_random_conversation(db)

    assert (
        client.post(
            _archive_url(str(conversation.id)), headers=superuser_token_headers
        ).status_code
        == 403
    )
    assert (
        client.post(
            _restore_url(str(conversation.id)), headers=superuser_token_headers
        ).status_code
        == 403
    )


def test_archive_unknown_conversation_returns_404(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    unknown = uuid.uuid4()
    response = client.post(
        _archive_url(str(unknown)), headers=superuser_token_headers
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation not found"

    restored = client.post(
        _restore_url(str(unknown)), headers=superuser_token_headers
    )
    assert restored.status_code == 404


def test_archive_requires_authentication(client: TestClient) -> None:
    unknown = uuid.uuid4()
    assert client.post(_archive_url(str(unknown))).status_code == 401
    assert client.post(_restore_url(str(unknown))).status_code == 401


def test_update_conversation(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    created = _create_owned(client, superuser_token_headers)
    response = client.put(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=superuser_token_headers,
        json={"title": "Updated title"},
    )
    assert response.status_code == 200
    content = response.json()
    assert content["title"] == "Updated title"
    assert content["transcript"] == created["transcript"]
    assert content["updated_at"] >= content["created_at"]


def test_update_conversation_rejects_long_transcript_without_echo(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    created = _create_owned(client, superuser_token_headers)
    secret_marker = "private-transcript-marker"
    transcript = secret_marker * (CONVERSATION_TRANSCRIPT_MAX_LENGTH // 10 + 50)
    response = client.put(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=superuser_token_headers,
        json={"transcript": transcript},
    )
    assert response.status_code == 422
    assert secret_marker not in response.text


def test_update_conversation_not_enough_permissions(
    client: TestClient, normal_user_token_headers: dict[str, str], db: Session
) -> None:
    conversation = create_random_conversation(db)
    response = client.put(
        f"{settings.API_V1_STR}/conversations/{conversation.id}",
        headers=normal_user_token_headers,
        json={"title": "Stolen"},
    )
    assert response.status_code == 403


def test_delete_conversation(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    created = _create_owned(client, superuser_token_headers)
    response = client.delete(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=superuser_token_headers,
    )
    assert response.status_code == 200
    assert response.json()["message"] == "Conversation deleted successfully"
    assert db.get(Conversation, created["id"]) is None


def test_delete_conversation_not_enough_permissions(
    client: TestClient, normal_user_token_headers: dict[str, str], db: Session
) -> None:
    conversation = create_random_conversation(db)
    response = client.delete(
        f"{settings.API_V1_STR}/conversations/{conversation.id}",
        headers=normal_user_token_headers,
    )
    assert response.status_code == 403


def test_conversations_deleted_with_owner(db: Session) -> None:
    conversation = create_random_conversation(db)
    conversation_id = conversation.id
    owner = db.get(User, conversation.owner_id)
    assert owner is not None

    db.delete(owner)
    db.commit()

    assert db.get(Conversation, conversation_id) is None


# ---------------------------------------------------------------------------
# Triage endpoint
# ---------------------------------------------------------------------------

TRIAGE_TRANSCRIPT_MARKER = "do-not-leak-this-transcript"


class ScriptedTriageClient:
    def __init__(
        self,
        responses: list[object],
        *,
        provider: str | None = None,
        model: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        self._responses = responses
        self._metadata = {
            "provider": provider,
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        }
        self.calls = 0

    def request_triage(self, *, transcript: str) -> TriageClientResponse:
        self.calls += 1
        response = self._responses[min(self.calls, len(self._responses)) - 1]
        if isinstance(response, Exception):
            raise response
        return TriageClientResponse(payload=str(response), **self._metadata)


def _triage_payload(**overrides: str) -> str:
    data = {
        "summary": "Customer asks about an invoice",
        "intent": "billing_question",
        "sentiment": "negative",
        "next_action": "Send the invoice",
    }
    data.update(overrides)
    return json.dumps(data)


def _owned_conversation(
    client: TestClient, headers: dict[str, str], transcript: str
) -> dict[str, str]:
    response = client.post(
        f"{settings.API_V1_STR}/conversations/",
        headers=headers,
        json={"title": "Triage me", "transcript": transcript},
    )
    assert response.status_code == 200
    return response.json()


def _use_triage_client(triage_client: object) -> None:
    app.dependency_overrides[get_triage_client] = lambda: triage_client


def _clear_triage_override() -> None:
    app.dependency_overrides.pop(get_triage_client, None)


def test_triage_stores_result_and_timestamp(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    conversation = _owned_conversation(client, superuser_token_headers, "Hello there")
    updated_at_before = conversation["updated_at"]
    _use_triage_client(ScriptedTriageClient([_triage_payload()]))
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        )
    finally:
        _clear_triage_override()

    assert response.status_code == 200
    body = response.json()
    assert body["summary"] == "Customer asks about an invoice"
    assert body["intent"] == "billing_question"
    assert body["sentiment"] == "negative"
    assert body["next_action"] == "Send the invoice"
    assert body["triage_at"]
    ConversationTriagePublic.model_validate(body)

    stored = db.get(Conversation, conversation["id"])
    assert stored is not None
    db.refresh(stored)
    assert stored.triage_summary == "Customer asks about an invoice"
    assert stored.triage_intent == "billing_question"
    assert stored.triage_sentiment == "negative"
    assert stored.triage_next_action == "Send the invoice"
    assert stored.triage_at is not None
    assert stored.updated_at is not None
    assert stored.updated_at.isoformat().replace("+00:00", "Z") == updated_at_before


def test_triage_result_is_readable_on_conversation(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    conversation = _owned_conversation(client, superuser_token_headers, "Hello there")
    _use_triage_client(ScriptedTriageClient([_triage_payload()]))
    try:
        client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        )
    finally:
        _clear_triage_override()

    response = client.get(
        f"{settings.API_V1_STR}/conversations/{conversation['id']}",
        headers=superuser_token_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["triage_summary"] == "Customer asks about an invoice"
    assert body["triage_sentiment"] == "negative"
    assert body["triage_at"]


def test_second_triage_replaces_the_first(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    conversation = _owned_conversation(client, superuser_token_headers, "Hello there")
    _use_triage_client(ScriptedTriageClient([_triage_payload()]))
    try:
        first = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        ).json()

        _use_triage_client(
            ScriptedTriageClient(
                [_triage_payload(summary="A newer summary", sentiment="positive")]
            )
        )
        second = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        ).json()
    finally:
        _clear_triage_override()

    assert second["summary"] == "A newer summary"
    assert second["sentiment"] == "positive"
    assert second["triage_at"] >= first["triage_at"]

    detail = client.get(
        f"{settings.API_V1_STR}/conversations/{conversation['id']}",
        headers=superuser_token_headers,
    ).json()
    assert detail["triage_summary"] == "A newer summary"


def test_triage_retries_once_then_succeeds(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    conversation = _owned_conversation(client, superuser_token_headers, "Hello there")
    scripted = ScriptedTriageClient([TriageProviderError("boom"), _triage_payload()])
    _use_triage_client(scripted)
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        )
    finally:
        _clear_triage_override()

    assert response.status_code == 200
    assert scripted.calls == 2


def test_triage_timeout_returns_504_and_stores_nothing(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    conversation = _owned_conversation(
        client, superuser_token_headers, TRIAGE_TRANSCRIPT_MARKER
    )
    _use_triage_client(ScriptedTriageClient([TriageTimeoutError("slow")]))
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        )
    finally:
        _clear_triage_override()

    assert response.status_code == 504
    assert response.json()["detail"] == "Triage timed out"
    assert TRIAGE_TRANSCRIPT_MARKER not in response.text

    stored = db.get(Conversation, conversation["id"])
    assert stored is not None
    db.refresh(stored)
    assert stored.triage_summary is None
    assert stored.triage_at is None


def test_triage_invalid_payload_returns_502_and_stores_nothing(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    conversation = _owned_conversation(
        client, superuser_token_headers, TRIAGE_TRANSCRIPT_MARKER
    )
    _use_triage_client(ScriptedTriageClient([_triage_payload(sentiment="furious")]))
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        )
    finally:
        _clear_triage_override()

    assert response.status_code == 502
    assert response.json()["detail"] == "Triage provider failed"
    assert TRIAGE_TRANSCRIPT_MARKER not in response.text

    stored = db.get(Conversation, conversation["id"])
    assert stored is not None
    db.refresh(stored)
    assert stored.triage_summary is None


def test_failed_triage_preserves_previous_result(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    conversation = _owned_conversation(client, superuser_token_headers, "Hello there")
    _use_triage_client(ScriptedTriageClient([_triage_payload()]))
    try:
        client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        )
        _use_triage_client(ScriptedTriageClient([TriageProviderError("boom")]))
        failed = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        )
    finally:
        _clear_triage_override()

    assert failed.status_code == 502

    detail = client.get(
        f"{settings.API_V1_STR}/conversations/{conversation['id']}",
        headers=superuser_token_headers,
    ).json()
    assert detail["triage_summary"] == "Customer asks about an invoice"


def test_triage_requires_owner(
    client: TestClient, normal_user_token_headers: dict[str, str], db: Session
) -> None:
    conversation = create_random_conversation(db)
    _use_triage_client(ScriptedTriageClient([_triage_payload()]))
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation.id}/triage",
            headers=normal_user_token_headers,
        )
    finally:
        _clear_triage_override()

    assert response.status_code == 403
    assert response.json()["detail"] == "Not enough permissions"


def test_triage_denies_superuser_on_other_users_conversation(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    conversation = create_random_conversation(db)
    _use_triage_client(ScriptedTriageClient([_triage_payload()]))
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation.id}/triage",
            headers=superuser_token_headers,
        )
    finally:
        _clear_triage_override()

    assert response.status_code == 403


def test_triage_unknown_conversation_returns_404(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    _use_triage_client(ScriptedTriageClient([_triage_payload()]))
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{uuid.uuid4()}/triage",
            headers=superuser_token_headers,
        )
    finally:
        _clear_triage_override()

    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation not found"


def test_triage_requires_auth(client: TestClient) -> None:
    _use_triage_client(ScriptedTriageClient([_triage_payload()]))
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{uuid.uuid4()}/triage"
        )
    finally:
        _clear_triage_override()

    assert response.status_code == 401


def test_default_fake_triage_client_is_used(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    conversation = _owned_conversation(client, superuser_token_headers, "Hello there")
    response = client.post(
        f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
        headers=superuser_token_headers,
    )
    assert response.status_code == 200
    assert response.json()["summary"] == "Fake triage summary"


@pytest.fixture(autouse=True)
def _clear_triage_client_override():
    yield
    _clear_triage_override()


# ---------------------------------------------------------------------------
# Usage accounting
# ---------------------------------------------------------------------------


def _usage_rows(db: Session) -> list[TriageUsage]:
    return list(db.exec(select(TriageUsage)).all())


def _clear_usage(db: Session) -> None:
    """Usage rows outlive the shared session fixture, so start clean."""
    db.exec(delete(TriageUsage))
    db.commit()


def test_triage_success_records_content_free_usage(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    conversation = _owned_conversation(
        client, superuser_token_headers, TRIAGE_TRANSCRIPT_MARKER
    )
    _clear_usage(db)
    _use_triage_client(
        ScriptedTriageClient(
            [_triage_payload()], provider="example-provider", model="example-model"
        )
    )
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        )
    finally:
        _clear_triage_override()
    assert response.status_code == 200

    db.expire_all()
    rows = _usage_rows(db)
    assert len(rows) == 1
    usage = rows[0]
    assert TriageUsageOutcome(usage.outcome) is TriageUsageOutcome.SUCCEEDED
    assert usage.provider == "example-provider"
    assert usage.model == "example-model"
    assert usage.attempts == 1
    assert usage.latency_ms >= 0
    assert usage.input_tokens is None
    assert usage.output_tokens is None
    assert usage.created_at is not None
    assert TRIAGE_TRANSCRIPT_MARKER not in repr(usage.__dict__)
    assert conversation["id"] not in repr(usage.__dict__)


def test_usage_row_has_only_content_free_fields() -> None:
    assert set(TriageUsage.model_fields) == {
        "id",
        "created_at",
        "provider",
        "model",
        "outcome",
        "attempts",
        "latency_ms",
        "input_tokens",
        "output_tokens",
    }


def test_triage_timeout_records_timeout_usage(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    conversation = _owned_conversation(
        client, superuser_token_headers, TRIAGE_TRANSCRIPT_MARKER
    )
    _clear_usage(db)
    _use_triage_client(ScriptedTriageClient([TriageTimeoutError("slow")]))
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        )
    finally:
        _clear_triage_override()
    assert response.status_code == 504

    db.expire_all()
    rows = _usage_rows(db)
    assert len(rows) == 1
    assert TriageUsageOutcome(rows[0].outcome) is TriageUsageOutcome.TIMEOUT
    assert rows[0].attempts == 2
    assert rows[0].input_tokens is None
    assert rows[0].output_tokens is None


def test_triage_invalid_payload_records_invalid_response_usage(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    conversation = _owned_conversation(client, superuser_token_headers, "Hello there")
    _clear_usage(db)
    _use_triage_client(ScriptedTriageClient(["{not json"]))
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        )
    finally:
        _clear_triage_override()
    assert response.status_code == 502

    db.expire_all()
    rows = _usage_rows(db)
    assert len(rows) == 1
    assert TriageUsageOutcome(rows[0].outcome) is TriageUsageOutcome.INVALID_RESPONSE


def test_triage_provider_error_records_provider_error_usage(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    conversation = _owned_conversation(client, superuser_token_headers, "Hello there")
    _clear_usage(db)
    _use_triage_client(ScriptedTriageClient([TriageProviderError("boom")]))
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        )
    finally:
        _clear_triage_override()
    assert response.status_code == 502

    db.expire_all()
    rows = _usage_rows(db)
    assert len(rows) == 1
    assert TriageUsageOutcome(rows[0].outcome) is TriageUsageOutcome.PROVIDER_ERROR


def test_usage_recording_failure_does_not_block_triage(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.routes import conversations as conversations_module

    class ExplodingUsage:
        def __init__(self, **kwargs: object) -> None:
            raise RuntimeError("usage store unavailable")

    monkeypatch.setattr(conversations_module, "TriageUsage", ExplodingUsage)

    conversation = _owned_conversation(client, superuser_token_headers, "Hello there")
    _clear_usage(db)
    _use_triage_client(ScriptedTriageClient([_triage_payload()]))
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}/triage",
            headers=superuser_token_headers,
        )
    finally:
        _clear_triage_override()

    assert response.status_code == 200
    assert response.json()["summary"] == "Customer asks about an invoice"

    stored = db.get(Conversation, conversation["id"])
    assert stored is not None
    db.refresh(stored)
    assert stored.triage_summary == "Customer asks about an invoice"

    db.expire_all()
    assert _usage_rows(db) == []


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

EXPORT_KEYS = {"format", "version", "exported_at", "conversation", "triage"}
EXPORT_CONVERSATION_KEYS = {"id", "title", "transcript", "created_at", "updated_at"}
EXPORT_TRIAGE_KEYS = {"summary", "intent", "sentiment", "next_action", "triage_at"}


def test_export_returns_documented_json_shape(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    created = _create_conversation(client, superuser_token_headers, "Export me")

    response = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}/export",
        headers=superuser_token_headers,
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment;")
    assert f'filename="conversation-{created["id"]}.json"' in disposition

    document = json.loads(response.content)
    assert set(document) == EXPORT_KEYS
    assert document["format"] == "conversation-export"
    assert document["version"] == 1
    assert document["exported_at"]
    assert set(document["conversation"]) == EXPORT_CONVERSATION_KEYS
    assert document["conversation"]["id"] == created["id"]
    assert document["conversation"]["title"] == "Export me"
    assert document["conversation"]["transcript"] == "Transcript body"
    assert document["triage"] is None
    assert "owner_id" not in response.text


def test_export_includes_current_triage_metadata(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    created = _create_conversation(client, superuser_token_headers, "Triaged export")
    triaged = client.post(
        f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
        headers=superuser_token_headers,
    )
    assert triaged.status_code == 200

    response = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}/export",
        headers=superuser_token_headers,
    )
    assert response.status_code == 200
    document = json.loads(response.content)
    assert document["triage"] is not None
    assert set(document["triage"]) == EXPORT_TRIAGE_KEYS
    assert document["triage"]["summary"] == "Fake triage summary"
    assert document["triage"]["sentiment"] == "neutral"
    assert document["triage"]["triage_at"]


def test_export_requires_ownership(client: TestClient, db: Session) -> None:
    owner_headers = _headers_for(client, db)
    created = _create_conversation(client, owner_headers, "Private export")

    other_headers = _headers_for(client, db)
    other = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}/export",
        headers=other_headers,
    )
    assert other.status_code == 403
    assert "Private export" not in other.text


def test_superuser_cannot_export_another_users_conversation(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    conversation = create_random_conversation(db)
    response = client.get(
        f"{settings.API_V1_STR}/conversations/{conversation.id}/export",
        headers=superuser_token_headers,
    )
    assert response.status_code == 403
    assert conversation.transcript not in response.text


def test_export_unknown_conversation_returns_404(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.get(
        f"{settings.API_V1_STR}/conversations/{uuid.uuid4()}/export",
        headers=superuser_token_headers,
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation not found"


def test_export_requires_authentication(client: TestClient) -> None:
    response = client.get(f"{settings.API_V1_STR}/conversations/{uuid.uuid4()}/export")
    assert response.status_code == 401


def test_export_rejects_oversized_document(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    # 20000 emoji characters pass the character limit but exceed the 64 KiB
    # encoded-body cap once serialized as UTF-8.
    transcript = "\U0001F600" * 20_000
    created = client.post(
        f"{settings.API_V1_STR}/conversations/",
        headers=superuser_token_headers,
        json={"title": "Huge export", "transcript": transcript},
    )
    assert created.status_code == 200
    conversation_id = created.json()["id"]

    response = client.get(
        f"{settings.API_V1_STR}/conversations/{conversation_id}/export",
        headers=superuser_token_headers,
    )
    assert response.status_code == 413
    assert response.json()["detail"] == "This conversation is too large to export"
    assert "\U0001F600" not in response.text


def test_export_does_not_mutate_the_conversation(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    created = _create_conversation(client, superuser_token_headers, "Read only")
    client.post(
        f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
        headers=superuser_token_headers,
    )

    before = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=superuser_token_headers,
    ).json()

    export = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}/export",
        headers=superuser_token_headers,
    )
    assert export.status_code == 200

    after = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=superuser_token_headers,
    ).json()
    for field in (
        "title",
        "transcript",
        "created_at",
        "updated_at",
        "triage_summary",
        "triage_at",
    ):
        assert before[field] == after[field]

    db.expire_all()
    stored = db.get(Conversation, created["id"])
    assert stored is not None
    assert stored.transcript == "Transcript body"


# ---------------------------------------------------------------------------
# Triage feedback
# ---------------------------------------------------------------------------


def _triaged_conversation(
    client: TestClient, headers: dict[str, str], title: str
) -> dict[str, str]:
    created = _create_conversation(client, headers, title)
    triaged = client.post(
        f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
        headers=headers,
    )
    assert triaged.status_code == 200
    return created


def _feedback_url(conversation_id: str) -> str:
    return f"{settings.API_V1_STR}/conversations/{conversation_id}/triage/feedback"


def test_set_triage_feedback(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    created = _triaged_conversation(
        client, superuser_token_headers, "Rate this triage"
    )

    response = client.put(
        _feedback_url(created["id"]),
        headers=superuser_token_headers,
        json={"feedback": "helpful"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["feedback"] == "helpful"
    assert body["feedback_at"]

    db.expire_all()
    stored = db.get(Conversation, created["id"])
    assert stored is not None
    assert TriageFeedback(stored.triage_feedback) is TriageFeedback.HELPFUL
    assert stored.triage_feedback_at is not None


def test_replace_triage_feedback(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    created = _triaged_conversation(
        client, superuser_token_headers, "Change my mind"
    )
    client.put(
        _feedback_url(created["id"]),
        headers=superuser_token_headers,
        json={"feedback": "helpful"},
    )

    response = client.put(
        _feedback_url(created["id"]),
        headers=superuser_token_headers,
        json={"feedback": "not_helpful"},
    )
    assert response.status_code == 200
    assert response.json()["feedback"] == "not_helpful"

    db.expire_all()
    stored = db.get(Conversation, created["id"])
    assert stored is not None
    assert TriageFeedback(stored.triage_feedback) is TriageFeedback.NOT_HELPFUL


def test_clear_triage_feedback_is_idempotent(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    created = _triaged_conversation(
        client, superuser_token_headers, "Clear my rating"
    )
    client.put(
        _feedback_url(created["id"]),
        headers=superuser_token_headers,
        json={"feedback": "helpful"},
    )

    first = client.delete(
        _feedback_url(created["id"]), headers=superuser_token_headers
    )
    assert first.status_code == 200
    assert first.json()["feedback"] is None
    assert first.json()["feedback_at"] is None

    second = client.delete(
        _feedback_url(created["id"]), headers=superuser_token_headers
    )
    assert second.status_code == 200
    assert second.json()["feedback"] is None

    db.expire_all()
    stored = db.get(Conversation, created["id"])
    assert stored is not None
    assert stored.triage_feedback is None
    assert stored.triage_feedback_at is None


def test_feedback_requires_a_triage_result(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    created = _create_conversation(
        client, superuser_token_headers, "Never triaged"
    )

    response = client.put(
        _feedback_url(created["id"]),
        headers=superuser_token_headers,
        json={"feedback": "helpful"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "No triage result to rate"

    db.expire_all()
    stored = db.get(Conversation, created["id"])
    assert stored is not None
    assert stored.triage_feedback is None


def test_feedback_rejects_unknown_value(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    created = _triaged_conversation(
        client, superuser_token_headers, "Bad rating"
    )

    response = client.put(
        _feedback_url(created["id"]),
        headers=superuser_token_headers,
        json={"feedback": "amazing"},
    )
    assert response.status_code == 422


def test_feedback_requires_owner(
    client: TestClient, db: Session
) -> None:
    owner_headers = _headers_for(client, db)
    created = _triaged_conversation(client, owner_headers, "Owned rating")

    other_headers = _headers_for(client, db)
    response = client.put(
        _feedback_url(created["id"]),
        headers=other_headers,
        json={"feedback": "helpful"},
    )
    assert response.status_code == 403

    cleared = client.delete(
        _feedback_url(created["id"]), headers=other_headers
    )
    assert cleared.status_code == 403


def test_superuser_cannot_rate_another_users_conversation(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    conversation = create_random_conversation(db)
    response = client.put(
        _feedback_url(str(conversation.id)),
        headers=superuser_token_headers,
        json={"feedback": "helpful"},
    )
    assert response.status_code == 403


def test_feedback_unknown_conversation_returns_404(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.put(
        _feedback_url(str(uuid.uuid4())),
        headers=superuser_token_headers,
        json={"feedback": "helpful"},
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation not found"


def test_feedback_requires_authentication(client: TestClient) -> None:
    response = client.put(
        _feedback_url(str(uuid.uuid4())), json={"feedback": "helpful"}
    )
    assert response.status_code == 401


def test_retriage_clears_feedback_but_transcript_edit_keeps_it(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    created = _triaged_conversation(
        client, superuser_token_headers, "Staleness rules"
    )
    client.put(
        _feedback_url(created["id"]),
        headers=superuser_token_headers,
        json={"feedback": "helpful"},
    )

    edited = client.put(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=superuser_token_headers,
        json={"title": "Renamed only"},
    )
    assert edited.status_code == 200
    assert edited.json()["triage_feedback"] == "helpful"

    retriaged = client.post(
        f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
        headers=superuser_token_headers,
    )
    assert retriaged.status_code == 200

    detail = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=superuser_token_headers,
    ).json()
    assert detail["triage_feedback"] is None
    assert detail["triage_feedback_at"] is None


def test_feedback_does_not_change_the_triage_result_or_usage(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    created = _triaged_conversation(
        client, superuser_token_headers, "Result stays put"
    )
    before = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=superuser_token_headers,
    ).json()

    db.expire_all()
    usage_before = len(_usage_rows(db))

    client.put(
        _feedback_url(created["id"]),
        headers=superuser_token_headers,
        json={"feedback": "not_helpful"},
    )

    after = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}",
        headers=superuser_token_headers,
    ).json()
    for field in (
        "triage_summary",
        "triage_intent",
        "triage_sentiment",
        "triage_next_action",
        "triage_at",
    ):
        assert before[field] == after[field]

    db.expire_all()
    assert len(_usage_rows(db)) == usage_before


# --- conversation import ---------------------------------------------------

IMPORT_URL = f"{settings.API_V1_STR}/conversations/import"
SECRET_MARKER = "SecretTranscriptMarker-"


def _import_document(
    *,
    conversation_id: uuid.UUID | None = None,
    title: str = "Imported chat",
    transcript: str = "Imported transcript",
    created_at: str | None = "2026-11-01T09:00:00+00:00",
    updated_at: str | None = "2026-11-02T09:00:00+00:00",
    triage: dict | None = None,
) -> dict:
    return {
        "format": "conversation-export",
        "version": 1,
        "exported_at": "2026-11-28T10:00:00+00:00",
        "conversation": {
            "id": str(conversation_id or uuid.uuid4()),
            "title": title,
            "transcript": transcript,
            "created_at": created_at,
            "updated_at": updated_at,
        },
        "triage": triage,
    }


def _import(
    client: TestClient,
    headers: dict[str, str],
    document: dict | None = None,
    *,
    content: bytes | None = None,
):
    if content is None:
        content = json.dumps(document).encode("utf-8")
    return client.post(
        IMPORT_URL,
        headers={**headers, "Content-Type": "application/json"},
        content=content,
    )


def _detail(
    client: TestClient, headers: dict[str, str], conversation_id: str
) -> dict:
    response = client.get(
        f"{settings.API_V1_STR}/conversations/{conversation_id}", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_import_creates_conversation_from_document(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation_id = uuid.uuid4()
    document = _import_document(
        conversation_id=conversation_id,
        title="Imported title",
        transcript="Imported transcript body",
    )

    response = _import(client, headers, document)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "created"
    imported = payload["conversation"]
    assert imported["id"] == str(conversation_id)
    assert imported["title"] == "Imported title"
    assert imported["transcript"] == "Imported transcript body"
    assert imported["created_at"].startswith("2026-11-01T09:00:00")
    assert imported["updated_at"].startswith("2026-11-02T09:00:00")
    assert imported["archived_at"] is None
    assert imported["triage_at"] is None
    assert imported["tags"] == []

    listed = _list(client, headers)
    assert listed["count"] == 1
    assert listed["data"][0]["id"] == str(conversation_id)


def test_import_restores_exported_triage_metadata(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    document = _import_document(
        triage={
            "summary": "Customer asks for a refund",
            "intent": "refund_request",
            "sentiment": "negative",
            "next_action": "Check the order status",
            "triage_at": "2026-11-20T12:00:00+00:00",
        }
    )

    response = _import(client, headers, document)

    assert response.status_code == 200, response.text
    detail = _detail(client, headers, response.json()["conversation"]["id"])
    assert detail["triage_summary"] == "Customer asks for a refund"
    assert detail["triage_intent"] == "refund_request"
    assert detail["triage_sentiment"] == "negative"
    assert detail["triage_next_action"] == "Check the order status"
    assert detail["triage_at"].startswith("2026-11-20T12:00:00")
    assert detail["triage_feedback"] is None
    assert detail["triage_feedback_at"] is None


def test_import_with_null_triage_leaves_conversation_untriaged(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    response = _import(client, headers, _import_document(triage=None))

    assert response.status_code == 200, response.text
    detail = _detail(client, headers, response.json()["conversation"]["id"])
    assert detail["triage_at"] is None
    assert detail["triage_summary"] is None


def test_import_defaults_missing_timestamps(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    document = _import_document(created_at=None, updated_at=None)

    response = _import(client, headers, document)

    assert response.status_code == 200, response.text
    imported = response.json()["conversation"]
    assert imported["created_at"]
    assert imported["updated_at"]


def test_export_then_import_round_trip(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    created = _create_conversation(client, headers, "Round trip chat")
    exported = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}/export", headers=headers
    )
    assert exported.status_code == 200
    document = json.loads(exported.content)
    assert (
        client.delete(
            f"{settings.API_V1_STR}/conversations/{created['id']}", headers=headers
        ).status_code
        == 200
    )

    response = _import(client, headers, document)

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "created"
    restored = response.json()["conversation"]
    assert restored["id"] == created["id"]
    assert restored["title"] == created["title"]
    assert restored["transcript"] == created["transcript"]
    assert _list(client, headers)["count"] == 1


def test_duplicate_import_returns_exists_without_new_row(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    document = _import_document()

    first = _import(client, headers, document)
    second = _import(client, headers, document)

    assert first.status_code == 200
    assert first.json()["status"] == "created"
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "exists"
    assert second.json()["conversation"]["id"] == first.json()["conversation"]["id"]
    assert _list(client, headers)["count"] == 1


def test_duplicate_import_does_not_overwrite_stored_conversation(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation_id = uuid.uuid4()
    first = _import(
        client,
        headers,
        _import_document(
            conversation_id=conversation_id, title="Original", transcript="Original body"
        ),
    )
    assert first.status_code == 200

    second = _import(
        client,
        headers,
        _import_document(
            conversation_id=conversation_id, title="Replacement", transcript="New body"
        ),
    )

    assert second.status_code == 200
    assert second.json()["status"] == "exists"
    detail = _detail(client, headers, str(conversation_id))
    assert detail["title"] == "Original"
    assert detail["transcript"] == "Original body"


def test_import_rejects_owner_id_in_conversation_block(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    document = _import_document(transcript=f"{SECRET_MARKER}body")
    document["conversation"]["owner_id"] = str(uuid.uuid4())

    response = _import(client, headers, document)

    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_IMPORT_DOCUMENT
    assert SECRET_MARKER not in response.text
    assert _list(client, headers)["count"] == 0


def test_import_rejects_top_level_identity_fields(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    for field in ("owner_id", "user_id", "owner"):
        document = _import_document()
        document[field] = str(uuid.uuid4())
        response = _import(client, headers, document)
        assert response.status_code == 422, field
        assert response.json()["detail"] == INVALID_IMPORT_DOCUMENT
    assert _list(client, headers)["count"] == 0


def test_import_rejects_unsupported_metadata(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    document = _import_document()
    document["conversation"]["tags"] = ["work"]

    response = _import(client, headers, document)

    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_IMPORT_DOCUMENT


def test_import_rejects_missing_fields(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    document = _import_document()
    del document["exported_at"]

    response = _import(client, headers, document)

    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_IMPORT_DOCUMENT


def test_import_rejects_unknown_format(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    document = _import_document()
    document["format"] = "conversation-bundle"

    response = _import(client, headers, document)

    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_IMPORT_DOCUMENT


def test_import_rejects_unknown_version(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    document = _import_document()
    document["version"] = 2

    response = _import(client, headers, document)

    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_IMPORT_DOCUMENT


def test_import_rejects_malformed_json(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)

    response = _import(client, headers, content=f'{{"transcript": "{SECRET_MARKER}'.encode())

    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_IMPORT_DOCUMENT
    assert SECRET_MARKER not in response.text


def test_import_rejects_empty_body(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)

    response = _import(client, headers, content=b"")

    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_IMPORT_DOCUMENT


def test_import_rejects_over_long_transcript_without_echo(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    document = _import_document(
        transcript=f"{SECRET_MARKER}" + "x" * CONVERSATION_TRANSCRIPT_MAX_LENGTH
    )

    response = _import(client, headers, document)

    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_IMPORT_DOCUMENT
    assert SECRET_MARKER not in response.text
    assert _list(client, headers)["count"] == 0


def test_import_rejects_over_long_title(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    document = _import_document(title="t" * (CONVERSATION_TITLE_MAX_LENGTH + 1))

    response = _import(client, headers, document)

    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_IMPORT_DOCUMENT


def test_import_rejects_oversized_body(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    document = _import_document()
    document["padding"] = "a" * (MAX_IMPORT_BYTES + 1024)

    response = _import(client, headers, document)

    assert response.status_code == 413
    assert response.json()["detail"] == TOO_LARGE_IMPORT_DOCUMENT
    assert _list(client, headers)["count"] == 0


def test_import_rejects_invalid_sentiment(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)
    document = _import_document(
        triage={
            "summary": "Summary",
            "intent": "question",
            "sentiment": "ecstatic",
            "next_action": "Reply",
            "triage_at": "2026-11-20T12:00:00+00:00",
        }
    )

    response = _import(client, headers, document)

    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_IMPORT_DOCUMENT


def test_import_rejects_invalid_timestamps(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    document = _import_document(created_at="not-a-timestamp")

    response = _import(client, headers, document)

    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_IMPORT_DOCUMENT


def test_import_refuses_another_users_conversation_id(
    client: TestClient, db: Session
) -> None:
    owner_headers = _headers_for(client, db)
    other_headers = _headers_for(client, db)
    owned = _create_conversation(client, owner_headers, "Owner chat")

    response = _import(
        client,
        other_headers,
        _import_document(
            conversation_id=uuid.UUID(owned["id"]),
            title="Hijacked",
            transcript="Hijacked body",
        ),
    )

    assert response.status_code == 409
    assert response.json()["detail"] == CONVERSATION_ID_UNAVAILABLE
    assert "Hijacked" not in response.text
    assert _detail(client, owner_headers, owned["id"])["title"] == "Owner chat"
    assert _list(client, other_headers)["count"] == 0


def test_import_requires_authentication(client: TestClient) -> None:
    response = client.post(
        IMPORT_URL,
        headers={"Content-Type": "application/json"},
        content=json.dumps(_import_document()).encode("utf-8"),
    )
    assert response.status_code == 401


def test_import_creates_no_tags_or_usage_rows(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    usage_before = len(_usage_rows(db))

    response = _import(client, headers, _import_document())

    assert response.status_code == 200, response.text
    assert response.json()["conversation"]["tags"] == []
    tags = client.get(f"{settings.API_V1_STR}/tags/", headers=headers)
    assert tags.status_code == 200
    assert tags.json()["count"] == 0
    db.expire_all()
    assert len(_usage_rows(db)) == usage_before


# --- triage revision history -----------------------------------------------

REVISION_COLUMNS = {
    "id",
    "conversation_id",
    "revision_number",
    "is_current",
    "summary",
    "intent",
    "sentiment",
    "next_action",
    "provider",
    "model",
    "triaged_at",
    "feedback",
    "feedback_at",
}


def _history(
    client: TestClient, headers: dict[str, str], conversation_id: str
) -> dict:
    response = client.get(
        f"{settings.API_V1_STR}/conversations/{conversation_id}/triage/history",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _revisions(db: Session, conversation_id: str) -> list[TriageRevision]:
    db.expire_all()
    return list(
        db.exec(
            select(TriageRevision)
            .where(TriageRevision.conversation_id == conversation_id)
            .order_by(TriageRevision.revision_number)
        ).all()
    )


def test_first_triage_creates_current_revision(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _triaged_conversation(client, headers, "First revision")

    history = _history(client, headers, created["id"])

    assert history["count"] == 1
    revision = history["data"][0]
    assert revision["revision_number"] == 1
    assert revision["is_current"] is True
    assert revision["summary"] == "Fake triage summary"
    assert revision["feedback"] is None
    assert revision["feedback_at"] is None
    assert revision["triaged_at"]

    detail = _detail(client, headers, created["id"])
    assert detail["triage_summary"] == revision["summary"]

    stored = _revisions(db, created["id"])[0]
    assert stored.provider == "fake"
    assert stored.model == "fake-deterministic"


def test_second_triage_appends_revision_and_moves_current_pointer(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _create_conversation(client, headers, "Two revisions")
    _use_triage_client(
        ScriptedTriageClient([_triage_payload(summary="First summary")])
    )
    try:
        first = client.post(
            f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
            headers=headers,
        )
        assert first.status_code == 200
        _use_triage_client(
            ScriptedTriageClient(
                [_triage_payload(summary="Second summary", sentiment="positive")]
            )
        )
        second = client.post(
            f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
            headers=headers,
        )
        assert second.status_code == 200
    finally:
        _clear_triage_override()

    history = _history(client, headers, created["id"])
    assert history["count"] == 2
    assert [item["revision_number"] for item in history["data"]] == [2, 1]
    assert history["data"][0]["summary"] == "Second summary"
    assert history["data"][0]["is_current"] is True
    assert history["data"][1]["summary"] == "First summary"
    assert history["data"][1]["is_current"] is False

    revisions = _revisions(db, created["id"])
    assert [revision.is_current for revision in revisions] == [False, True]


def test_exactly_one_current_revision_per_conversation(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _triaged_conversation(client, headers, "Current pointer")
    retriaged = client.post(
        f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
        headers=headers,
    )
    assert retriaged.status_code == 200

    current = [
        revision
        for revision in _revisions(db, created["id"])
        if revision.is_current
    ]
    assert len(current) == 1
    assert current[0].revision_number == 2


def test_revision_rows_store_metadata_only(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _owned_conversation(client, headers, TRIAGE_TRANSCRIPT_MARKER)
    triaged = client.post(
        f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
        headers=headers,
    )
    assert triaged.status_code == 200

    assert set(TriageRevision.__table__.columns.keys()) == REVISION_COLUMNS
    revisions = _revisions(db, created["id"])
    assert revisions
    for revision in revisions:
        for value in vars(revision).values():
            if isinstance(value, str):
                assert TRIAGE_TRANSCRIPT_MARKER not in value


def test_history_is_owner_only(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    owner_headers = _headers_for(client, db)
    other_headers = _headers_for(client, db)
    created = _triaged_conversation(client, owner_headers, "Private history")
    url = f"{settings.API_V1_STR}/conversations/{created['id']}/triage/history"

    assert client.get(url, headers=other_headers).status_code == 403
    assert client.get(url, headers=superuser_token_headers).status_code in (403, 404)
    assert client.get(url).status_code == 401
    unknown = client.get(
        f"{settings.API_V1_STR}/conversations/{uuid.uuid4()}/triage/history",
        headers=owner_headers,
    )
    assert unknown.status_code == 404


def test_history_is_empty_for_untriaged_conversation(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _create_conversation(client, headers, "Never triaged")

    history = _history(client, headers, created["id"])

    assert history == {"data": [], "count": 0}


def test_failed_triage_appends_no_revision(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _create_conversation(client, headers, "Failed triage")
    _use_triage_client(
        ScriptedTriageClient([TriageProviderError("boom")])
    )
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
            headers=headers,
        )
    finally:
        _clear_triage_override()

    assert response.status_code == 502
    assert _revisions(db, created["id"]) == []
    assert _history(client, headers, created["id"]) == {"data": [], "count": 0}


def test_failed_retriage_keeps_previous_current_revision(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _triaged_conversation(client, headers, "Failed retriage")
    _use_triage_client(ScriptedTriageClient([TriageProviderError("boom")]))
    try:
        response = client.post(
            f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
            headers=headers,
        )
    finally:
        _clear_triage_override()

    assert response.status_code == 502
    history = _history(client, headers, created["id"])
    assert history["count"] == 1
    assert history["data"][0]["revision_number"] == 1
    assert history["data"][0]["is_current"] is True


def test_feedback_attaches_to_the_current_revision(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _triaged_conversation(client, headers, "Rate the revision")

    response = client.put(
        _feedback_url(created["id"]),
        headers=headers,
        json={"feedback": "helpful"},
    )
    assert response.status_code == 200

    history = _history(client, headers, created["id"])
    assert history["data"][0]["feedback"] == "helpful"
    assert history["data"][0]["feedback_at"]
    assert _detail(client, headers, created["id"])["triage_feedback"] == "helpful"
    revisions = _revisions(db, created["id"])
    assert revisions[0].feedback == "helpful"


def test_retriage_keeps_old_feedback_on_the_old_revision(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _triaged_conversation(client, headers, "Archived rating")
    first_rating = client.put(
        _feedback_url(created["id"]),
        headers=headers,
        json={"feedback": "not_helpful"},
    )
    assert first_rating.status_code == 200

    retriaged = client.post(
        f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
        headers=headers,
    )
    assert retriaged.status_code == 200

    history = _history(client, headers, created["id"])
    assert history["count"] == 2
    newest, oldest = history["data"]
    assert newest["revision_number"] == 2
    assert newest["is_current"] is True
    assert newest["feedback"] is None
    assert oldest["revision_number"] == 1
    assert oldest["is_current"] is False
    assert oldest["feedback"] == "not_helpful"

    detail = _detail(client, headers, created["id"])
    assert detail["triage_feedback"] is None


def test_clear_feedback_clears_only_the_current_revision(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _triaged_conversation(client, headers, "Clear current only")
    client.put(
        _feedback_url(created["id"]),
        headers=headers,
        json={"feedback": "helpful"},
    )
    retriaged = client.post(
        f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
        headers=headers,
    )
    assert retriaged.status_code == 200
    client.put(
        _feedback_url(created["id"]),
        headers=headers,
        json={"feedback": "not_helpful"},
    )

    cleared = client.delete(_feedback_url(created["id"]), headers=headers)
    assert cleared.status_code == 200

    history = _history(client, headers, created["id"])
    assert history["data"][0]["feedback"] is None
    assert history["data"][1]["revision_number"] == 1
    assert history["data"][1]["feedback"] == "helpful"
    assert _detail(client, headers, created["id"])["triage_feedback"] is None


def test_feedback_backfills_a_missing_current_revision(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _triaged_conversation(client, headers, "Legacy projection")
    # Simulate a projection written before the history table existed.
    db.execute(
        delete(TriageRevision).where(
            TriageRevision.conversation_id == created["id"]
        )
    )
    db.commit()
    db.expire_all()
    assert _revisions(db, created["id"]) == []

    response = client.put(
        _feedback_url(created["id"]),
        headers=headers,
        json={"feedback": "helpful"},
    )

    assert response.status_code == 200
    history = _history(client, headers, created["id"])
    assert history["count"] == 1
    assert history["data"][0]["revision_number"] == 1
    assert history["data"][0]["is_current"] is True
    assert history["data"][0]["feedback"] == "helpful"


def test_revision_numbers_start_at_one_per_conversation(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    first = _triaged_conversation(client, headers, "First conversation")
    second = _triaged_conversation(client, headers, "Second conversation")

    for conversation in (first, second):
        history = _history(client, headers, conversation["id"])
        assert [item["revision_number"] for item in history["data"]] == [1]


def test_deleting_a_conversation_removes_its_revisions(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _triaged_conversation(client, headers, "Delete the history")
    assert len(_revisions(db, created["id"])) == 1

    deleted = client.delete(
        f"{settings.API_V1_STR}/conversations/{created['id']}", headers=headers
    )

    assert deleted.status_code == 200
    assert _revisions(db, created["id"]) == []


def test_import_with_triage_creates_the_first_revision(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    document = _import_document(
        triage={
            "summary": "Imported summary",
            "intent": "billing_question",
            "sentiment": "negative",
            "next_action": "Send the invoice",
            "triage_at": "2026-11-20T12:00:00+00:00",
        }
    )

    imported = _import(client, headers, document)

    assert imported.status_code == 200, imported.text
    history = _history(client, headers, imported.json()["conversation"]["id"])
    assert history["count"] == 1
    assert history["data"][0]["revision_number"] == 1
    assert history["data"][0]["is_current"] is True
    assert history["data"][0]["summary"] == "Imported summary"
    assert history["data"][0]["feedback"] is None

    stored = _revisions(db, imported.json()["conversation"]["id"])[0]
    assert stored.provider is None
    assert stored.model is None


def test_import_without_triage_creates_no_revision(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    imported = _import(client, headers, _import_document(triage=None))

    assert imported.status_code == 200
    assert _history(client, headers, imported.json()["conversation"]["id"]) == {
        "data": [],
        "count": 0,
    }


def test_export_still_reports_the_current_triage_result(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    created = _triaged_conversation(client, headers, "Export current")
    retriaged = client.post(
        f"{settings.API_V1_STR}/conversations/{created['id']}/triage",
        headers=headers,
    )
    assert retriaged.status_code == 200

    exported = client.get(
        f"{settings.API_V1_STR}/conversations/{created['id']}/export", headers=headers
    )

    assert exported.status_code == 200
    document = json.loads(exported.content)
    assert document["version"] == 1
    assert document["triage"]["summary"] == "Fake triage summary"
    assert "history" not in document


# --- has_triage filter -----------------------------------------------------


def _triage(client: TestClient, headers: dict[str, str], conversation_id: str) -> None:
    response = client.post(
        f"{settings.API_V1_STR}/conversations/{conversation_id}/triage",
        headers=headers,
    )
    assert response.status_code == 200, response.text


def test_has_triage_true_returns_triaged_conversations(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    triaged = _create_conversation(client, headers, "Triaged")
    _create_conversation(client, headers, "Untriaged")
    _triage(client, headers, triaged["id"])

    filtered = _list(client, headers, has_triage=True)

    assert filtered["count"] == 1
    assert [item["title"] for item in filtered["data"]] == ["Triaged"]


def test_has_triage_false_returns_untriaged_conversations(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    triaged = _create_conversation(client, headers, "Triaged")
    _create_conversation(client, headers, "Untriaged")
    _triage(client, headers, triaged["id"])

    filtered = _list(client, headers, has_triage=False)

    assert filtered["count"] == 1
    assert [item["title"] for item in filtered["data"]] == ["Untriaged"]


def test_has_triage_omitted_returns_all(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    triaged = _create_conversation(client, headers, "Triaged")
    _create_conversation(client, headers, "Untriaged")
    _triage(client, headers, triaged["id"])

    everything = _list(client, headers)

    assert everything["count"] == 2
    assert {item["title"] for item in everything["data"]} == {
        "Triaged",
        "Untriaged",
    }


def test_has_triage_composes_with_search_archived_and_tags(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    matching = _create_conversation(client, headers, "Invoice triaged")
    wrong_title = _create_conversation(client, headers, "Shipping triaged")
    untriaged = _create_conversation(client, headers, "Invoice untriaged")
    _tag_conversation(client, headers, matching["id"], ["work"])
    _tag_conversation(client, headers, wrong_title["id"], ["work"])
    _triage(client, headers, matching["id"])
    _triage(client, headers, wrong_title["id"])

    combined = _list(
        client, headers, has_triage=True, search="invoice", tags=["work"]
    )
    assert combined["count"] == 1
    assert combined["data"][0]["title"] == "Invoice triaged"

    assert (
        client.post(
            f"{settings.API_V1_STR}/conversations/{matching['id']}/archive",
            headers=headers,
        ).status_code
        == 200
    )

    active = _list(client, headers, has_triage=True, tags=["work"])
    assert [item["title"] for item in active["data"]] == ["Shipping triaged"]

    archived = _list(client, headers, has_triage=True, archived=True, tags=["work"])
    assert [item["title"] for item in archived["data"]] == ["Invoice triaged"]

    untriaged_tagged = _list(client, headers, has_triage=False, tags=["work"])
    assert untriaged_tagged["count"] == 0
    assert untriaged["id"] not in {item["id"] for item in combined["data"]}


def test_has_triage_is_scoped_to_the_owner(
    client: TestClient, db: Session
) -> None:
    owner_headers = _headers_for(client, db)
    other_headers = _headers_for(client, db)
    mine = _create_conversation(client, owner_headers, "Mine triaged")
    theirs = _create_conversation(client, other_headers, "Theirs triaged")
    _triage(client, owner_headers, mine["id"])
    _triage(client, other_headers, theirs["id"])

    filtered = _list(client, owner_headers, has_triage=True)

    assert filtered["count"] == 1
    assert filtered["data"][0]["title"] == "Mine triaged"
    assert theirs["id"] not in {item["id"] for item in filtered["data"]}


def test_has_triage_keeps_filtered_pagination_count(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    for index in range(3):
        conversation = _create_conversation(client, headers, f"Triaged {index}")
        _triage(client, headers, conversation["id"])
    _create_conversation(client, headers, "Untriaged")

    page = _list(client, headers, has_triage=True, skip=0, limit=2)

    assert page["count"] == 3
    assert len(page["data"]) == 2


def test_has_triage_counts_superseded_revisions_as_triaged(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation = _create_conversation(client, headers, "Retriaged")
    _triage(client, headers, conversation["id"])
    _triage(client, headers, conversation["id"])

    filtered = _list(client, headers, has_triage=True)

    assert filtered["count"] == 1
    assert filtered["data"][0]["title"] == "Retriaged"


def test_has_triage_rejects_invalid_value(client: TestClient, db: Session) -> None:
    headers = _headers_for(client, db)

    response = client.get(
        f"{settings.API_V1_STR}/conversations/",
        headers=headers,
        params={"has_triage": "maybe"},
    )

    assert response.status_code == 422


# --- has_feedback filter ---------------------------------------------------


def _rate(
    client: TestClient, headers: dict[str, str], conversation_id: str, value: str
) -> None:
    response = client.put(
        _feedback_url(conversation_id), headers=headers, json={"feedback": value}
    )
    assert response.status_code == 200, response.text


def test_has_feedback_true_returns_rated_conversations(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    rated = _create_conversation(client, headers, "Rated")
    unrated = _create_conversation(client, headers, "Unrated")
    _triage(client, headers, rated["id"])
    _triage(client, headers, unrated["id"])
    _rate(client, headers, rated["id"], "helpful")

    filtered = _list(client, headers, has_feedback=True)

    assert filtered["count"] == 1
    assert [item["title"] for item in filtered["data"]] == ["Rated"]


def test_has_feedback_false_returns_unrated_and_untriaged(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    rated = _create_conversation(client, headers, "Rated")
    triaged_unrated = _create_conversation(client, headers, "Triaged unrated")
    _create_conversation(client, headers, "Never triaged")
    _triage(client, headers, rated["id"])
    _triage(client, headers, triaged_unrated["id"])
    _rate(client, headers, rated["id"], "not_helpful")

    filtered = _list(client, headers, has_feedback=False)

    assert filtered["count"] == 2
    assert {item["title"] for item in filtered["data"]} == {
        "Triaged unrated",
        "Never triaged",
    }


def test_has_feedback_omitted_returns_all(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    rated = _create_conversation(client, headers, "Rated")
    _create_conversation(client, headers, "Unrated")
    _triage(client, headers, rated["id"])
    _rate(client, headers, rated["id"], "helpful")

    everything = _list(client, headers)

    assert everything["count"] == 2
    assert {item["title"] for item in everything["data"]} == {"Rated", "Unrated"}


def test_has_feedback_composes_with_has_triage(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    rated = _create_conversation(client, headers, "Rated")
    triaged_unrated = _create_conversation(client, headers, "Triaged unrated")
    _triage(client, headers, rated["id"])
    _triage(client, headers, triaged_unrated["id"])
    _rate(client, headers, rated["id"], "helpful")

    # Feedback implies a revision, so this combination can never match.
    impossible = _list(client, headers, has_feedback=True, has_triage=False)
    assert impossible == {"data": [], "count": 0}

    unrated_triaged = _list(client, headers, has_feedback=False, has_triage=True)
    assert unrated_triaged["count"] == 1
    assert unrated_triaged["data"][0]["title"] == "Triaged unrated"


def test_has_feedback_composes_with_search_archived_and_tags(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    matching = _create_conversation(client, headers, "Invoice rated")
    wrong_title = _create_conversation(client, headers, "Shipping rated")
    _tag_conversation(client, headers, matching["id"], ["work"])
    _tag_conversation(client, headers, wrong_title["id"], ["work"])
    _triage(client, headers, matching["id"])
    _triage(client, headers, wrong_title["id"])
    _rate(client, headers, matching["id"], "helpful")
    _rate(client, headers, wrong_title["id"], "helpful")

    combined = _list(
        client, headers, has_feedback=True, search="invoice", tags=["work"]
    )
    assert combined["count"] == 1
    assert combined["data"][0]["title"] == "Invoice rated"

    assert (
        client.post(
            f"{settings.API_V1_STR}/conversations/{matching['id']}/archive",
            headers=headers,
        ).status_code
        == 200
    )

    active = _list(client, headers, has_feedback=True, tags=["work"])
    assert [item["title"] for item in active["data"]] == ["Shipping rated"]

    archived = _list(client, headers, has_feedback=True, archived=True, tags=["work"])
    assert [item["title"] for item in archived["data"]] == ["Invoice rated"]


def test_has_feedback_is_scoped_to_the_owner(
    client: TestClient, db: Session
) -> None:
    owner_headers = _headers_for(client, db)
    other_headers = _headers_for(client, db)
    mine = _create_conversation(client, owner_headers, "Mine rated")
    theirs = _create_conversation(client, other_headers, "Theirs rated")
    _triage(client, owner_headers, mine["id"])
    _triage(client, other_headers, theirs["id"])
    _rate(client, owner_headers, mine["id"], "helpful")
    _rate(client, other_headers, theirs["id"], "helpful")

    filtered = _list(client, owner_headers, has_feedback=True)

    assert filtered["count"] == 1
    assert filtered["data"][0]["title"] == "Mine rated"
    assert theirs["id"] not in {item["id"] for item in filtered["data"]}


def test_has_feedback_keeps_filtered_pagination_count(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    for index in range(3):
        conversation = _create_conversation(client, headers, f"Rated {index}")
        _triage(client, headers, conversation["id"])
        _rate(client, headers, conversation["id"], "helpful")
    _create_conversation(client, headers, "Unrated")

    page = _list(client, headers, has_feedback=True, skip=0, limit=2)

    assert page["count"] == 3
    assert len(page["data"]) == 2


def test_has_feedback_counts_archived_revision_ratings(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation = _create_conversation(client, headers, "Rated then retriaged")
    _triage(client, headers, conversation["id"])
    _rate(client, headers, conversation["id"], "helpful")
    # Re-triage archives the rating on the superseded revision and leaves the
    # new current revision unrated; the conversation still has feedback.
    _triage(client, headers, conversation["id"])

    filtered = _list(client, headers, has_feedback=True)

    assert filtered["count"] == 1
    assert filtered["data"][0]["title"] == "Rated then retriaged"


def test_has_feedback_follows_cleared_feedback(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation = _create_conversation(client, headers, "Cleared rating")
    _triage(client, headers, conversation["id"])
    _rate(client, headers, conversation["id"], "helpful")
    assert _list(client, headers, has_feedback=True)["count"] == 1

    cleared = client.delete(
        _feedback_url(conversation["id"]), headers=headers
    )
    assert cleared.status_code == 200

    assert _list(client, headers, has_feedback=True)["count"] == 0
    assert _list(client, headers, has_feedback=False)["count"] == 1


def test_has_feedback_rejects_invalid_value(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)

    response = client.get(
        f"{settings.API_V1_STR}/conversations/",
        headers=headers,
        params={"has_feedback": "maybe"},
    )

    assert response.status_code == 422
