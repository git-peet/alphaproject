from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import case, desc
from sqlmodel import Session, col, func, select

from app.api.deps import SessionDep, get_current_active_superuser
from app.models import (
    TriageFeedback,
    TriageFeedbackIntentBucket,
    TriageFeedbackModelBucket,
    TriageFeedbackProviderBucket,
    TriageFeedbackSentimentBucket,
    TriageFeedbackSummary,
    TriageRevision,
)

router = APIRouter(
    prefix="/triage-feedback",
    tags=["triage-feedback"],
    dependencies=[Depends(get_current_active_superuser)],
)


def _counts() -> tuple[Any, Any, Any, Any]:
    """Return total/helpful/not_helpful/unrated count expressions."""
    return (
        func.count().label("total"),
        func.sum(
            case(
                (col(TriageRevision.feedback) == TriageFeedback.HELPFUL.value, 1),
                else_=0,
            )
        ).label("helpful"),
        func.sum(
            case(
                (
                    col(TriageRevision.feedback) == TriageFeedback.NOT_HELPFUL.value,
                    1,
                ),
                else_=0,
            )
        ).label("not_helpful"),
        func.sum(
            case((col(TriageRevision.feedback).is_(None), 1), else_=0)
        ).label("unrated"),
    )


def _grouped_counts(
    *,
    session: Session,
    dimension: Any,
    key: str,
) -> list[dict[str, Any]]:
    """Group rated and unrated revisions by one bounded label.

    Rows are ordered by total descending, then by the label ascending, so a NULL
    label (unknown metadata) sorts last. The caller shapes the dicts into a
    bucket model, which is where the sentiment enum is validated.
    """
    total, helpful, not_helpful, unrated = _counts()
    statement = (
        select(dimension, total, helpful, not_helpful, unrated)
        .group_by(dimension)
        .order_by(desc(func.count()), dimension.asc())
    )
    return [
        {
            key: row[0],
            "total": int(row[1] or 0),
            "helpful": int(row[2] or 0),
            "not_helpful": int(row[3] or 0),
            "unrated": int(row[4] or 0),
        }
        for row in session.exec(statement).all()
    ]


@router.get("/", response_model=TriageFeedbackSummary)
def read_triage_feedback(session: SessionDep) -> Any:
    """
    Read aggregate triage feedback counts.

    Content-free by construction: only the bounded result labels (intent,
    sentiment), the triage-run metadata (provider, model), and counts are
    returned. Ratings are read from the append-only revision table, so a rating
    archived with a superseded revision is counted once on that revision and the
    conversation projection is never double counted. Totals are global; there is
    no per-user or per-conversation breakdown. Admin only.
    """
    total, helpful, not_helpful, unrated = _counts()
    totals = session.exec(select(total, helpful, not_helpful, unrated)).one()
    revisions_total = int(totals[0] or 0)
    helpful_total = int(totals[1] or 0)
    not_helpful_total = int(totals[2] or 0)
    unrated_total = int(totals[3] or 0)

    unrated_current_total = session.exec(
        select(func.count())
        .select_from(TriageRevision)
        .where(
            col(TriageRevision.is_current).is_(True),
            col(TriageRevision.feedback).is_(None),
        )
    ).one()

    return TriageFeedbackSummary(
        revisions_total=revisions_total,
        rated_total=helpful_total + not_helpful_total,
        unrated_total=unrated_total,
        unrated_current_total=int(unrated_current_total or 0),
        helpful_total=helpful_total,
        not_helpful_total=not_helpful_total,
        by_intent=[
            TriageFeedbackIntentBucket(**row)
            for row in _grouped_counts(
                session=session, dimension=TriageRevision.intent, key="intent"
            )
        ],
        by_sentiment=[
            TriageFeedbackSentimentBucket(**row)
            for row in _grouped_counts(
                session=session, dimension=TriageRevision.sentiment, key="sentiment"
            )
        ],
        by_provider=[
            TriageFeedbackProviderBucket(**row)
            for row in _grouped_counts(
                session=session, dimension=TriageRevision.provider, key="provider"
            )
        ],
        by_model=[
            TriageFeedbackModelBucket(**row)
            for row in _grouped_counts(
                session=session, dimension=TriageRevision.model, key="model"
            )
        ],
    )
