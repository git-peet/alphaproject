"""Content-free consequential-action audit records.

An event stores metadata only: timestamp, actor, action, target, outcome, and a
bounded reason code. Transcripts, titles, prompts, model output, token values,
and secret material are never written.

Recording is deliberately best-effort and happens *after* the caller's business
transaction commits. The audit row is written in its own transaction, so an
audit failure rolls back only the audit insert: business data stays exactly as
committed, and the request still succeeds.
"""

import logging
import uuid

from sqlmodel import Session

from app.models import (
    AuditAction,
    AuditEvent,
    AuditOutcome,
    AuditTargetType,
)

logger = logging.getLogger(__name__)

# Bounded reason codes. Only non-plain outcomes carry one.
REASON_DUPLICATE = "duplicate"
REASON_CONFLICT = "conflict"
REASON_INVALID_DOCUMENT = "invalid_document"
REASON_TOO_LARGE = "too_large"
REASON_PROVIDER_ERROR = "provider_error"
REASON_TIMEOUT = "timeout"
REASON_NO_TRIAGE_RESULT = "no_triage_result"


def record_audit_event(
    *,
    session: Session,
    actor_id: uuid.UUID | None,
    action: AuditAction,
    target_type: AuditTargetType,
    target_id: uuid.UUID | None,
    outcome: AuditOutcome = AuditOutcome.SUCCEEDED,
    reason_code: str | None = None,
) -> bool:
    """Write one audit row in its own transaction.

    Returns ``True`` when the row was committed. Any failure is swallowed and
    logged with a fixed content-free warning: the caller's business data is
    already committed and must never change because auditing failed.
    """
    try:
        session.add(
            AuditEvent(
                actor_id=actor_id,
                action=action.value,
                target_type=target_type.value,
                target_id=target_id,
                outcome=outcome.value,
                reason_code=reason_code,
            )
        )
        session.commit()
    except Exception:  # noqa: BLE001 - auditing must never break the request
        session.rollback()
        logger.warning("Could not record audit event")
        return False
    return True
