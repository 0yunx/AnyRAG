"""Add source-level publication state and generation records.

Revision ID: 20260724_unified_parser_sources
Revises: 20260721_markdown_chunk_metadata
Create Date: 2026-07-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260724_unified_parser_sources"
down_revision: str | Sequence[str] | None = "20260721_markdown_chunk_metadata"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamps() -> tuple[sa.Column[object], sa.Column[object]]:
    return (
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def upgrade() -> None:
    # Source state: keyed by (workspace_id, source_id). Owns the active source
    # generation, current version, parser identity, schema identities, status
    # and last safe error code. Additive over the existing document-keyed
    # tables; document_generations/document_leases remain for rollback.
    op.create_table(
        "sources",
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("source_id", sa.String(length=255), nullable=False),
        sa.Column("relative_path", sa.String(length=1024), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("media_type", sa.String(length=255), nullable=False),
        sa.Column("active_source_generation_id", sa.String(length=255), nullable=True),
        sa.Column("current_source_version", sa.String(length=128), nullable=True),
        sa.Column("current_content_hash", sa.String(length=128), nullable=True),
        sa.Column("parser_id", sa.String(length=255), nullable=True),
        sa.Column("parser_version", sa.String(length=128), nullable=True),
        sa.Column("chunking_policy_identity", sa.String(length=128), nullable=True),
        sa.Column("collection_identity", sa.String(length=1024), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("last_error_code", sa.String(length=128), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("workspace_id", "source_id"),
    )
    op.create_index(
        "ix_sources_status", "sources", ["workspace_id", "status"]
    )

    # Source generation: fencing token, state, expected counts and commit
    # timestamps for one publication attempt of one source.
    op.create_table(
        "source_generations",
        sa.Column("source_generation_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("source_id", sa.String(length=255), nullable=False),
        sa.Column("fencing_token", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("parser_id", sa.String(length=255), nullable=False),
        sa.Column("parser_version", sa.String(length=128), nullable=False),
        sa.Column("chunking_policy_identity", sa.String(length=128), nullable=False),
        sa.Column("collection_identity", sa.String(length=1024), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("source_version", sa.String(length=128), nullable=False),
        sa.Column("expected_document_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expected_chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expected_entity_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expected_relation_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tombstone", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("attempt_id", sa.String(length=255), nullable=True),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        *_timestamps(),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id"], ["sources.workspace_id", "sources.source_id"],
            name="fk_source_generation_source",
        ),
        sa.PrimaryKeyConstraint("source_generation_id"),
        sa.UniqueConstraint(
            "workspace_id", "source_id", "source_generation_id",
            name="uq_source_generation",
        ),
    )
    op.create_index(
        "ix_source_generation_state", "source_generations", ["workspace_id", "state"]
    )

    # Source lease: per (workspace_id, source_id) publication concurrency
    # boundary. Independent fencing_token counter, mirroring document_leases.
    op.create_table(
        "source_leases",
        sa.Column("lease_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("source_id", sa.String(length=255), nullable=False),
        sa.Column("owner_id", sa.String(length=255), nullable=False),
        sa.Column("fencing_token", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("renewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id"], ["sources.workspace_id", "sources.source_id"],
            name="fk_source_lease_source",
        ),
        sa.PrimaryKeyConstraint("lease_id"),
        sa.UniqueConstraint("workspace_id", "source_id", name="uq_source_lease"),
    )

    # Attach existing logical records to a source generation. Nullable so the
    # column is additive: existing rows remain document-owned until a source
    # generation claims them. Soft reference (no FK), matching the existing
    # vector_pointers.generation_id convention.
    op.add_column(
        "chunks",
        sa.Column("source_generation_id", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "entities",
        sa.Column("source_generation_id", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "relations",
        sa.Column("source_generation_id", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "vector_pointers",
        sa.Column("source_generation_id", sa.String(length=255), nullable=True),
    )
    op.create_index(
        "ix_chunks_source_generation",
        "chunks",
        ["workspace_id", "source_generation_id"],
    )
    op.create_index(
        "ix_vector_pointers_source_generation",
        "vector_pointers",
        ["workspace_id", "source_generation_id", "vector_kind"],
    )


def downgrade() -> None:
    op.drop_index("ix_vector_pointers_source_generation", table_name="vector_pointers")
    op.drop_index("ix_chunks_source_generation", table_name="chunks")
    op.drop_column("vector_pointers", "source_generation_id")
    op.drop_column("relations", "source_generation_id")
    op.drop_column("entities", "source_generation_id")
    op.drop_column("chunks", "source_generation_id")
    op.drop_table("source_leases")
    op.drop_table("source_generations")
    op.drop_table("sources")
