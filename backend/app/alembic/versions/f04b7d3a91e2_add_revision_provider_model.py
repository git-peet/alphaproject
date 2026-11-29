"""Add triage revision provider and model

Revision ID: f04b7d3a91e2
Revises: e7c3d5b82a41
Create Date: 2026-11-29

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "f04b7d3a91e2"
down_revision = "e7c3d5b82a41"
branch_labels = None
depends_on = None


def upgrade():
    # Additive and nullable: revisions written before this change (and imported
    # ones, whose document carries no provider metadata) stay unknown.
    op.add_column(
        "triage_revision",
        sa.Column("provider", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "triage_revision",
        sa.Column("model", sa.String(length=96), nullable=True),
    )


def downgrade():
    op.drop_column("triage_revision", "model")
    op.drop_column("triage_revision", "provider")
