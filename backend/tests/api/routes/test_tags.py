import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import crud
from app.core.config import settings
from app.models import (
    MAX_TAGS_PER_CONVERSATION,
    TAG_NAME_MAX_LENGTH,
    Tag,
    UserUpdate,
)
from app.tags import INVALID_TAG_NAME, TOO_MANY_TAGS
from tests.utils.user import create_random_user, user_authentication_headers
from tests.utils.utils import random_lower_string


def _headers_for(client: TestClient, db: Session) -> dict[str, str]:
    user = create_random_user(db)
    password = random_lower_string()
    crud.update_user(session=db, db_user=user, user_in=UserUpdate(password=password))
    return user_authentication_headers(
        client=client, email=str(user.email), password=password
    )


def _user_id(client: TestClient, headers: dict[str, str]) -> uuid.UUID:
    response = client.get(f"{settings.API_V1_STR}/users/me", headers=headers)
    assert response.status_code == 200
    return uuid.UUID(response.json()["id"])


def _create_owned(
    client: TestClient,
    headers: dict[str, str],
    title: str = "Owned chat",
    transcript: str = "Hello there",
) -> dict:
    response = client.post(
        f"{settings.API_V1_STR}/conversations/",
        headers=headers,
        json={"title": title, "transcript": transcript},
    )
    assert response.status_code == 200
    return response.json()


