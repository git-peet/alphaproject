"""Add triage revision

Revision ID: e7c3d5b82a41
Revises: d4b6f2a91c37
Create Date: 2026-11-28

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "e7c3d5b82a41"
down_revision = "d4b6f2a91c37"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "triage_revision",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("summary", sa.String(length=1000), nullable=False),
        sa.Column("intent", sa.String(length=64), nullable=False),
        sa.Column("sentiment", sa.String(length=16), nullable=False),
        sa.Column("next_action", sa.String(length=500), nullable=False),
        sa.Column("triaged_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("feedback", sa.String(length=16), nullable=True),
        sa.Column("feedback_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["conversation.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "conversation_id", "revision_number", name="uq_triage_revision_number"
        ),
    )
    op.create_index(
        "ix_triage_revision_conversation_id",
        "triage_revision",
        ["conversation_id"],
        unique=False,
    )
    op.create_index(
        "uq_triage_revision_current",
        "triage_revision",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    # Existing triaged conversations get one current revision so history is
    # truthful for data created before this table existed.
    op.execute(
        """
        INSERT INTO triage_revision (
            id, conversation_id, revision_number, is_current, summary, intent,
            sentiment, next_action, triaged_at, feedback, feedback_at
        )
        SELECT gen_random_uuid(), id, 1, true, triage_summary, triage_intent,
               triage_sentiment, triage_next_action, triage_at,
               triage_feedback, triage_feedback_at
        FROM conversation
        WHERE triage_at IS NOT NULL
        """
    )


def downgrade():
    op.drop_index("uq_triage_revision_current", table_name="triage_revision")
    op.drop_index(
        "ix_triage_revision_conversation_id", table_name="triage_revision"
    )
    op.drop_table("triage_revision")
