"""Add portable fencing identity to resumable reindex items.

Revision ID: 20260719_reindex_claim_fencing
Revises: 20260719_gc_lease_workspace
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260719_reindex_claim_fencing"
down_revision: str | Sequence[str] | None = "20260719_gc_lease_workspace"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "reindex_job_items",
        sa.Column("claim_token", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "reindex_job_items",
        sa.Column("claimed_by", sa.String(length=255), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("reindex_job_items", "claimed_by")
    op.drop_column("reindex_job_items", "claim_token")
