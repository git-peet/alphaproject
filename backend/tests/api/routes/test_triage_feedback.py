from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session, delete, select

from app.core.config import settings
from app.models import (
    Conversation,
    TriageFeedback,
    TriageRevision,
    get_datetime_utc,
)
from tests.utils.conversation import create_random_conversation

SUMMARY_URL = f"{settings.API_V1_STR}/triage-feedback/"

ALLOWED_KEYS = {
    "revisions_total",
    "rated_total",
    "unrated_total",
    "unrated_current_total",
    "helpful_total",
    "not_helpful_total",
    "by_intent",
    "by_sentiment",
    "by_provider",
    "by_model",
    "intent",
    "sentiment",
    "provider",
    "model",
    "helpful",
    "not_helpful",
    "unrated",
    "total",
}


def _reset(db: Session) -> None:
    db.exec(delete(TriageRevision))
    db.commit()


def _seed(
    db: Session,
    *,
    intent: str = "billing_question",
    sentiment: str = "negative",
    provider: str | None = None,
    model: str | None = None,
    feedback: str | None = None,
    is_current: bool = True,
    revision_number: int = 1,
    summary: str = "Seeded summary",
    next_action: str = "Seeded next action",
    conversation: Conversation | None = None,
) -> TriageRevision:
    if conversation is None:
        conversation = create_random_conversation(db)
    revision = TriageRevision(
        conversation_id=conversation.id,
        revision_number=revision_number,
        is_current=is_current,
        summary=summary,
        intent=intent,
        sentiment=sentiment,
        next_action=next_action,
        provider=provider,
        model=model,
        triaged_at=get_datetime_utc(),
        feedback=feedback,
        feedback_at=get_datetime_utc() if feedback else None,
    )
    db.add(revision)
    db.commit()
    db.refresh(revision)
    return revision


