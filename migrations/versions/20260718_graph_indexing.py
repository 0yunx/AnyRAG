"""Add workspace-scoped graph indexing and recovery state.

Revision ID: 20260718_graph_indexing
Revises: 20260716_persistent_indexing
Create Date: 2026-07-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260718_graph_indexing"
down_revision: str | Sequence[str] | None = "20260716_persistent_indexing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamps() -> tuple[sa.Column[object], sa.Column[object]]:
    return (
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("workspace_id", sa.String(length=128), nullable=False, server_default="default"),
    )
    op.add_column(
        "documents", sa.Column("active_generation_id", sa.String(length=255), nullable=True)
    )
    op.add_column(
        "ingestion_attempts",
        sa.Column("workspace_id", sa.String(length=128), nullable=False, server_default="default"),
    )

    op.create_table(
        "workspaces",
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("workspace_id"),
    )
    op.create_table(
        "document_generations",
        sa.Column("generation_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("document_id", sa.String(length=255), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("fencing_token", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("chunking_policy_version", sa.String(length=128), nullable=False),
        sa.Column("collection_identity", sa.String(length=1024), nullable=False),
        sa.Column("attempt_id", sa.String(length=255), nullable=True),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tombstone", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("expected_chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expected_entity_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expected_relation_count", sa.Integer(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["document_id"], ["documents.document_id"]),
        sa.PrimaryKeyConstraint("generation_id"),
        sa.UniqueConstraint(
            "workspace_id", "document_id", "generation_id", name="uq_generation_document"
        ),
    )
    op.create_index(
        "ix_generation_state", "document_generations", ["workspace_id", "state"]
    )
    op.create_table(
        "chunks",
        sa.Column("chunk_pk", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("generation_id", sa.String(length=255), nullable=False),
        sa.Column("document_id", sa.String(length=255), nullable=False),
        sa.Column("chunk_id", sa.String(length=255), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source_path", sa.String(length=1024), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["generation_id"], ["document_generations.generation_id"]),
        sa.PrimaryKeyConstraint("chunk_pk"),
        sa.UniqueConstraint(
            "workspace_id", "generation_id", "chunk_id", name="uq_chunk_generation_id"
        ),
    )
    op.create_index(
        "ix_chunk_active_lookup", "chunks", ["workspace_id", "document_id", "generation_id"]
    )
    op.create_table(
        "entities",
        sa.Column("entity_pk", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("entity_id", sa.String(length=255), nullable=False),
        sa.Column("normalized_name", sa.String(length=1024), nullable=False),
        sa.Column("display_name", sa.String(length=1024), nullable=False),
        sa.Column("entity_type", sa.String(length=255), nullable=True),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("aggregate_revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tombstoned", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("entity_pk"),
        sa.UniqueConstraint("workspace_id", "entity_id", name="uq_entity_workspace_id"),
    )
    op.create_table(
        "relations",
        sa.Column("relation_pk", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("relation_id", sa.String(length=255), nullable=False),
        sa.Column("canonical_source", sa.String(length=1024), nullable=False),
        sa.Column("canonical_target", sa.String(length=1024), nullable=False),
        sa.Column("keywords", sa.Text(), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("weight", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("aggregate_revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tombstoned", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("relation_pk"),
        sa.UniqueConstraint("workspace_id", "relation_id", name="uq_relation_workspace_id"),
    )
    op.create_index(
        "ix_relation_endpoints",
        "relations",
        ["workspace_id", "canonical_source", "canonical_target"],
    )
    op.create_table(
        "entity_revisions",
        sa.Column("revision_pk", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("entity_pk", sa.String(length=255), nullable=False),
        sa.Column("aggregate_revision", sa.Integer(), nullable=False),
        sa.Column("physical_id", sa.String(length=512), nullable=False),
        sa.Column("display_name", sa.String(length=1024), nullable=False),
        sa.Column("entity_type", sa.String(length=255), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("source_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["entity_pk"], ["entities.entity_pk"]),
        sa.PrimaryKeyConstraint("revision_pk"),
        sa.UniqueConstraint("entity_pk", "aggregate_revision", name="uq_entity_revision"),
    )
    op.create_table(
        "relation_revisions",
        sa.Column("revision_pk", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("relation_pk", sa.String(length=255), nullable=False),
        sa.Column("aggregate_revision", sa.Integer(), nullable=False),
        sa.Column("physical_id", sa.String(length=512), nullable=False),
        sa.Column("keywords", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("weight", sa.Integer(), nullable=False),
        sa.Column("source_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["relation_pk"], ["relations.relation_pk"]),
        sa.PrimaryKeyConstraint("revision_pk"),
        sa.UniqueConstraint("relation_pk", "aggregate_revision", name="uq_relation_revision"),
    )
    op.create_table(
        "entity_chunks",
        sa.Column("evidence_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("entity_pk", sa.String(length=255), nullable=False),
        sa.Column("chunk_pk", sa.String(length=255), nullable=False),
        sa.Column("evidence_text", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("entity_type", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["entity_pk"], ["entities.entity_pk"]),
        sa.ForeignKeyConstraint(["chunk_pk"], ["chunks.chunk_pk"]),
        sa.PrimaryKeyConstraint("evidence_id"),
        sa.UniqueConstraint(
            "workspace_id", "entity_pk", "chunk_pk", name="uq_entity_chunk_evidence"
        ),
    )
    op.create_table(
        "relation_chunks",
        sa.Column("evidence_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("relation_pk", sa.String(length=255), nullable=False),
        sa.Column("chunk_pk", sa.String(length=255), nullable=False),
        sa.Column("evidence_text", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("keywords", sa.Text(), nullable=False, server_default=""),
        sa.Column("weight_contribution", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["relation_pk"], ["relations.relation_pk"]),
        sa.ForeignKeyConstraint(["chunk_pk"], ["chunks.chunk_pk"]),
        sa.PrimaryKeyConstraint("evidence_id"),
        sa.UniqueConstraint(
            "workspace_id", "relation_pk", "chunk_pk", name="uq_relation_chunk_evidence"
        ),
    )
    op.create_table(
        "vector_pointers",
        sa.Column("pointer_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("vector_kind", sa.String(length=32), nullable=False),
        sa.Column("logical_id", sa.String(length=255), nullable=False),
        sa.Column("physical_id", sa.String(length=512), nullable=False),
        sa.Column("aggregate_revision", sa.Integer(), nullable=False),
        sa.Column("generation_id", sa.String(length=255), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("pointer_id"),
        sa.UniqueConstraint(
            "workspace_id", "vector_kind", "logical_id", name="uq_active_vector_pointer"
        ),
    )
    op.create_table(
        "extraction_cache",
        sa.Column("cache_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("cache_key", sa.String(length=512), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("cache_id"),
        sa.UniqueConstraint("workspace_id", "cache_key", name="uq_extraction_cache_key"),
    )
    op.create_table(
        "document_leases",
        sa.Column("lease_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("document_id", sa.String(length=255), nullable=False),
        sa.Column("owner_id", sa.String(length=255), nullable=False),
        sa.Column("fencing_token", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("renewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("lease_id"),
        sa.UniqueConstraint("workspace_id", "document_id", name="uq_document_lease"),
    )
    op.create_table(
        "gc_leases",
        sa.Column("lease_name", sa.String(length=128), nullable=False),
        sa.Column("owner_id", sa.String(length=255), nullable=False),
        sa.Column("fencing_token", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("renewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("lease_name"),
    )
    op.create_table(
        "gc_jobs",
        sa.Column("job_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("vector_kind", sa.String(length=32), nullable=False),
        sa.Column("logical_id", sa.String(length=255), nullable=False),
        sa.Column("physical_id", sa.String(length=512), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.Column("eligible_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rollback_protected", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_timestamps(),
        sa.PrimaryKeyConstraint("job_id"),
    )
    op.create_index("ix_gc_jobs_due", "gc_jobs", ["state", "next_retry_at"])
    op.create_table(
        "background_worker_status",
        sa.Column("worker_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False, server_default="default"),
        sa.Column("worker_kind", sa.String(length=64), nullable=False),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.PrimaryKeyConstraint("worker_id"),
    )
    op.create_table(
        "reindex_jobs",
        sa.Column("job_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("requested_by", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("job_id"),
    )
    op.create_table(
        "reindex_job_items",
        sa.Column("item_id", sa.String(length=255), nullable=False),
        sa.Column("job_id", sa.String(length=255), nullable=False),
        sa.Column("document_id", sa.String(length=255), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["reindex_jobs.job_id"]),
        sa.PrimaryKeyConstraint("item_id"),
        sa.UniqueConstraint("job_id", "document_id", name="uq_reindex_job_document"),
    )


def downgrade() -> None:
    for table in (
        "reindex_job_items",
        "reindex_jobs",
        "background_worker_status",
        "gc_jobs",
        "gc_leases",
        "document_leases",
        "extraction_cache",
        "vector_pointers",
        "relation_chunks",
        "entity_chunks",
        "relation_revisions",
        "entity_revisions",
        "relations",
        "entities",
        "chunks",
        "document_generations",
        "workspaces",
    ):
        op.drop_table(table)
    op.drop_column("ingestion_attempts", "workspace_id")
    op.drop_column("documents", "active_generation_id")
    op.drop_column("documents", "workspace_id")
