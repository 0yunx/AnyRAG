"""Add source ownership to resumable reindex items.

Revision ID: 20260726_reindex_source_ownership
Revises: 20260725_chunk_source_constraints
Create Date: 2026-07-26
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "20260726_reindex_source_ownership"
down_revision: str | Sequence[str] | None = "20260725_chunk_source_constraints"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("reindex_job_items") as batch:
        batch.add_column(sa.Column("source_id", sa.String(length=255), nullable=True))
    op.create_index(
        "ix_reindex_item_source",
        "reindex_job_items",
        ["source_id", "state"],
    )


def downgrade() -> None:
    op.drop_index("ix_reindex_item_source", table_name="reindex_job_items")
    with op.batch_alter_table("reindex_job_items") as batch:
        batch.drop_column("source_id")
