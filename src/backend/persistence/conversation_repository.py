"""Async repository for conversation session and turn persistence.

Reuses the same SQLite database and engine pattern as the graph repository.
Cascade delete of turns is explicit because SQLite does not enforce foreign
keys unless ``PRAGMA foreign_keys`` is enabled per-connection.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from backend.core.graph import DEFAULT_WORKSPACE_ID
from backend.persistence.conversation_models import ConversationSession, ConversationTurn
from backend.persistence.graph_repository import async_database_url


@dataclass(frozen=True)
class ConversationSessionSummary:
    """Workspace-scoped summary row for conversation list views."""

    session_id: str
    workspace_id: str
    title: str
    turn_count: int
    last_question: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class ConversationTurnRecord:
    """One persisted question-answer turn."""

    turn_id: str
    session_id: str
    turn_no: int
    question: str
    mode: str
    retrieval_mode: str
    top_k: int
    status: str
    answer: str
    sources_json: str
    error: str | None
    request_id: str | None
    created_at: datetime


@dataclass(frozen=True)
class ConversationDetail:
    """A session plus its turns in ascending turn order."""

    session_id: str
    workspace_id: str
    title: str
    created_at: datetime
    updated_at: datetime
    turns: list[ConversationTurnRecord]


class ConversationRepository:
    """Async conversation session and turn storage."""

    def __init__(
        self,
        database_url: str,
        *,
        workspace_id: str = DEFAULT_WORKSPACE_ID,
        engine: AsyncEngine | None = None,
    ) -> None:
        if not workspace_id.strip():
            raise ValueError("workspace_id must not be blank.")
        self.workspace_id = workspace_id
        self._engine: AsyncEngine = engine or create_async_engine(
            async_database_url(database_url), pool_pre_ping=True
        )
        self._owns_engine = engine is None
        self._sessions = async_sessionmaker(self._engine, expire_on_commit=False)

    async def close(self) -> None:
        if self._owns_engine:
            await self._engine.dispose()

    async def ping(self) -> None:
        try:
            async with self._sessions() as session:
                await session.execute(select(1))
        except SQLAlchemyError as error:
            raise ConversationStoreError("Conversation health check failed.") from error

    async def create_session(
        self,
        *,
        title: str,
        session_id: str | None = None,
    ) -> ConversationSession:
        now = datetime.now(timezone.utc)
        resolved_id = session_id or uuid4().hex
        record = ConversationSession(
            session_id=resolved_id,
            workspace_id=self.workspace_id,
            title=title,
            created_at=now,
            updated_at=now,
        )
        try:
            async with self._sessions() as session, session.begin():
                session.add(record)
        except SQLAlchemyError as error:
            raise ConversationStoreError("Could not create conversation session.") from error
        return record

    async def list_sessions(self, *, limit: int = 20) -> list[ConversationSessionSummary]:
        try:
            async with self._sessions() as session:
                latest_turn = (
                    select(
                        ConversationTurn.session_id.label("turn_session_id"),
                        func.max(ConversationTurn.turn_no).label("max_turn_no"),
                        func.count(ConversationTurn.turn_id).label("turn_count"),
                    )
                    .group_by(ConversationTurn.session_id)
                    .subquery()
                )
                last_question = (
                    select(ConversationTurn.question)
                    .where(ConversationTurn.session_id == ConversationSession.session_id)
                    .order_by(ConversationTurn.turn_no.desc())
                    .limit(1)
                    .scalar_subquery()
                )
                rows = (
                    await session.execute(
                        select(
                            ConversationSession.session_id,
                            ConversationSession.workspace_id,
                            ConversationSession.title,
                            func.coalesce(latest_turn.c.turn_count, 0).label("turn_count"),
                            last_question.label("last_question"),
                            ConversationSession.created_at,
                            ConversationSession.updated_at,
                        )
                        .outerjoin(
                            latest_turn,
                            latest_turn.c.turn_session_id == ConversationSession.session_id,
                        )
                        .where(ConversationSession.workspace_id == self.workspace_id)
                        .order_by(ConversationSession.updated_at.desc())
                        .limit(limit)
                    )
                ).all()
                return [
                    ConversationSessionSummary(
                        session_id=row.session_id,
                        workspace_id=row.workspace_id,
                        title=row.title,
                        turn_count=row.turn_count,
                        last_question=row.last_question,
                        created_at=row.created_at,
                        updated_at=row.updated_at,
                    )
                    for row in rows
                ]
        except SQLAlchemyError as error:
            raise ConversationStoreError("Could not list conversation sessions.") from error

    async def get_session(self, session_id: str) -> ConversationDetail | None:
        try:
            async with self._sessions() as session:
                header = (
                    await session.execute(
                        select(ConversationSession).where(
                            ConversationSession.session_id == session_id,
                            ConversationSession.workspace_id == self.workspace_id,
                        )
                    )
                ).scalar_one_or_none()
                if header is None:
                    return None
                turn_rows = (
                    await session.execute(
                        select(ConversationTurn)
                        .where(ConversationTurn.session_id == session_id)
                        .order_by(ConversationTurn.turn_no.asc())
                    )
                ).scalars().all()
                return ConversationDetail(
                    session_id=header.session_id,
                    workspace_id=header.workspace_id,
                    title=header.title,
                    created_at=header.created_at,
                    updated_at=header.updated_at,
                    turns=[_turn_record(row) for row in turn_rows],
                )
        except SQLAlchemyError as error:
            raise ConversationStoreError("Could not read conversation session.") from error

    async def add_turn(
        self,
        *,
        session_id: str,
        question: str,
        mode: Literal["rag", "agent"],
        retrieval_mode: str,
        top_k: int,
        status: Literal["answered", "no_match", "error"],
        answer: str,
        sources_json: str,
        error: str | None = None,
        request_id: str | None = None,
    ) -> ConversationTurnRecord:
        try:
            async with self._sessions() as session, session.begin():
                header = (
                    await session.execute(
                        select(ConversationSession).where(
                            ConversationSession.session_id == session_id,
                            ConversationSession.workspace_id == self.workspace_id,
                        )
                    )
                ).scalar_one_or_none()
                if header is None:
                    raise ConversationNotFoundError(
                        "The conversation session does not exist."
                    )
                max_turn_no = (
                    await session.execute(
                        select(func.max(ConversationTurn.turn_no)).where(
                            ConversationTurn.session_id == session_id
                        )
                    )
                ).scalar_one()
                next_turn_no = (max_turn_no or 0) + 1
                now = datetime.now(timezone.utc)
                record = ConversationTurn(
                    turn_id=uuid4().hex,
                    session_id=session_id,
                    turn_no=next_turn_no,
                    question=question,
                    mode=mode,
                    retrieval_mode=retrieval_mode,
                    top_k=top_k,
                    status=status,
                    answer=answer,
                    sources_json=sources_json,
                    error=error,
                    request_id=request_id,
                    created_at=now,
                )
                session.add(record)
                header.updated_at = now
        except ConversationNotFoundError:
            raise
        except SQLAlchemyError as error:
            raise ConversationStoreError("Could not append a conversation turn.") from error
        return _turn_record(record)

    async def delete_session(self, session_id: str) -> None:
        try:
            async with self._sessions() as session, session.begin():
                header = (
                    await session.execute(
                        select(ConversationSession).where(
                            ConversationSession.session_id == session_id,
                            ConversationSession.workspace_id == self.workspace_id,
                        )
                    )
                ).scalar_one_or_none()
                if header is None:
                    return
                await session.execute(
                    delete(ConversationTurn).where(
                        ConversationTurn.session_id == session_id
                    )
                )
                await session.execute(
                    delete(ConversationSession).where(
                        ConversationSession.session_id == session_id
                    )
                )
        except SQLAlchemyError as error:
            raise ConversationStoreError("Could not delete conversation session.") from error


def _turn_record(row: ConversationTurn) -> ConversationTurnRecord:
    return ConversationTurnRecord(
        turn_id=row.turn_id,
        session_id=row.session_id,
        turn_no=row.turn_no,
        question=row.question,
        mode=row.mode,
        retrieval_mode=row.retrieval_mode,
        top_k=row.top_k,
        status=row.status,
        answer=row.answer,
        sources_json=row.sources_json,
        error=row.error,
        request_id=row.request_id,
        created_at=row.created_at,
    )


class ConversationStoreError(RuntimeError):
    """Raised when SQLite cannot record conversation state."""


class ConversationNotFoundError(RuntimeError):
    """Raised when a referenced conversation session does not exist."""
