"""Conversation session and turn models for persisted question-answer history.

These tables store user-facing conversation history (sessions and their turns)
alongside the existing graph indexing metadata in the same SQLite database.
They are kept in a dedicated module so ``models.py`` stays focused on indexing
state and the conversation boundary does not leak into ingestion ownership.
"""

from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.graph import DEFAULT_WORKSPACE_ID
from backend.persistence.models import Base


class ConversationSession(Base):
    """One conversation session scoped to a workspace."""

    __tablename__ = "conversation_sessions"
    __table_args__ = (
        Index(
            "ix_conversation_sessions_workspace_updated",
            "workspace_id",
            "updated_at",
        ),
    )

    session_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(
        String(128), nullable=False, default=DEFAULT_WORKSPACE_ID
    )
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ConversationTurn(Base):
    """One question-answer turn within a conversation session."""

    __tablename__ = "conversation_turns"
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id"],
            ["conversation_sessions.session_id"],
            ondelete="CASCADE",
            name="fk_conversation_turn_session",
        ),
        UniqueConstraint(
            "session_id",
            "turn_no",
            name="uq_conversation_turn_no",
        ),
        Index(
            "ix_conversation_turns_session_turn",
            "session_id",
            "turn_no",
        ),
    )

    turn_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(255), nullable=False)
    turn_no: Mapped[int] = mapped_column(Integer, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    retrieval_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    top_k: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    sources_json: Mapped[str] = mapped_column(Text, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
