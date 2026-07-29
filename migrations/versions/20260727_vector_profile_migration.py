"""Add vector-profile maintenance state and normalized rollback baselines.

Revision ID: 20260727_vector_profile_migration
Revises: 20260726_workspace_index_version
Create Date: 2026-07-27
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "20260727_vector_profile_migration"
down_revision: str | Sequence[str] | None = "20260726_workspace_index_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "vector_profile_migrations",
        sa.Column("migration_id", sa.String(255), primary_key=True),
        sa.Column("workspace_id", sa.String(128), nullable=False),
        sa.Column("reindex_job_id", sa.String(255), nullable=True),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("from_profile", sa.String(1024), nullable=False),
        sa.Column("to_profile", sa.String(1024), nullable=False),
        sa.Column("baseline_index_version", sa.Integer(), nullable=False),
        sa.Column("expected_chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expected_entity_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expected_relation_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("actual_chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("actual_entity_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("actual_relation_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "evaluation_acknowledged", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("failure_code", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_vector_profile_migration_state",
        "vector_profile_migrations",
        ["workspace_id", "state"],
    )
    op.create_table(
        "vector_profile_source_baselines",
        sa.Column("migration_id", sa.String(255), primary_key=True),
        sa.Column("workspace_id", sa.String(128), primary_key=True),
        sa.Column("source_id", sa.String(255), primary_key=True),
        sa.Column("active_source_generation_id", sa.String(255), nullable=True),
        sa.Column("current_source_version", sa.String(128), nullable=True),
        sa.Column("current_content_hash", sa.String(128), nullable=True),
        sa.Column("parser_id", sa.String(255), nullable=True),
        sa.Column("parser_version", sa.String(128), nullable=True),
        sa.Column("chunking_policy_identity", sa.String(128), nullable=True),
        sa.Column("collection_identity", sa.String(1024), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("last_error_code", sa.String(128), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "vector_profile_document_baselines",
        sa.Column("migration_id", sa.String(255), primary_key=True),
        sa.Column("workspace_id", sa.String(128), primary_key=True),
        sa.Column("document_id", sa.String(255), primary_key=True),
        sa.Column("active_generation_id", sa.String(255), nullable=True),
        sa.Column("current_content_hash", sa.String(128), nullable=True),
        sa.Column("chunking_policy_version", sa.String(128), nullable=True),
        sa.Column("collection_name", sa.String(255), nullable=True),
        sa.Column("embedding_model", sa.String(255), nullable=True),
        sa.Column("embedding_dimension", sa.Integer(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("last_error_code", sa.String(128), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "vector_profile_pointer_baselines",
        sa.Column("migration_id", sa.String(255), primary_key=True),
        sa.Column("workspace_id", sa.String(128), primary_key=True),
        sa.Column("vector_kind", sa.String(32), primary_key=True),
        sa.Column("logical_id", sa.String(255), primary_key=True),
        sa.Column("pointer_id", sa.String(255), nullable=False),
        sa.Column("physical_id", sa.String(512), nullable=False),
        sa.Column("aggregate_revision", sa.Integer(), nullable=False),
        sa.Column("generation_id", sa.String(255), nullable=True),
        sa.Column("source_generation_id", sa.String(255), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("vector_profile_pointer_baselines")
    op.drop_table("vector_profile_document_baselines")
    op.drop_table("vector_profile_source_baselines")
    op.drop_index("ix_vector_profile_migration_state", table_name="vector_profile_migrations")
    op.drop_table("vector_profile_migrations")
