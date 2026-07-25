"""Add source-owned chunk uniqueness and active-lookup index.

Revision ID: 20260725_chunk_source_constraints
Revises: 20260725_chunk_generation_nullable
Create Date: 2026-07-25
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "20260725_chunk_source_constraints"
down_revision: str | Sequence[str] | None = "20260725_chunk_generation_nullable"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAMING = {
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
}


def upgrade() -> None:
    # Slice 3c contract Q2 (grill-me 2026-07-25): a source-owned
    # ChunkRecord writes source_generation_id and leaves generation_id NULL, so
    # the existing uq_chunk_generation_id (workspace_id, generation_id, chunk_id)
    # cannot enforce uniqueness for source rows (NULL generation_id is distinct
    # per SQL standard, so collisions are silently allowed). Add a parallel
    # uq_chunk_source_generation (workspace_id, source_generation_id, chunk_id)
    # for the source domain. The two pk namespaces stay disjoint by construction
    # (document ids and source-generation ids are independent uuid hex spaces,
    # per Q5), so both UQs coexist without conflict.
    #
    # ix_chunk_source_active_lookup uses document_id as the source_id slot per
    # Q5 ("the document_id-slot on the row is filled with source_id"): for
    # source-owned rows document_id holds source_id, so the index serves
    # active-generation chunk lookups keyed by (workspace, source_id,
    # active_source_generation_id). Document-owned rows carry NULL
    # source_generation_id and never match this lookup path.
    with op.batch_alter_table(
        "chunks", recreate="always", naming_convention=_NAMING
    ) as batch:
        batch.create_unique_constraint(
            "uq_chunk_source_generation",
            ["workspace_id", "source_generation_id", "chunk_id"],
        )
    op.create_index(
        "ix_chunk_source_active_lookup",
        "chunks",
        ["workspace_id", "document_id", "source_generation_id"],
    )


def downgrade() -> None:
    chunks = sa.table(
        "chunks",
        sa.column("generation_id", sa.String()),
        sa.column("source_generation_id", sa.String()),
    )
    # The previous code cannot consume source-owned chunks, and its next
    # downgrade restores generation_id to NOT NULL. Discard only rows created
    # by the source-generation path so legacy document rows remain intact.
    op.execute(
        chunks.delete().where(
            chunks.c.generation_id.is_(None),
            chunks.c.source_generation_id.is_not(None),
        )
    )
    op.drop_index("ix_chunk_source_active_lookup", table_name="chunks")
    with op.batch_alter_table(
        "chunks", recreate="always", naming_convention=_NAMING
    ) as batch:
        batch.drop_constraint("uq_chunk_source_generation", type_="unique")