def _create_tag(
    client: TestClient, headers: dict[str, str], name: str
) -> dict:
    response = client.post(
        f"{settings.API_V1_STR}/tags/", headers=headers, json={"name": name}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _set_tags(
    client: TestClient, headers: dict[str, str], conversation_id: str, names: list[str]
):
    return client.put(
        f"{settings.API_V1_STR}/conversations/{conversation_id}/tags",
        headers=headers,
        json={"tags": names},
    )


def _list_tags(client: TestClient, headers: dict[str, str]) -> dict:
    response = client.get(f"{settings.API_V1_STR}/tags/", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _list_conversations(
    client: TestClient, headers: dict[str, str], **params
) -> dict:
    response = client.get(
        f"{settings.API_V1_STR}/conversations/", headers=headers, params=params
    )
    assert response.status_code == 200, response.text
    return response.json()


# --- tag normalization -----------------------------------------------------


def test_create_tag_normalizes_case_and_whitespace(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    response = client.post(
        f"{settings.API_V1_STR}/tags/", headers=headers, json={"name": "  Team   Work "}
    )
    assert response.status_code == 200
    assert response.json()["name"] == "team work"
    stored = db.exec(select(Tag).where(Tag.name == "team work")).first()
    assert stored is not None


def test_create_tag_accepts_exactly_max_length(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    name = "a" * TAG_NAME_MAX_LENGTH
    response = client.post(
        f"{settings.API_V1_STR}/tags/", headers=headers, json={"name": name}
    )
    assert response.status_code == 200
    assert response.json()["name"] == name


def test_create_tag_rejects_over_long_name_without_echo(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    submitted = "z" * (TAG_NAME_MAX_LENGTH + 1)
    response = client.post(
        f"{settings.API_V1_STR}/tags/", headers=headers, json={"name": submitted}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_TAG_NAME
    assert submitted not in response.text


def test_create_tag_rejects_blank_name_without_echo(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    response = client.post(
        f"{settings.API_V1_STR}/tags/", headers=headers, json={"name": "   "}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_TAG_NAME


def test_create_tag_rejects_control_characters(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    response = client.post(
        f"{settings.API_V1_STR}/tags/", headers=headers, json={"name": "line\nbreak"}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_TAG_NAME


def test_create_tag_rejects_duplicate_normalized_name(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    _create_tag(client, headers, "Work")
    response = client.post(
        f"{settings.API_V1_STR}/tags/", headers=headers, json={"name": "  work "}
    )
    assert response.status_code == 409


def test_same_tag_name_is_allowed_for_different_owners(
    client: TestClient, db: Session
) -> None:
    headers_a = _headers_for(client, db)
    headers_b = _headers_for(client, db)
    tag_a = _create_tag(client, headers_a, "shared")
    tag_b = _create_tag(client, headers_b, "shared")
    assert tag_a["id"] != tag_b["id"]
    assert _user_id(client, headers_a) != _user_id(client, headers_b)


def test_create_tag_requires_authentication(client: TestClient) -> None:
    response = client.post(f"{settings.API_V1_STR}/tags/", json={"name": "work"})
    assert response.status_code == 401


# --- tag listing -----------------------------------------------------------


def test_list_tags_is_owner_scoped_sorted_and_counted(
    client: TestClient, db: Session
) -> None:
    headers_owner = _headers_for(client, db)
    headers_other = _headers_for(client, db)
    conversation = _create_owned(client, headers_owner)
    assert (
        _set_tags(client, headers_owner, conversation["id"], ["zeta", "alpha"]).status_code
        == 200
    )
    _create_tag(client, headers_other, "beta")

    content = _list_tags(client, headers_owner)
    assert [tag["name"] for tag in content["data"]] == ["alpha", "zeta"]
    assert content["count"] == 2
    counts = {tag["name"]: tag["conversation_count"] for tag in content["data"]}
    assert counts == {"alpha": 1, "zeta": 1}

    other_content = _list_tags(client, headers_other)
    assert [tag["name"] for tag in other_content["data"]] == ["beta"]


def test_list_tags_requires_authentication(client: TestClient) -> None:
    response = client.get(f"{settings.API_V1_STR}/tags/")
    assert response.status_code == 401


# --- tag rename ------------------------------------------------------------


def test_rename_tag_normalizes_and_keeps_links(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation = _create_owned(client, headers)
    tag = _create_tag(client, headers, "old")
    assert (
        _set_tags(client, headers, conversation["id"], ["old"]).status_code == 200
    )

    response = client.put(
        f"{settings.API_V1_STR}/tags/{tag['id']}",
        headers=headers,
        json={"name": "  NEW  Label "},
    )
    assert response.status_code == 200
    assert response.json()["name"] == "new label"

    detail = client.get(
        f"{settings.API_V1_STR}/conversations/{conversation['id']}", headers=headers
    ).json()
    assert [entry["name"] for entry in detail["tags"]] == ["new label"]


def test_rename_tag_conflicts_with_another_owned_tag(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    first = _create_tag(client, headers, "first")
    _create_tag(client, headers, "second")
    response = client.put(
        f"{settings.API_V1_STR}/tags/{first['id']}",
        headers=headers,
        json={"name": "second"},
    )
    assert response.status_code == 409


def test_rename_tag_to_its_own_name_is_allowed(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    tag = _create_tag(client, headers, "same")
    response = client.put(
        f"{settings.API_V1_STR}/tags/{tag['id']}",
        headers=headers,
        json={"name": "  SAME "},
    )
    assert response.status_code == 200
    assert response.json()["name"] == "same"


def test_rename_tag_denies_non_owner_and_superuser(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    headers_owner = _headers_for(client, db)
    headers_other = _headers_for(client, db)
    tag = _create_tag(client, headers_owner, "mine")

    other_response = client.put(
        f"{settings.API_V1_STR}/tags/{tag['id']}",
        headers=headers_other,
        json={"name": "stolen"},
    )
    assert other_response.status_code == 403

    superuser_response = client.put(
        f"{settings.API_V1_STR}/tags/{tag['id']}",
        headers=superuser_token_headers,
        json={"name": "stolen"},
    )
    assert superuser_response.status_code in (403, 404)


def test_rename_unknown_tag_returns_404(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    response = client.put(
        f"{settings.API_V1_STR}/tags/{uuid.uuid4()}",
        headers=headers,
        json={"name": "anything"},
    )
    assert response.status_code == 404


# --- tag delete ------------------------------------------------------------


def test_delete_tag_removes_links_and_keeps_conversation(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation = _create_owned(client, headers)
    tag = _create_tag(client, headers, "temporary")
    assert (
        _set_tags(client, headers, conversation["id"], ["temporary"]).status_code
        == 200
    )

    response = client.delete(
        f"{settings.API_V1_STR}/tags/{tag['id']}", headers=headers
    )
    assert response.status_code == 200
    assert response.json()["message"] == "Tag deleted successfully"

    detail = client.get(
        f"{settings.API_V1_STR}/conversations/{conversation['id']}", headers=headers
    )
    assert detail.status_code == 200
    assert detail.json()["tags"] == []
    assert _list_tags(client, headers)["count"] == 0


def test_delete_tag_denies_non_owner(
    client: TestClient, db: Session
) -> None:
    headers_owner = _headers_for(client, db)
    headers_other = _headers_for(client, db)
    tag = _create_tag(client, headers_owner, "mine")
    response = client.delete(
        f"{settings.API_V1_STR}/tags/{tag['id']}", headers=headers_other
    )
    assert response.status_code == 403


def test_delete_unknown_tag_returns_404(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    response = client.delete(
        f"{settings.API_V1_STR}/tags/{uuid.uuid4()}", headers=headers
    )
    assert response.status_code == 404


def test_delete_tag_requires_authentication(client: TestClient) -> None:
    response = client.delete(f"{settings.API_V1_STR}/tags/{uuid.uuid4()}")
    assert response.status_code == 401


# --- conversation tag attachment -------------------------------------------


def test_set_conversation_tags_normalizes_deduplicates_and_sorts(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation = _create_owned(client, headers)
    response = _set_tags(
        client, headers, conversation["id"], ["  Zeta ", "alpha", "ALPHA"]
    )
    assert response.status_code == 200
    assert [tag["name"] for tag in response.json()["tags"]] == ["alpha", "zeta"]


def test_set_conversation_tags_creates_missing_owner_tags(
    client: TestClient, db: Session
) -> None:
    headers_a = _headers_for(client, db)
    headers_b = _headers_for(client, db)
    conversation = _create_owned(client, headers_a)
    assert _set_tags(client, headers_a, conversation["id"], ["shared"]).status_code == 200

    owner_id = _user_id(client, headers_a)
    tag = db.exec(select(Tag).where(Tag.name == "shared", Tag.owner_id == owner_id)).first()
    assert tag is not None
    assert _list_tags(client, headers_b)["count"] == 0


def test_set_conversation_tags_rejects_more_than_max(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation = _create_owned(client, headers)
    names = [f"name-{index}" for index in range(MAX_TAGS_PER_CONVERSATION + 1)]
    response = _set_tags(client, headers, conversation["id"], names)
    assert response.status_code == 422
    assert response.json()["detail"] == TOO_MANY_TAGS
    assert names[0] not in response.text
    assert _list_tags(client, headers)["count"] == 0


def test_set_conversation_tags_rejects_unusable_name(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation = _create_owned(client, headers)
    response = _set_tags(client, headers, conversation["id"], ["a" * 40])
    assert response.status_code == 422
    assert response.json()["detail"] == INVALID_TAG_NAME
    assert "a" * 40 not in response.text


def test_set_conversation_tags_replaces_previous_set_and_cleans_orphans(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation = _create_owned(client, headers)
    assert (
        _set_tags(client, headers, conversation["id"], ["keep", "drop"]).status_code
        == 200
    )
    assert _set_tags(client, headers, conversation["id"], ["keep"]).status_code == 200

    assert [tag["name"] for tag in _list_tags(client, headers)["data"]] == ["keep"]
    owner_id = _user_id(client, headers)
    assert (
        db.exec(select(Tag).where(Tag.name == "drop", Tag.owner_id == owner_id)).first()
        is None
    )


def test_set_conversation_tags_keeps_tag_still_linked_elsewhere(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    first = _create_owned(client, headers, title="First")
    second = _create_owned(client, headers, title="Second")
    assert _set_tags(client, headers, first["id"], ["shared"]).status_code == 200
    assert _set_tags(client, headers, second["id"], ["shared"]).status_code == 200
    assert _set_tags(client, headers, first["id"], []).status_code == 200

    assert [tag["name"] for tag in _list_tags(client, headers)["data"]] == ["shared"]


def test_unattached_tag_survives_unrelated_mutations(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    _create_tag(client, headers, "unused")
    conversation = _create_owned(client, headers)
    assert _set_tags(client, headers, conversation["id"], ["used"]).status_code == 200

    assert [tag["name"] for tag in _list_tags(client, headers)["data"]] == [
        "unused",
        "used",
    ]


def test_delete_conversation_removes_orphan_tags(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation = _create_owned(client, headers)
    assert (
        _set_tags(client, headers, conversation["id"], ["gone", "kept"]).status_code
        == 200
    )
    survivor = _create_owned(client, headers, title="Survivor")
    assert _set_tags(client, headers, survivor["id"], ["kept"]).status_code == 200

    assert (
        client.delete(
            f"{settings.API_V1_STR}/conversations/{conversation['id']}", headers=headers
        ).status_code
        == 200
    )
    assert [tag["name"] for tag in _list_tags(client, headers)["data"]] == ["kept"]


def test_set_conversation_tags_denies_non_owner(
    client: TestClient, db: Session
) -> None:
    headers_owner = _headers_for(client, db)
    headers_other = _headers_for(client, db)
    conversation = _create_owned(client, headers_owner)
    response = _set_tags(client, headers_other, conversation["id"], ["intruder"])
    assert response.status_code == 403


def test_set_conversation_tags_unknown_conversation_returns_404(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    response = _set_tags(client, headers, str(uuid.uuid4()), ["anything"])
    assert response.status_code == 404


def test_set_conversation_tags_requires_authentication(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation = _create_owned(client, headers)
    response = client.put(
        f"{settings.API_V1_STR}/conversations/{conversation['id']}/tags",
        json={"tags": ["anything"]},
    )
    assert response.status_code == 401


# --- response shapes -------------------------------------------------------


def test_conversation_list_and_detail_expose_sorted_tags(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    conversation = _create_owned(client, headers)
    assert (
        _set_tags(client, headers, conversation["id"], ["bravo", "alpha"]).status_code
        == 200
    )

    listed = _list_conversations(client, headers)
    assert [tag["name"] for tag in listed["data"][0]["tags"]] == ["alpha", "bravo"]
    detail = client.get(
        f"{settings.API_V1_STR}/conversations/{conversation['id']}", headers=headers
    ).json()
    assert [tag["name"] for tag in detail["tags"]] == ["alpha", "bravo"]


def test_tag_payload_has_no_owner_field(
    client: TestClient, db: Session
) -> None:
    headers = _headers_for(client, db)
    tag = _create_tag(client, headers, "shape")
    assert set(tag) == {"id", "name"}
