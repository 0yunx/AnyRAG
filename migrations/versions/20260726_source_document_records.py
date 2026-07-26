"""Persist source-owned logical documents, blocks, and vector manifests.

Revision ID: 20260726_source_document_records
Revises: 20260726_reindex_source_ownership
Create Date: 2026-07-26
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260726_source_document_records"
down_revision: str | Sequence[str] | None = "20260726_reindex_source_ownership"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "source_documents",
        sa.Column("source_document_pk", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("source_generation_id", sa.String(length=255), nullable=False),
        sa.Column("source_id", sa.String(length=255), nullable=False),
        sa.Column("document_id", sa.String(length=255), nullable=False),
        sa.Column("document_index", sa.Integer(), nullable=False),
        sa.Column("logical_key", sa.String(length=255), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("parser_id", sa.String(length=255), nullable=False),
        sa.Column("parser_version", sa.String(length=128), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_generation_id"],
            ["source_generations.source_generation_id"],
            name="fk_source_document_generation",
        ),
        sa.PrimaryKeyConstraint("source_document_pk"),
        sa.UniqueConstraint(
            "workspace_id",
            "source_generation_id",
            "document_id",
            name="uq_source_document_id",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "source_generation_id",
            "logical_key",
            name="uq_source_document_logical_key",
        ),
    )
    op.create_index(
        "ix_source_documents_active",
        "source_documents",
        ["workspace_id", "source_id", "source_generation_id"],
    )

    op.create_table(
        "source_blocks",
        sa.Column("source_block_pk", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("source_generation_id", sa.String(length=255), nullable=False),
        sa.Column("source_document_pk", sa.String(length=255), nullable=False),
        sa.Column("document_id", sa.String(length=255), nullable=False),
        sa.Column("block_id", sa.String(length=255), nullable=False),
        sa.Column("block_index", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("heading_path", sa.Text(), nullable=False),
        sa.Column("source_spans", sa.Text(), nullable=False),
        sa.Column("table_state", sa.String(length=32), nullable=True),
        sa.Column("table_headers", sa.Text(), nullable=True),
        sa.Column("table_rows", sa.Text(), nullable=True),
        sa.Column("table_text", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_document_pk"],
            ["source_documents.source_document_pk"],
            name="fk_source_block_document",
        ),
        sa.PrimaryKeyConstraint("source_block_pk"),
        sa.UniqueConstraint(
            "workspace_id",
            "source_generation_id",
            "block_id",
            name="uq_source_block_id",
        ),
    )
    op.create_index(
        "ix_source_blocks_document",
        "source_blocks",
        ["workspace_id", "source_generation_id", "document_id", "block_index"],
    )

    op.create_table(
        "source_generation_vectors",
        sa.Column("manifest_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("source_generation_id", sa.String(length=255), nullable=False),
        sa.Column("vector_kind", sa.String(length=32), nullable=False),
        sa.Column("logical_id", sa.String(length=255), nullable=False),
        sa.Column("physical_id", sa.String(length=512), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_generation_id"],
            ["source_generations.source_generation_id"],
            name="fk_source_vector_generation",
        ),
        sa.PrimaryKeyConstraint("manifest_id"),
        sa.UniqueConstraint(
            "workspace_id",
            "source_generation_id",
            "vector_kind",
            "logical_id",
            name="uq_source_generation_vector",
        ),
    )
    op.create_index(
        "ix_source_generation_vectors",
        "source_generation_vectors",
        ["workspace_id", "source_generation_id"],
    )

    op.add_column(
        "chunks",
        sa.Column("logical_document_id", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "chunks",
        sa.Column("contributing_block_ids", sa.Text(), nullable=True),
    )
    op.add_column(
        "chunks",
        sa.Column("source_spans", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_chunks_logical_document",
        "chunks",
        ["workspace_id", "source_generation_id", "logical_document_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_chunks_logical_document", table_name="chunks")
    op.drop_column("chunks", "source_spans")
    op.drop_column("chunks", "contributing_block_ids")
    op.drop_column("chunks", "logical_document_id")
    op.drop_index("ix_source_generation_vectors", table_name="source_generation_vectors")
    op.drop_table("source_generation_vectors")
    op.drop_index("ix_source_blocks_document", table_name="source_blocks")
    op.drop_table("source_blocks")
    op.drop_index("ix_source_documents_active", table_name="source_documents")
    op.drop_table("source_documents")
