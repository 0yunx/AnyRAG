"""Add the authoritative workspace retrieval-cache version.

Revision ID: 20260726_workspace_index_version
Revises: 20260726_source_generation_diagnostics
Create Date: 2026-07-26
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "20260726_workspace_index_version"
down_revision: str | Sequence[str] | None = "20260726_source_generation_diagnostics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "index_version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )


def downgrade() -> None:
    op.drop_column("workspaces", "index_version")
