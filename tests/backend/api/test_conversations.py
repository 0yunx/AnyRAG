"""Conversation API route tests exercise injected services only."""

from dataclasses import dataclass
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from backend.agents.rag_agent import AgentChatWorkflow
from backend.api.app import AppServices, create_app
from backend.core.contracts import RagAnswer, RagSource
from backend.persistence.conversation_repository import ConversationRepository
import asyncio


def _sync(coro):
    return asyncio.run(coro)


def _upgrade(database_url: str) -> None:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


@dataclass
class FakeAnswerWorkflow:
    result: RagAnswer | Exception

    async def answer(self, *, question: str, options: object, context: object) -> RagAnswer:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _client(tmp_path: Path, *, conversations: ConversationRepository) -> TestClient:
    rag = FakeAnswerWorkflow(
        RagAnswer("answered", "Grounded answer", [RagSource("doc", "chunk", "guide.md", 0.7, "excerpt")])
    )
    agent = AgentChatWorkflow(answer_rag=rag, runtime=_NoopRuntime())
    return TestClient(
        create_app(
            AppServices(
                answer_rag=rag,
                chat_agent=agent,
                rerank_candidate_top_k=20,
                conversations=conversations,
            )
        )
    )


@dataclass
class _NoopRuntime:
    async def run(self, *, question: str, rag_tool: object, context: object) -> None:
        return None


def test_create_conversation_returns_session_without_turns(tmp_path: Path) -> None:
    database_url = f"sqlite:///{(tmp_path / 'conversations.sqlite3').as_posix()}"
    _upgrade(database_url)
    conversations = ConversationRepository(database_url)
    client = _client(tmp_path, conversations=conversations)

    response = client.post("/api/conversations", json={"title": "My chat"})
    assert response.status_code == 201
    body = response.json()
    assert body["title"] == "My chat"
    assert body["turns"] == []
    assert body["session_id"]


def test_list_conversations_returns_descending_summaries(tmp_path: Path) -> None:
    database_url = f"sqlite:///{(tmp_path / 'conv.sqlite3').as_posix()}"
    _upgrade(database_url)
    conversations = ConversationRepository(database_url)
    first = _sync(conversations.create_session(title="first"))
    _sync(
        conversations.add_turn(
            session_id=first.session_id,
            question="hello",
            mode="rag",
            retrieval_mode="mix",
            top_k=5,
            status="answered",
            answer="world",
            sources_json="[]",
        )
    )
    client = _client(tmp_path, conversations=conversations)
    response = client.get("/api/conversations?limit=20")
    assert response.status_code == 200
    summaries = response.json()
    assert len(summaries) == 1
    assert summaries[0]["session_id"] == first.session_id
    assert summaries[0]["turn_count"] == 1
    assert summaries[0]["last_question"] == "hello"


def test_get_conversation_returns_turns_in_order(tmp_path: Path) -> None:
    database_url = f"sqlite:///{(tmp_path / 'detail.sqlite3').as_posix()}"
    _upgrade(database_url)
    conversations = ConversationRepository(database_url)
    session = _sync(conversations.create_session(title="order"))
    for q in ("one", "two"):
        _sync(
            conversations.add_turn(
                session_id=session.session_id,
                question=q,
                mode="rag",
                retrieval_mode="mix",
                top_k=5,
                status="answered",
                answer=f"a-{q}",
                sources_json="[]",
            )
        )
    client = _client(tmp_path, conversations=conversations)
    response = client.get(f"/api/conversations/{session.session_id}")
    assert response.status_code == 200
    body = response.json()
    assert [t["turn_no"] for t in body["turns"]] == [1, 2]
    assert [t["question"] for t in body["turns"]] == ["one", "two"]


def test_get_unknown_conversation_returns_404(tmp_path: Path) -> None:
    database_url = f"sqlite:///{(tmp_path / 'missing.sqlite3').as_posix()}"
    _upgrade(database_url)
    conversations = ConversationRepository(database_url)
    client = _client(tmp_path, conversations=conversations)
    response = client.get("/api/conversations/does-not-exist")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "conversation_not_found"


def test_delete_conversation_cascades_turns(tmp_path: Path) -> None:
    database_url = f"sqlite:///{(tmp_path / 'del.sqlite3').as_posix()}"
    _upgrade(database_url)
    conversations = ConversationRepository(database_url)
    session = _sync(conversations.create_session(title="del"))
    _sync(
        conversations.add_turn(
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
    client = _client(tmp_path, conversations=conversations)
    delete_response = client.delete(f"/api/conversations/{session.session_id}")
    assert delete_response.status_code == 204
    assert _sync(conversations.get_session(session.session_id)) is None


def test_ask_without_session_id_is_backward_compatible(tmp_path: Path) -> None:
    database_url = f"sqlite:///{(tmp_path / 'noss.sqlite3').as_posix()}"
    _upgrade(database_url)
    conversations = ConversationRepository(database_url)
    client = _client(tmp_path, conversations=conversations)
    response = client.post(
        "/api/rag/ask",
        json={"question": "What is indexed?", "similarity_top_k": 2},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "answered"
    assert "session_id" not in body or body["session_id"] is None
    assert _sync(conversations.list_sessions()) == []


def test_ask_with_session_id_persists_turn_and_returns_ids(tmp_path: Path) -> None:
    database_url = f"sqlite:///{(tmp_path / 'withss.sqlite3').as_posix()}"
    _upgrade(database_url)
    conversations = ConversationRepository(database_url)
    session = _sync(conversations.create_session(title="persist"))
    client = _client(tmp_path, conversations=conversations)
    response = client.post(
        "/api/rag/ask",
        json={
            "question": "What is indexed?",
            "similarity_top_k": 2,
            "session_id": session.session_id,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == session.session_id
    assert body["turn_id"]
    detail = _sync(conversations.get_session(session.session_id))
    assert detail is not None
    assert len(detail.turns) == 1
    turn = detail.turns[0]
    assert turn.question == "What is indexed?"
    assert turn.status == "answered"
    assert "guide.md" in turn.sources_json