def _summary(client: TestClient, headers: dict[str, str]) -> dict[str, Any]:
    response = client.get(SUMMARY_URL, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _by_key(buckets: list[dict[str, Any]], key: str) -> dict[Any, dict[str, Any]]:
    return {bucket[key]: bucket for bucket in buckets}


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


# --- authorization ---------------------------------------------------------


def test_triage_feedback_requires_superuser(
    client: TestClient, normal_user_token_headers: dict[str, str]
) -> None:
    response = client.get(SUMMARY_URL, headers=normal_user_token_headers)

    assert response.status_code == 403
    assert "helpful_total" not in response.text
    assert "by_intent" not in response.text


def test_triage_feedback_requires_authentication(client: TestClient) -> None:
    assert client.get(SUMMARY_URL).status_code == 401


# --- aggregation -----------------------------------------------------------


def test_empty_database_returns_zeroes(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)

    summary = _summary(client, superuser_token_headers)

    assert summary["revisions_total"] == 0
    assert summary["rated_total"] == 0
    assert summary["unrated_total"] == 0
    assert summary["unrated_current_total"] == 0
    assert summary["helpful_total"] == 0
    assert summary["not_helpful_total"] == 0
    assert summary["by_intent"] == []
    assert summary["by_sentiment"] == []
    assert summary["by_provider"] == []
    assert summary["by_model"] == []


def test_counts_by_intent(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)
    _seed(db, intent="billing_question", feedback=TriageFeedback.HELPFUL.value)
    _seed(db, intent="billing_question", feedback=TriageFeedback.HELPFUL.value)
    _seed(db, intent="refund_request", feedback=TriageFeedback.NOT_HELPFUL.value)
    _seed(db, intent="refund_request")

    by_intent = _by_key(
        _summary(client, superuser_token_headers)["by_intent"], "intent"
    )

    assert by_intent["billing_question"] == {
        "intent": "billing_question",
        "helpful": 2,
        "not_helpful": 0,
        "unrated": 0,
        "total": 2,
    }
    assert by_intent["refund_request"]["helpful"] == 0
    assert by_intent["refund_request"]["not_helpful"] == 1
    assert by_intent["refund_request"]["unrated"] == 1
    assert by_intent["refund_request"]["total"] == 2


def test_counts_by_sentiment(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)
    _seed(db, sentiment="negative", feedback=TriageFeedback.NOT_HELPFUL.value)
    _seed(db, sentiment="positive", feedback=TriageFeedback.HELPFUL.value)
    _seed(db, sentiment="neutral", feedback=TriageFeedback.HELPFUL.value)

    by_sentiment = _by_key(
        _summary(client, superuser_token_headers)["by_sentiment"], "sentiment"
    )

    assert by_sentiment["negative"]["not_helpful"] == 1
    assert by_sentiment["positive"]["helpful"] == 1
    assert by_sentiment["neutral"]["helpful"] == 1
    assert by_sentiment["neutral"]["total"] == 1


def test_counts_by_provider_reports_unknown_bucket(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)
    _seed(db, provider="fake", model="fake-deterministic", feedback="helpful")
    _seed(db, provider=None, model=None)

    by_provider = _by_key(
        _summary(client, superuser_token_headers)["by_provider"], "provider"
    )

    assert by_provider["fake"]["helpful"] == 1
    assert by_provider[None] == {
        "provider": None,
        "helpful": 0,
        "not_helpful": 0,
        "unrated": 1,
        "total": 1,
    }


def test_counts_by_model_reports_unknown_bucket(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)
    _seed(db, provider="fake", model="fake-deterministic", feedback="not_helpful")
    _seed(db, provider="fake", model=None, feedback="helpful")

    by_model = _by_key(
        _summary(client, superuser_token_headers)["by_model"], "model"
    )

    assert by_model["fake-deterministic"]["not_helpful"] == 1
    assert by_model[None]["helpful"] == 1
    assert by_model[None]["total"] == 1


def test_totals_and_unrated_counts(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)
    _seed(db, feedback="helpful")
    _seed(db, feedback="not_helpful")
    _seed(db, feedback=None)

    summary = _summary(client, superuser_token_headers)

    assert summary["revisions_total"] == 3
    assert summary["rated_total"] == 2
    assert summary["unrated_total"] == 1
    assert summary["unrated_current_total"] == 1
    assert summary["helpful_total"] == 1
    assert summary["not_helpful_total"] == 1


def test_unrated_current_excludes_superseded_revisions(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)
    conversation = create_random_conversation(db)
    _seed(
        db, conversation=conversation, revision_number=1, is_current=False, feedback=None
    )
    _seed(
        db, conversation=conversation, revision_number=2, is_current=True, feedback=None
    )

    summary = _summary(client, superuser_token_headers)

    assert summary["unrated_total"] == 2
    assert summary["unrated_current_total"] == 1


def test_archived_superseded_rating_counted_once(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)
    conversation = create_random_conversation(db)
    _seed(
        db,
        conversation=conversation,
        revision_number=1,
        is_current=False,
        feedback="not_helpful",
    )
    _seed(
        db,
        conversation=conversation,
        revision_number=2,
        is_current=True,
        feedback="helpful",
    )

    summary = _summary(client, superuser_token_headers)

    assert summary["revisions_total"] == 2
    assert summary["rated_total"] == 2
    assert summary["helpful_total"] == 1
    assert summary["not_helpful_total"] == 1
    assert summary["unrated_total"] == 0


def test_bucket_totals_reconcile_with_revisions_total(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)
    _seed(db, intent="a_intent", sentiment="negative", provider="fake", model="m1")
    _seed(
        db,
        intent="b_intent",
        sentiment="positive",
        provider=None,
        model=None,
        feedback="helpful",
    )
    _seed(db, intent="a_intent", sentiment="neutral", provider="fake", model=None)

    summary = _summary(client, superuser_token_headers)

    for dimension in ("by_intent", "by_sentiment", "by_provider", "by_model"):
        assert sum(bucket["total"] for bucket in summary[dimension]) == (
            summary["revisions_total"]
        ), dimension
        assert sum(bucket["helpful"] for bucket in summary[dimension]) == (
            summary["helpful_total"]
        ), dimension
        assert sum(bucket["not_helpful"] for bucket in summary[dimension]) == (
            summary["not_helpful_total"]
        ), dimension
        assert sum(bucket["unrated"] for bucket in summary[dimension]) == (
            summary["unrated_total"]
        ), dimension


def test_bucket_ordering_is_deterministic(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)
    _seed(db, intent="rare_intent")
    _seed(db, intent="common_intent")
    _seed(db, intent="common_intent")
    _seed(db, intent="common_intent")

    summary = _summary(client, superuser_token_headers)

    assert [bucket["intent"] for bucket in summary["by_intent"]] == [
        "common_intent",
        "rare_intent",
    ]


# --- content-free output ---------------------------------------------------


def test_response_is_content_free(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)
    conversation = create_random_conversation(db)
    marker = "do-not-leak-this-content"
    conversation.title = f"{marker} title"
    conversation.transcript = f"{marker} transcript"
    db.add(conversation)
    db.commit()
    _seed(
        db,
        conversation=conversation,
        summary=f"{marker} summary",
        next_action=f"{marker} next action",
        provider="fake",
        model="fake-deterministic",
        feedback="helpful",
    )

    response = client.get(SUMMARY_URL, headers=superuser_token_headers)

    assert response.status_code == 200
    body = response.json()
    assert _keys(body) == ALLOWED_KEYS
    assert marker not in response.text
    assert str(conversation.id) not in response.text
    for forbidden in (
        "conversation",
        "conversation_id",
        "title",
        "transcript",
        "summary",
        "next_action",
        "user",
        "email",
        "owner",
        "revision_id",
        "feedback_at",
    ):
        assert forbidden not in _keys(body), forbidden


def test_analytics_ignore_the_conversation_projection(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)
    # A projection rating with no revision row must not be counted.
    conversation = create_random_conversation(db)
    conversation.triage_summary = "Projection only"
    conversation.triage_intent = "billing_question"
    conversation.triage_sentiment = "negative"
    conversation.triage_next_action = "Reply"
    conversation.triage_at = get_datetime_utc()
    conversation.triage_feedback = "helpful"
    conversation.triage_feedback_at = get_datetime_utc()
    db.add(conversation)
    db.commit()

    summary = _summary(client, superuser_token_headers)

    assert summary["revisions_total"] == 0
    assert summary["helpful_total"] == 0
    assert summary["by_intent"] == []


def test_cleared_rating_becomes_unrated(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)
    revision = _seed(db, feedback="helpful")
    before = _summary(client, superuser_token_headers)
    assert before["helpful_total"] == 1

    revision.feedback = None
    revision.feedback_at = None
    db.add(revision)
    db.commit()

    after = _summary(client, superuser_token_headers)
    assert after["helpful_total"] == 0
    assert after["unrated_total"] == 1
    assert after["unrated_current_total"] == 1
    assert after["rated_total"] == 0


def test_revision_rows_persist_without_transcript(
    client: TestClient, db: Session, superuser_token_headers: dict[str, str]
) -> None:
    _reset(db)
    revision = _seed(db, feedback="helpful")

    stored = db.exec(select(TriageRevision).where(TriageRevision.id == revision.id)).one()

    assert "transcript" not in TriageRevision.__table__.columns
    assert stored.intent == "billing_question"
