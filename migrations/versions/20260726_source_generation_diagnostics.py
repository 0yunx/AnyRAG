"""Persist typed diagnostics owned by one source generation.

Revision ID: 20260726_source_generation_diagnostics
Revises: 20260726_source_document_records
Create Date: 2026-07-26
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "20260726_source_generation_diagnostics"
down_revision: str | Sequence[str] | None = "20260726_source_document_records"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "source_generation_diagnostics",
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("source_generation_id", sa.String(length=255), nullable=False),
        sa.Column("diagnostic_index", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=128), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("relative_locator", sa.String(length=1024), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("row_number", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_generation_id"],
            ["source_generations.source_generation_id"],
            name="fk_source_diagnostic_generation",
        ),
        sa.PrimaryKeyConstraint(
            "workspace_id",
            "source_generation_id",
            "diagnostic_index",
            name="pk_source_generation_diagnostic",
        ),
    )
    op.create_index(
        "ix_source_diagnostics_active",
        "source_generation_diagnostics",
        ["workspace_id", "source_generation_id", "severity"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_source_diagnostics_active",
        table_name="source_generation_diagnostics",
    )
    op.drop_table("source_generation_diagnostics")
