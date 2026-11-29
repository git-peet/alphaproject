import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    ConfigDict,
    EmailStr,
    StringConstraints,
    field_validator,
)
from sqlalchemy import Index, String, UniqueConstraint, text
from sqlmodel import Field, Relationship, SQLModel


def get_datetime_utc() -> datetime:
    return datetime.now(UTC)


# Shared properties
class UserBase(SQLModel):
    email: EmailStr = Field(unique=True, index=True, max_length=255)
    is_active: bool = True
    is_superuser: bool = False
    full_name: str | None = Field(default=None, max_length=255)


# Properties to receive via API on creation
class UserCreate(UserBase):
    password: str = Field(min_length=8, max_length=128)


class UserRegister(SQLModel):
    email: EmailStr = Field(max_length=255)
    password: str = Field(min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=255)


# Properties to receive via API on update, all are optional
class UserUpdate(SQLModel):
    email: EmailStr | None = Field(default=None, max_length=255)
    is_active: bool | None = None
    is_superuser: bool | None = None
    full_name: str | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None, min_length=8, max_length=128)


class UserUpdateMe(SQLModel):
    full_name: str | None = Field(default=None, max_length=255)
    email: EmailStr | None = Field(default=None, max_length=255)


class UpdatePassword(SQLModel):
    current_password: str = Field(min_length=8, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


# Database model, database table inferred from class name
class User(UserBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    hashed_password: str
    created_at: datetime | None = Field(default_factory=get_datetime_utc)
    items: list[Item] = Relationship(back_populates="owner", cascade_delete=True)
    conversations: list[Conversation] = Relationship(
        back_populates="owner", cascade_delete=True
    )
    tags: list[Tag] = Relationship(back_populates="owner", cascade_delete=True)


# Properties to return via API, id is always required
class UserPublic(UserBase):
    id: uuid.UUID
    created_at: datetime | None = None


class UsersPublic(SQLModel):
    data: list[UserPublic]
    count: int


class ItemPriority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


# Shared properties
class ItemBase(SQLModel):
    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=255)
    priority: ItemPriority = Field(
        default=ItemPriority.NORMAL, sa_type=String(16), max_length=16
    )


# Properties to receive on item creation
class ItemCreate(ItemBase):
    pass


# Properties to receive on item update
class ItemUpdate(SQLModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=255)
    priority: ItemPriority | None = None


# Database model, database table inferred from class name
class Item(ItemBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    created_at: datetime | None = Field(default_factory=get_datetime_utc)
    owner_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE"
    )
    owner: User | None = Relationship(back_populates="items")


# Properties to return via API, id is always required
class ItemPublic(ItemBase):
    id: uuid.UUID
    owner_id: uuid.UUID
    created_at: datetime | None = None


class ItemsPublic(SQLModel):
    data: list[ItemPublic]
    count: int


CONVERSATION_TITLE_MAX_LENGTH = 255
CONVERSATION_TRANSCRIPT_MAX_LENGTH = 20_000

TAG_NAME_MAX_LENGTH = 32
MAX_TAGS_PER_CONVERSATION = 8

TRIAGE_SUMMARY_MAX_LENGTH = 1000
TRIAGE_INTENT_MAX_LENGTH = 64
TRIAGE_NEXT_ACTION_MAX_LENGTH = 500

TRIAGE_USAGE_PROVIDER_MAX_LENGTH = 64
TRIAGE_USAGE_MODEL_MAX_LENGTH = 96


class TriageUsageOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    INVALID_RESPONSE = "invalid_response"
    PROVIDER_ERROR = "provider_error"
    TIMEOUT = "timeout"


class TriageSentiment(StrEnum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"


class TriageFeedback(StrEnum):
    HELPFUL = "helpful"
    NOT_HELPFUL = "not_helpful"


TRIAGE_FEEDBACK_MAX_LENGTH = 16

# Content-free consequential-action audit metadata. Only bounded labels and
# opaque identifiers are stored: never transcript, title, prompt, model output,
# token values, or secret material.
class AuditAction(StrEnum):
    CONVERSATION_CREATE = "conversation.create"
    CONVERSATION_UPDATE = "conversation.update"
    CONVERSATION_DELETE = "conversation.delete"
    CONVERSATION_ARCHIVE = "conversation.archive"
    CONVERSATION_RESTORE = "conversation.restore"
    CONVERSATION_EXPORT = "conversation.export"
    CONVERSATION_IMPORT = "conversation.import"
    TRIAGE_RUN = "triage.run"
    TRIAGE_FEEDBACK_SET = "triage.feedback.set"
    TRIAGE_FEEDBACK_CLEAR = "triage.feedback.clear"


class AuditOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class AuditTargetType(StrEnum):
    CONVERSATION = "conversation"
    TRIAGE = "triage"
    TRIAGE_FEEDBACK = "triage_feedback"


AUDIT_ACTION_MAX_LENGTH = 64
AUDIT_OUTCOME_MAX_LENGTH = 16
AUDIT_TARGET_TYPE_MAX_LENGTH = 32
AUDIT_REASON_CODE_MAX_LENGTH = 64


# Association table for the owner-scoped tag relationship. Both foreign keys
# cascade, so removing a conversation or a tag never leaves a dangling link.
class ConversationTagLink(SQLModel, table=True):
    __tablename__ = "conversation_tag"

    conversation_id: uuid.UUID = Field(
        foreign_key="conversation.id", primary_key=True, ondelete="CASCADE"
    )
    tag_id: uuid.UUID = Field(
        foreign_key="tag.id", primary_key=True, ondelete="CASCADE"
    )


# Shared properties
class ConversationBase(SQLModel):
    title: str = Field(min_length=1, max_length=CONVERSATION_TITLE_MAX_LENGTH)
    # No Pydantic max_length: enforced in the route so the 422 body never echoes
    # the transcript. The database column is the backstop.
    transcript: str = Field(
        min_length=1,
        sa_type=String(CONVERSATION_TRANSCRIPT_MAX_LENGTH),
        description=(
            f"Up to {CONVERSATION_TRANSCRIPT_MAX_LENGTH} characters. "
            "Longer transcripts are rejected without echoing the text."
        ),
    )


# Properties to receive on conversation creation
class ConversationCreate(ConversationBase):
    pass


# Properties to receive on conversation update
class ConversationUpdate(SQLModel):
    title: str | None = Field(
        default=None, min_length=1, max_length=CONVERSATION_TITLE_MAX_LENGTH
    )
    transcript: str | None = Field(default=None, min_length=1)


# Database model, database table inferred from class name
class Conversation(ConversationBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    created_at: datetime | None = Field(default_factory=get_datetime_utc)
    updated_at: datetime | None = Field(default_factory=get_datetime_utc)
    # NULL means active. A set timestamp means archived: hidden from the default
    # list, search, and detail responses, and not re-triageable until restored.
    archived_at: datetime | None = Field(default=None)
    owner_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE"
    )
    owner: User | None = Relationship(back_populates="conversations")
    tags: list[Tag] = Relationship(link_model=ConversationTagLink)
    triage_summary: str | None = Field(
        default=None,
        max_length=TRIAGE_SUMMARY_MAX_LENGTH,
        sa_type=String(TRIAGE_SUMMARY_MAX_LENGTH),
    )
    triage_intent: str | None = Field(
        default=None,
        max_length=TRIAGE_INTENT_MAX_LENGTH,
        sa_type=String(TRIAGE_INTENT_MAX_LENGTH),
    )
    triage_sentiment: str | None = Field(
        default=None, max_length=16, sa_type=String(16)
    )
    triage_next_action: str | None = Field(
        default=None,
        max_length=TRIAGE_NEXT_ACTION_MAX_LENGTH,
        sa_type=String(TRIAGE_NEXT_ACTION_MAX_LENGTH),
    )
    triage_at: datetime | None = Field(default=None)
    triage_feedback: str | None = Field(
        default=None,
        max_length=TRIAGE_FEEDBACK_MAX_LENGTH,
        sa_type=String(TRIAGE_FEEDBACK_MAX_LENGTH),
    )
    triage_feedback_at: datetime | None = Field(default=None)


# An owner-scoped label. Names are unique per owner, never shared across
# accounts, and stored normalized (trimmed, collapsed whitespace, lowercase).
# Append-only triage history. Rows carry result metadata only: never the
# transcript, the prompt, or the model output.
class TriageRevision(SQLModel, table=True):
    __tablename__ = "triage_revision"
    __table_args__ = (
        UniqueConstraint(
            "conversation_id", "revision_number", name="uq_triage_revision_number"
        ),
        # At most one current revision per conversation.
        Index(
            "uq_triage_revision_current",
            "conversation_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    conversation_id: uuid.UUID = Field(
        foreign_key="conversation.id", nullable=False, ondelete="CASCADE", index=True
    )
    revision_number: int = Field(ge=1)
    is_current: bool = Field(default=False, nullable=False)
    summary: str = Field(
        max_length=TRIAGE_SUMMARY_MAX_LENGTH,
        sa_type=String(TRIAGE_SUMMARY_MAX_LENGTH),
    )
    intent: str = Field(
        max_length=TRIAGE_INTENT_MAX_LENGTH,
        sa_type=String(TRIAGE_INTENT_MAX_LENGTH),
    )
    sentiment: str = Field(max_length=16, sa_type=String(16))
    next_action: str = Field(
        max_length=TRIAGE_NEXT_ACTION_MAX_LENGTH,
        sa_type=String(TRIAGE_NEXT_ACTION_MAX_LENGTH),
    )
    # Triage run metadata, when the provider reported it. NULL means unknown:
    # imported revisions and rows written before these columns existed.
    provider: str | None = Field(
        default=None,
        max_length=TRIAGE_USAGE_PROVIDER_MAX_LENGTH,
        sa_type=String(TRIAGE_USAGE_PROVIDER_MAX_LENGTH),
    )
    model: str | None = Field(
        default=None,
        max_length=TRIAGE_USAGE_MODEL_MAX_LENGTH,
        sa_type=String(TRIAGE_USAGE_MODEL_MAX_LENGTH),
    )
    triaged_at: datetime = Field(nullable=False)
    # A rating belongs to the revision it judged; re-triage never moves it.
    feedback: str | None = Field(
        default=None,
        max_length=TRIAGE_FEEDBACK_MAX_LENGTH,
        sa_type=String(TRIAGE_FEEDBACK_MAX_LENGTH),
    )
    feedback_at: datetime | None = Field(default=None)


# One audit row per consequential action. Deliberately no foreign keys: a
# deleted conversation or user must never delete or rewrite history.
class AuditEvent(SQLModel, table=True):
    __tablename__ = "audit_event"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    created_at: datetime = Field(
        default_factory=get_datetime_utc, index=True, nullable=False
    )
    actor_id: uuid.UUID | None = Field(default=None)
    action: str = Field(
        max_length=AUDIT_ACTION_MAX_LENGTH,
        sa_type=String(AUDIT_ACTION_MAX_LENGTH),
        index=True,
    )
    target_type: str = Field(
        max_length=AUDIT_TARGET_TYPE_MAX_LENGTH,
        sa_type=String(AUDIT_TARGET_TYPE_MAX_LENGTH),
    )
    target_id: uuid.UUID | None = Field(default=None)
    outcome: str = Field(
        max_length=AUDIT_OUTCOME_MAX_LENGTH,
        sa_type=String(AUDIT_OUTCOME_MAX_LENGTH),
        index=True,
    )
    reason_code: str | None = Field(
        default=None,
        max_length=AUDIT_REASON_CODE_MAX_LENGTH,
        sa_type=String(AUDIT_REASON_CODE_MAX_LENGTH),
    )


class Tag(SQLModel, table=True):
    __tablename__ = "tag"
    __table_args__ = (
        UniqueConstraint("owner_id", "name", name="uq_tag_owner_name"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str = Field(
        max_length=TAG_NAME_MAX_LENGTH,
        sa_type=String(TAG_NAME_MAX_LENGTH),
        index=True,
    )
    owner_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE", index=True
    )
    created_at: datetime | None = Field(default_factory=get_datetime_utc)
    owner: User | None = Relationship(back_populates="tags")


class TagPublic(SQLModel):
    id: uuid.UUID
    name: str


class TagSummary(TagPublic):
    conversation_count: int


class TagsPublic(SQLModel):
    data: list[TagSummary]
    count: int


class TagCreate(SQLModel):
    # No Pydantic constraints on purpose: the route normalizes and validates,
    # so a rejected name is never echoed back in a 422 body.
    name: str


class TagUpdate(SQLModel):
    name: str


class ConversationTagsUpdate(SQLModel):
    tags: list[str] = Field(default_factory=list)


class ConversationTagsPublic(SQLModel):
    tags: list[TagPublic]


class ImportOutcome(StrEnum):
    CREATED = "created"
    EXISTS = "exists"


class ConversationImportConversation(SQLModel):
    """The `conversation` block of an exported document.

    Strict on purpose: any key the export does not produce, including identity
    fields such as `owner_id`, is refused before anything is stored.
    """

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str = Field(min_length=1, max_length=CONVERSATION_TITLE_MAX_LENGTH)
    transcript: str = Field(
        min_length=1, max_length=CONVERSATION_TRANSCRIPT_MAX_LENGTH
    )
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @field_validator("created_at", "updated_at")
    @classmethod
    def _assume_utc(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class ConversationImportTriage(SQLModel):
    """The `triage` block of an exported document."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=TRIAGE_SUMMARY_MAX_LENGTH)
    intent: Annotated[
        str,
        StringConstraints(
            min_length=1,
            max_length=TRIAGE_INTENT_MAX_LENGTH,
            pattern=r"^[a-z][a-z0-9_-]*$",
        ),
    ]
    sentiment: TriageSentiment
    next_action: str = Field(min_length=1, max_length=TRIAGE_NEXT_ACTION_MAX_LENGTH)
    triage_at: datetime

    @field_validator("triage_at")
    @classmethod
    def _assume_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class ConversationImportDocument(SQLModel):
    """One complete version-1 export document."""

    model_config = ConfigDict(extra="forbid")

    format: Literal["conversation-export"]
    version: Literal[1]
    exported_at: datetime
    conversation: ConversationImportConversation
    triage: ConversationImportTriage | None = None


# List projection, deliberately without the transcript
class ConversationSummary(SQLModel):
    id: uuid.UUID
    title: str
    owner_id: uuid.UUID
    created_at: datetime | None = None
    updated_at: datetime | None = None
    archived_at: datetime | None = None
    tags: list[TagPublic] = Field(default_factory=list)


# Properties to return via API, id is always required
class ConversationPublic(ConversationBase):
    id: uuid.UUID
    owner_id: uuid.UUID
    created_at: datetime | None = None
    updated_at: datetime | None = None
    archived_at: datetime | None = None
    tags: list[TagPublic] = Field(default_factory=list)
    triage_summary: str | None = None
    triage_intent: str | None = None
    triage_sentiment: TriageSentiment | None = None
    triage_next_action: str | None = None
    triage_at: datetime | None = None
    triage_feedback: TriageFeedback | None = None
    triage_feedback_at: datetime | None = None


class ConversationImportResult(SQLModel):
    status: ImportOutcome
    conversation: ConversationPublic


class TriageFeedbackUpdate(SQLModel):
    feedback: TriageFeedback


class ConversationTriageFeedbackPublic(SQLModel):
    feedback: TriageFeedback | None = None
    feedback_at: datetime | None = None


class ConversationTriage(SQLModel):
    """The validated triage result contract."""

    summary: str = Field(min_length=1, max_length=TRIAGE_SUMMARY_MAX_LENGTH)
    intent: Annotated[
        str,
        StringConstraints(
            min_length=1,
            max_length=TRIAGE_INTENT_MAX_LENGTH,
            pattern=r"^[a-z][a-z0-9_-]*$",
        ),
    ]
    sentiment: TriageSentiment
    next_action: str = Field(min_length=1, max_length=TRIAGE_NEXT_ACTION_MAX_LENGTH)


class ConversationTriagePublic(ConversationTriage):
    triage_at: datetime


class TriageRevisionPublic(SQLModel):
    revision_number: int
    is_current: bool
    summary: str
    intent: str
    sentiment: TriageSentiment
    next_action: str
    triaged_at: datetime
    feedback: TriageFeedback | None = None
    feedback_at: datetime | None = None


class ConversationTriageHistoryPublic(SQLModel):
    data: list[TriageRevisionPublic]
    count: int


# Content-free triage feedback aggregates. Only bounded labels and counts are
# returned: never a transcript, title, triage summary, next action, conversation
# id, or user identifier.
class AuditEventPublic(SQLModel):
    id: uuid.UUID
    created_at: datetime
    actor_id: uuid.UUID | None = None
    action: AuditAction
    target_type: AuditTargetType
    target_id: uuid.UUID | None = None
    outcome: AuditOutcome
    reason_code: str | None = None


class AuditEventsPublic(SQLModel):
    data: list[AuditEventPublic]
    count: int


class TriageFeedbackCounts(SQLModel):
    helpful: int
    not_helpful: int
    unrated: int
    total: int


class TriageFeedbackIntentBucket(TriageFeedbackCounts):
    intent: str | None = None


class TriageFeedbackSentimentBucket(TriageFeedbackCounts):
    sentiment: TriageSentiment | None = None


class TriageFeedbackProviderBucket(TriageFeedbackCounts):
    provider: str | None = None


class TriageFeedbackModelBucket(TriageFeedbackCounts):
    model: str | None = None


class TriageFeedbackSummary(SQLModel):
    revisions_total: int
    rated_total: int
    unrated_total: int
    unrated_current_total: int
    helpful_total: int
    not_helpful_total: int
    by_intent: list[TriageFeedbackIntentBucket]
    by_sentiment: list[TriageFeedbackSentimentBucket]
    by_provider: list[TriageFeedbackProviderBucket]
    by_model: list[TriageFeedbackModelBucket]


class ConversationsPublic(SQLModel):
    data: list[ConversationSummary]
    count: int


# Content-free triage usage accounting. Deliberately stores no conversation or
# user identifier, and no transcript, prompt, model output, or credential.
class TriageUsage(SQLModel, table=True):
    __tablename__ = "triage_usage"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    created_at: datetime = Field(
        default_factory=get_datetime_utc, index=True, nullable=False
    )
    provider: str | None = Field(
        default=None,
        max_length=TRIAGE_USAGE_PROVIDER_MAX_LENGTH,
        sa_type=String(TRIAGE_USAGE_PROVIDER_MAX_LENGTH),
    )
    model: str | None = Field(
        default=None,
        max_length=TRIAGE_USAGE_MODEL_MAX_LENGTH,
        sa_type=String(TRIAGE_USAGE_MODEL_MAX_LENGTH),
    )
    outcome: TriageUsageOutcome = Field(sa_type=String(32), max_length=32)
    attempts: int
    latency_ms: int
    # NULL means the client did not supply the count; values are never estimated.
    input_tokens: int | None = Field(default=None)
    output_tokens: int | None = Field(default=None)


class TriageUsageBucket(SQLModel):
    provider: str | None = None
    model: str | None = None
    outcome: TriageUsageOutcome
    count: int
    avg_latency_ms: float
    max_latency_ms: int
    input_tokens_total: int | None = None
    output_tokens_total: int | None = None
    unknown_token_count: int


class TriageUsageSummary(SQLModel):
    total: int
    buckets: list[TriageUsageBucket]


# Owner-scoped product counts for the dashboard. Integers only: no title,
# transcript, prompt, model output, email, or other user content.
class DashboardSummary(SQLModel):
    items_total: int
    conversations_total: int
    conversations_active: int
    conversations_archived: int
    tags_total: int
    triage_revisions_total: int
    feedback_given_total: int


# Generic message
class Message(SQLModel):
    message: str


# JSON payload containing access token
class Token(SQLModel):
    access_token: str
    token_type: str = "bearer"


# Contents of JWT token
class TokenPayload(SQLModel):
    sub: str | None = None


class NewPassword(SQLModel):
    token: str
    new_password: str = Field(min_length=8, max_length=128)
