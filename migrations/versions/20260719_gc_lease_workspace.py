"""Scope GC leases by workspace.

Revision ID: 20260719_gc_lease_workspace
Revises: 20260719_workspace_document_identity
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260719_gc_lease_workspace"
down_revision: str | Sequence[str] | None = "20260719_workspace_document_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "gc_leases",
        sa.Column("workspace_id", sa.String(length=128), nullable=False, server_default="default"),
    )


def downgrade() -> None:
    op.drop_column("gc_leases", "workspace_id")
