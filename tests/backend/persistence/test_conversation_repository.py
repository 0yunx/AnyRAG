"""Conversation repository session/turn CRUD and cascade behavior tests."""

import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest

from backend.persistence.conversation_repository import (
    ConversationNotFoundError,
    ConversationRepository,
)


def _upgrade(database_url: str) -> None:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


@pytest.fixture
def repository(tmp_path: Path) -> ConversationRepository:
    database_url = f"sqlite:///{(tmp_path / 'conversations.sqlite3').as_posix()}"
    _upgrade(database_url)
    return ConversationRepository(database_url)


def test_create_session_returns_id_and_default_title(repository: ConversationRepository) -> None:
    session = asyncio.run(repository.create_session(title="first session"))
    assert session.session_id
    assert session.title == "first session"
    assert session.workspace_id == "default"


def test_list_sessions_returns_descending_summary_with_counts(
    repository: ConversationRepository,
) -> None:
    first = asyncio.run(repository.create_session(title="first"))
    second = asyncio.run(repository.create_session(title="second"))
    asyncio.run(
        repository.add_turn(
            session_id=second.session_id,
            question="hello",
            mode="rag",
            retrieval_mode="mix",
            top_k=5,
            status="answered",
            answer="world",
            sources_json="[]",
        )
    )
    summaries = asyncio.run(repository.list_sessions(limit=20))
    assert [s.session_id for s in summaries] == [second.session_id, first.session_id]
    assert summaries[0].turn_count == 1
    assert summaries[0].last_question == "hello"
    assert summaries[1].turn_count == 0
    assert summaries[1].last_question is None


def test_get_session_returns_turns_in_ascending_order(repository: ConversationRepository) -> None:
    session = asyncio.run(repository.create_session(title="order"))
    for question in ("one", "two", "three"):
        asyncio.run(
            repository.add_turn(
                session_id=session.session_id,
                question=question,
                mode="rag",
                retrieval_mode="mix",
                top_k=5,
                status="answered",
                answer=f"answer-{question}",
                sources_json="[]",
            )
        )
    detail = asyncio.run(repository.get_session(session.session_id))
    assert detail is not None
    assert [t.turn_no for t in detail.turns] == [1, 2, 3]
    assert [t.question for t in detail.turns] == ["one", "two", "three"]


def test_add_turn_autoincrements_turn_no(repository: ConversationRepository) -> None:
    session = asyncio.run(repository.create_session(title="inc"))
    turn1 = asyncio.run(
        repository.add_turn(
            session_id=session.session_id,
            question="q1",
            mode="rag",
            retrieval_mode="direct",
            top_k=3,
            status="answered",
            answer="a1",
            sources_json="[]",
        )
    )
    turn2 = asyncio.run(
        repository.add_turn(
            session_id=session.session_id,
            question="q2",
            mode="agent",
            retrieval_mode="entity",
            top_k=4,
            status="no_match",
            answer="",
            sources_json="[]",
        )
    )
    assert turn1.turn_no == 1
    assert turn2.turn_no == 2


def test_add_turn_unknown_session_raises(repository: ConversationRepository) -> None:
    with pytest.raises(ConversationNotFoundError):
        asyncio.run(
            repository.add_turn(
                session_id="missing",
                question="q",
                mode="rag",
                retrieval_mode="mix",
                top_k=5,
                status="answered",
                answer="a",
                sources_json="[]",
            )
        )


def test_delete_session_cascades_turns(repository: ConversationRepository) -> None:
    session = asyncio.run(repository.create_session(title="cascade"))
    asyncio.run(
        repository.add_turn(
            session_id=session.session_id,
            question="q",
            mode="rag",
            retrieval_mode="mix",
            top_k=5,
            status="answered",
            answer="a",
            sources_json="[]",
        )
    )
    asyncio.run(repository.delete_session(session.session_id))
    assert asyncio.run(repository.get_session(session.session_id)) is None
    summaries = asyncio.run(repository.list_sessions())
    assert all(s.session_id != session.session_id for s in summaries)


def test_delete_unknown_session_is_idempotent(repository: ConversationRepository) -> None:
    asyncio.run(repository.delete_session("does-not-exist"))


def test_sessions_scoped_by_workspace(tmp_path: Path) -> None:
    database_url = f"sqlite:///{(tmp_path / 'scoped.sqlite3').as_posix()}"
    _upgrade(database_url)
    default_repo = ConversationRepository(database_url, workspace_id="default")
    tenant_repo = ConversationRepository(database_url, workspace_id="tenant")
    default_session = asyncio.run(default_repo.create_session(title="default"))
    asyncio.run(
        default_repo.add_turn(
            session_id=default_session.session_id,
            question="q",
            mode="rag",
            retrieval_mode="mix",
            top_k=5,
            status="answered",
            answer="a",
            sources_json="[]",
        )
    )
    assert asyncio.run(tenant_repo.get_session(default_session.session_id)) is None
    assert asyncio.run(tenant_repo.list_sessions()) == []


def test_turn_records_persist_error_and_request_id(repository: ConversationRepository) -> None:
    session = asyncio.run(repository.create_session(title="err"))
    turn = asyncio.run(
        repository.add_turn(
            session_id=session.session_id,
            question="q",
            mode="rag",
            retrieval_mode="mix",
            top_k=5,
            status="error",
            answer="",
            sources_json="[]",
            error="boom",
            request_id="req-123",
        )
    )
    assert turn.error == "boom"
    assert turn.request_id == "req-123"
    detail = asyncio.run(repository.get_session(session.session_id))
    assert detail is not None
    assert detail.turns[0].error == "boom"
    assert detail.turns[0].request_id == "req-123"
