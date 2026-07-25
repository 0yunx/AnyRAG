"""Make chunks.generation_id nullable for source-owned staging.

Revision ID: 20260725_chunk_generation_nullable
Revises: 20260724_unified_parser_sources
Create Date: 2026-07-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260725_chunk_generation_nullable"
down_revision: str | Sequence[str] | None = "20260724_unified_parser_sources"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAMING = {
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
}


def upgrade() -> None:
    # Slice 3b contract Q2 (grill-me 2026-07-25): the only blocker for
    # source-owned chunk writes was chunks.generation_id being NOT NULL with a
    # foreign key to document_generations. Make it nullable while retaining
    # the FK; NULL now allowed, so a source-owned ChunkRecord can carry
    # source_generation_id (added in 20260724_unified_parser_sources) and leave
    # generation_id NULL. Document-owned rows keep writing generation_id as
    # before. No parallel UQ/index for source-owned chunks is added here; those
    # land with stage_source_chunks in the next round.
    with op.batch_alter_table(
        "chunks", recreate="always", naming_convention=_NAMING
    ) as batch:
        batch.alter_column(
            "generation_id",
            existing_type=sa.String(length=255),
            nullable=True,
        )


def downgrade() -> None:
    # Restore NOT NULL. Safe only while no source-owned rows exist (i.e. before
    # stage_source_chunks lands); clear chunks.source_generation_id rows first.
    with op.batch_alter_table(
        "chunks", recreate="always", naming_convention=_NAMING
    ) as batch:
        batch.alter_column(
            "generation_id",
            existing_type=sa.String(length=255),
            nullable=False,
        )