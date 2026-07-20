"""Persist Markdown chunk provenance and structure metadata.

Revision ID: 20260721_markdown_chunk_metadata
Revises: 20260719_reindex_claim_fencing
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260721_markdown_chunk_metadata"
down_revision: str | Sequence[str] | None = "20260719_reindex_claim_fencing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "chunks", sa.Column("token_count", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "chunks", sa.Column("heading_path", sa.Text(), nullable=False, server_default="[]")
    )
    op.add_column(
        "chunks", sa.Column("start_offset", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "chunks", sa.Column("end_offset", sa.Integer(), nullable=False, server_default="0")
    )


def downgrade() -> None:
    op.drop_column("chunks", "end_offset")
    op.drop_column("chunks", "start_offset")
    op.drop_column("chunks", "heading_path")
    op.drop_column("chunks", "token_count")
