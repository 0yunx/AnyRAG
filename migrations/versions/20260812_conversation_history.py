"""Conversation session and turn persistence.

Revision ID: 20260812_conversation_history
Revises: 20260802_ingestion_jobs
Create Date: 2026-08-12
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "20260812_conversation_history"
down_revision: str | Sequence[str] | None = "20260802_ingestion_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "conversation_sessions",
        sa.Column("session_id", sa.String(length=255), nullable=False),
        sa.Column("workspace_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("session_id"),
    )
    op.create_index(
        "ix_conversation_sessions_workspace_updated",
        "conversation_sessions",
        ["workspace_id", "updated_at"],
    )

    op.create_table(
        "conversation_turns",
        sa.Column("turn_id", sa.String(length=255), nullable=False),
        sa.Column("session_id", sa.String(length=255), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("retrieval_mode", sa.String(length=16), nullable=False),
        sa.Column("top_k", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("sources_json", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("request_id", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["conversation_sessions.session_id"],
            name="fk_conversation_turn_session",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("turn_id"),
        sa.UniqueConstraint(
            "session_id",
            "turn_no",
            name="uq_conversation_turn_no",
        ),
    )
    op.create_index(
        "ix_conversation_turns_session_turn",
        "conversation_turns",
        ["session_id", "turn_no"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_conversation_turns_session_turn",
        table_name="conversation_turns",
    )
    op.drop_table("conversation_turns")
    op.drop_index(
        "ix_conversation_sessions_workspace_updated",
        table_name="conversation_sessions",
    )
    op.drop_table("conversation_sessions")
