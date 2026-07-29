"""Authentication selects immutable workspace services at the HTTP boundary."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import jwt
import pytest
from fastapi.testclient import TestClient

from backend.api.app import AppServices, WorkspaceRuntime, create_app
from backend.auth import AuthHandler, parse_auth_settings
from backend.core.contracts import (
    ContextBudgetReport,
    QueryOptions,
    RagAnswer,
    RerankerReport,
    RetrievalReport,
)
from backend.loaders.document_source import DocumentNotFoundError
from backend.logging import InvocationContext
from backend.logging.trace_reader import TraceSummary
from backend.persistence.graph_repository import ReindexJobSnapshot
from backend.workflows.document_indexing import IndexDocumentResult
from backend.workflows.document_library import (
    DocumentDetail,
    DocumentLibrary,
    DocumentSummary,
)
from backend.workflows.gc_runtime import GcRunResult
from backend.workflows.retrieve_rag import RagRetrievalResult


class NamedDocuments(DocumentLibrary):
    def __init__(self, name: str) -> None:
        self.name = name
        self.deleted: list[str] = []

    def _named_summary(self, file_name: str | None = None) -> DocumentSummary:
        return DocumentSummary(
            document_id=f"doc-{self.name}",
            file_name=file_name or f"{self.name}.md",
            status="indexed",
            chunk_count=1 if self.name == "admin" else 2,
            updated_at=None,
            content_hash="hash",
            error_code=None,
        )

    def _require_own_document(self, document_id: str) -> None:
        if document_id != f"doc-{self.name}":
            raise DocumentNotFoundError("The requested document does not exist.")

    def list(self) -> list[DocumentSummary]:
        return [self._named_summary()]

    def upload(
        self,
        *,
        file_name: str,
        content: bytes,
        media_type: str | None = None,
    ) -> DocumentSummary:
        del content, media_type
        return self._named_summary(file_name)

    async def detail_async(self, document_id: str) -> DocumentDetail:
        self._require_own_document(document_id)
        return DocumentDetail(self._named_summary(), ())

    def index_document(self, document_id: str) -> IndexDocumentResult:
        self._require_own_document(document_id)
        return IndexDocumentResult(
            status="indexed",
            chunk_count=1 if self.name == "admin" else 2,
        )

    def delete(self, document_id: str) -> None:
        self._require_own_document(document_id)
        self.deleted.append(document_id)


@dataclass
class NamedAnswer:
    name: str
    route: str

    async def answer(
        self,
        *,
        question: str,
        options: QueryOptions,
        context: InvocationContext,
    ) -> RagAnswer:
        del question, options, context
        return RagAnswer("answered", f"{self.route}-{self.name}", ())


@dataclass
class NamedRetrieval:
    name: str

    async def retrieve(
        self,
        *,
        question: str,
        options: QueryOptions,
        context: InvocationContext,
    ) -> RagRetrievalResult:
        del question, context
        return RagRetrievalResult(
            status="no_match",
            vector_recall=(),
            candidates=(),
            prompt="",
            contexts=(),
            entities=(),
            relations=(),
            retrieval=RetrievalReport(options.retrieval_mode, ("direct",)),
            reranker=RerankerReport("not_requested"),
            budget=ContextBudgetReport(12_000, 5_000, 1_200, 3_800, 0),
        )


@dataclass
class NamedReindex:
    name: str

    def _job(self) -> ReindexJobSnapshot:
        now = datetime.now(UTC)
        return ReindexJobSnapshot(
            job_id=f"job-{self.name}",
            state="RUNNING",
            requested_by="admin",
            created_at=now,
            updated_at=now,
            finished_at=None,
            items=(),
        )

    async def create_job(self, document_ids: list[str] | None = None) -> ReindexJobSnapshot:
        del document_ids
        return self._job()

    async def status(self, job_id: str) -> ReindexJobSnapshot | None:
        return self._job() if job_id == f"job-{self.name}" else None


@dataclass
class NamedTraces:
    name: str

    def list(self) -> list[TraceSummary]:
        return [
            TraceSummary(
                trace_id=f"trace-{self.name}",
                route="/rag/ask",
                outcome="succeeded",
                started_at="2026-07-27T00:00:00Z",
                duration_ms=1,
                model="test-model",
                error_category=None,
            )
        ]

    def detail(self, trace_id: str) -> dict[str, object] | None:
        if trace_id != f"trace-{self.name}":
            return None
        return {"trace_id": trace_id, "workspace": self.name}


def _services(name: str) -> AppServices:
    async def recover() -> int:
        return 1 if name == "admin" else 2

    async def collect() -> GcRunResult:
        count = 1 if name == "admin" else 2
        return GcRunResult(count, count, 0, 0, True)

    return AppServices(
        answer_rag=cast(Any, NamedAnswer(name, "ask")),
        chat_agent=cast(Any, NamedAnswer(name, "chat")),
        rerank_candidate_top_k=20,
        documents=NamedDocuments(name),
        traces=cast(Any, NamedTraces(name)),
        admin_token="ops-secret",
        recover_graph=recover,
        collect_graph=collect,
        reindex=cast(Any, NamedReindex(name)),
        retrieve_rag=cast(Any, NamedRetrieval(name)),
        embedding_model=f"embedding-{name}",
    )


def _handler(*, whitelist_paths: str = "") -> AuthHandler:
    return AuthHandler(
        parse_auth_settings(
            auth_accounts="admin:admin123,user1:user123",
            token_secret="test-token-secret-at-least-32-bytes",
            default_account="admin",
            whitelist_paths=whitelist_paths,
        )
    )


def _client(handler: AuthHandler | None = None) -> tuple[TestClient, AuthHandler]:
    handler = handler or _handler()
    user_workspace = handler.workspace_for_username("user1", base_workspace_id="default")
    return (
        TestClient(
            create_app(
                auth_handler=handler,
                workspace_services={
                    "default": _services("admin"),
                    user_workspace: _services("user1"),
                },
            )
        ),
        handler,
    )


def _login(client: TestClient, username: str, password: str) -> str:
    response = client.post("/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return cast(str, response.json()["access_token"])


def _headers(token: str, *, admin: bool = False) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if admin:
        headers["X-Admin-Token"] = "ops-secret"
    return headers


def test_config_login_and_protected_route_contract() -> None:
    client, _ = _client()

    config = client.get("/auth/config")
    assert config.status_code == 200
    assert config.json() == {
        "auth_configured": True,
        "auth_mode": "enabled",
        "access_token": None,
        "token_type": None,
        "username": None,
        "role": None,
    }
    assert client.get("/health").status_code == 200
    assert client.get("/health/ready").status_code == 200

    rejected = client.get("/api/documents")
    assert rejected.status_code == 401
    assert rejected.json()["error"]["code"] == "auth_unauthorized"
    assert rejected.headers["X-Request-ID"]

    wrong = client.post("/login", json={"username": "admin", "password": "wrong"})
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "auth_unauthorized"


def test_accounts_select_isolated_services_and_ignore_workspace_headers() -> None:
    client, _ = _client()
    admin_token = _login(client, "admin", "admin123")
    user_token = _login(client, "user1", "user123")

    admin = client.get(
        "/api/documents",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    user = client.get(
        "/api/documents",
        headers={
            "Authorization": f"Bearer {user_token}",
            "LIGHTRAG-WORKSPACE": "default",
            "X-Workspace-ID": "default",
        },
    )

    assert admin.json()[0]["file_name"] == "admin.md"
    assert user.json()[0]["file_name"] == "user1.md"

    admin_traces = client.get(
        "/api/traces",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    user_traces = client.get(
        "/api/traces",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert admin_traces.json()[0]["trace_id"] == "trace-admin"
    assert user_traces.json()[0]["trace_id"] == "trace-user1"

    user_trace_detail = client.get(
        "/api/traces/trace-user1",
        headers=_headers(user_token),
    )
    foreign_trace_detail = client.get(
        "/api/traces/trace-admin",
        headers=_headers(user_token),
    )
    assert user_trace_detail.json()["workspace"] == "user1"
    assert foreign_trace_detail.status_code == 404

    admin_recovery = client.post(
        "/api/admin/recovery",
        headers={
            "Authorization": f"Bearer {admin_token}",
            "X-Admin-Token": "ops-secret",
        },
    )
    user_recovery = client.post(
        "/api/admin/recovery",
        headers={
            "Authorization": f"Bearer {user_token}",
            "X-Admin-Token": "ops-secret",
        },
    )
    assert admin_recovery.json() == {"recovered": 1}
    assert user_recovery.json() == {"recovered": 2}


def test_document_routes_never_cross_account_workspaces() -> None:
    client, _ = _client()
    tokens = {
        "admin": _login(client, "admin", "admin123"),
        "user1": _login(client, "user1", "user123"),
    }

    for name, other in (("admin", "user1"), ("user1", "admin")):
        headers = {
            **_headers(tokens[name]),
            "Content-Type": "text/markdown",
            "X-File-Name": "shared.md",
            "X-Workspace-ID": f"account-forged-{other}",
        }
        upload = client.post("/api/documents", content=b"# shared", headers=headers)
        detail = client.get(
            f"/api/documents/doc-{name}",
            headers=_headers(tokens[name]),
        )
        foreign_detail = client.get(
            f"/api/documents/doc-{other}",
            headers=_headers(tokens[name]),
        )
        indexed = client.post(
            f"/api/documents/doc-{name}/index",
            headers=_headers(tokens[name]),
        )
        foreign_delete = client.delete(
            f"/api/documents/doc-{other}",
            headers=_headers(tokens[name]),
        )
        deleted = client.delete(
            f"/api/documents/doc-{name}",
            headers=_headers(tokens[name]),
        )

        assert upload.status_code == 201
        assert upload.json()["document_id"] == f"doc-{name}"
        assert detail.status_code == 200
        assert detail.json()["summary"]["file_name"] == f"{name}.md"
        assert foreign_detail.status_code == 404
        assert indexed.status_code == 200
        assert indexed.json()["chunk_count"] == (1 if name == "admin" else 2)
        assert foreign_delete.status_code == 404
        assert deleted.status_code == 204
        assert deleted.content == b""


def test_retrieval_answer_and_chat_select_account_workflows() -> None:
    client, _ = _client()
    tokens = {
        "admin": _login(client, "admin", "admin123"),
        "user1": _login(client, "user1", "user123"),
    }

    for name, token in tokens.items():
        headers = _headers(token)
        request_body = {"question": "Which workspace is active?"}
        retrieval = client.post("/api/rag/retrieve", json=request_body, headers=headers)
        answer = client.post("/api/rag/ask", json=request_body, headers=headers)
        chat = client.post("/api/agent/chat", json=request_body, headers=headers)

        assert retrieval.status_code == 200
        assert retrieval.json()["configuration"]["embedding_model"] == f"embedding-{name}"
        assert answer.status_code == 200
        assert answer.json()["answer"] == f"ask-{name}"
        assert chat.status_code == 200
        assert chat.json()["answer"] == f"chat-{name}"


def test_gc_and_reindex_select_account_maintenance_services() -> None:
    client, _ = _client()
    tokens = {
        "admin": _login(client, "admin", "admin123"),
        "user1": _login(client, "user1", "user123"),
    }

    for name, token in tokens.items():
        headers = _headers(token, admin=True)
        gc = client.post("/api/admin/gc", headers=headers)
        reindex = client.post(
            "/api/admin/reindex",
            json={"document_ids": [f"doc-{name}"]},
            headers=headers,
        )
        own_status = client.get(f"/api/admin/reindex/job-{name}", headers=headers)
        other = "user1" if name == "admin" else "admin"
        foreign_status = client.get(f"/api/admin/reindex/job-{other}", headers=headers)

        expected_count = 1 if name == "admin" else 2
        assert gc.status_code == 200
        assert gc.json()["claimed"] == expected_count
        assert reindex.status_code == 202
        assert reindex.json()["job_id"] == f"job-{name}"
        assert own_status.status_code == 200
        assert own_status.json()["job_id"] == f"job-{name}"
        assert foreign_status.status_code == 404


def test_near_expiry_token_is_renewed() -> None:
    client, handler = _client()
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "sub": "user1",
            "role": "user",
            "iat": int((now - timedelta(hours=23, minutes=30)).timestamp()),
            "exp": int((now + timedelta(minutes=30)).timestamp()),
            "metadata": {"auth_mode": "enabled"},
        },
        handler.settings.token_secret,
        algorithm="HS256",
    )

    response = client.get(
        "/api/documents",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    renewed = response.headers["X-New-Token"]
    renewed_payload = jwt.decode(
        renewed,
        handler.settings.token_secret,
        algorithms=["HS256"],
    )
    assert renewed_payload["sub"] == "user1"
    assert renewed_payload["exp"] - renewed_payload["iat"] == 24 * 60 * 60


def test_custom_whitelist_uses_only_the_base_workspace() -> None:
    client, _ = _client(_handler(whitelist_paths="/api/documents"))

    response = client.get(
        "/api/documents",
        headers={"X-Workspace-ID": "account-forged"},
    )

    assert response.status_code == 200
    assert response.json()[0]["file_name"] == "admin.md"


def test_guest_mode_preserves_unauthenticated_base_workspace() -> None:
    handler = AuthHandler(
        parse_auth_settings(
            auth_accounts="",
            token_secret=None,
            default_account=None,
            whitelist_paths="",
        )
    )
    client = TestClient(create_app(_services("guest"), auth_handler=handler))

    config = client.get("/auth/config")
    documents = client.get("/api/documents")

    assert config.status_code == 200
    assert config.json()["auth_mode"] == "disabled"
    assert config.json()["access_token"]
    assert documents.status_code == 200
    assert documents.json()[0]["file_name"] == "guest.md"


def test_production_lifespan_builds_unique_workspaces_and_closes_all(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = _handler()
    settings = SimpleNamespace(
        auth=handler.settings,
        graph=SimpleNamespace(workspace_id="default"),
        embedding=SimpleNamespace(backend="openai_compatible"),
    )
    built: list[str] = []
    closed: list[str] = []

    def workspace_settings(_: object, workspace_id: str) -> object:
        return SimpleNamespace(workspace_id=workspace_id)

    async def build_runtime(
        workspace_settings_value: object, embedding_runtime: object | None = None
    ) -> WorkspaceRuntime:
        assert embedding_runtime is None
        workspace_id = cast(Any, workspace_settings_value).workspace_id
        built.append(workspace_id)

        async def close() -> None:
            closed.append(workspace_id)

        return WorkspaceRuntime(_services(workspace_id), close)

    monkeypatch.setattr("backend.composition.load_settings", lambda: settings)
    monkeypatch.setattr("backend.composition.settings_for_workspace", workspace_settings)
    monkeypatch.setattr("backend.api.app._build_workspace_runtime", build_runtime)

    with TestClient(create_app()) as client:
        token = _login(client, "user1", "user123")
        response = client.get(
            "/api/documents",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200

    expected_user = handler.workspace_for_username("user1", base_workspace_id="default")
    assert built == sorted(["default", expected_user])
    assert closed == list(reversed(built))


def test_production_lifespan_closes_built_runtime_when_later_build_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = _handler()
    settings = SimpleNamespace(
        auth=handler.settings,
        graph=SimpleNamespace(workspace_id="default"),
        embedding=SimpleNamespace(backend="openai_compatible"),
    )
    built: list[str] = []
    closed: list[str] = []

    def workspace_settings(_: object, workspace_id: str) -> object:
        return SimpleNamespace(workspace_id=workspace_id)

    async def build_runtime(
        workspace_settings_value: object, embedding_runtime: object | None = None
    ) -> WorkspaceRuntime:
        assert embedding_runtime is None
        workspace_id = cast(Any, workspace_settings_value).workspace_id
        if built:
            raise RuntimeError("second workspace failed")
        built.append(workspace_id)

        async def close() -> None:
            closed.append(workspace_id)

        return WorkspaceRuntime(_services(workspace_id), close)

    monkeypatch.setattr("backend.composition.load_settings", lambda: settings)
    monkeypatch.setattr("backend.composition.settings_for_workspace", workspace_settings)
    monkeypatch.setattr("backend.api.app._build_workspace_runtime", build_runtime)

    with pytest.raises(RuntimeError, match="second workspace failed"):
        with TestClient(create_app()):
            pass

    assert len(built) == 1
    assert closed == built


def test_production_lifespan_shares_one_local_embedding_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = _handler()
    settings = SimpleNamespace(
        auth=handler.settings,
        graph=SimpleNamespace(workspace_id="default"),
        embedding=SimpleNamespace(backend="local_bge_m3"),
        local_embedding=object(),
    )
    shared = SimpleNamespace()
    events: list[str] = []
    received: list[object] = []

    async def start() -> None:
        events.append("model:start")

    async def close_model() -> None:
        events.append("model:close")

    shared.start = start
    shared.aclose = close_model

    def workspace_settings(_: object, workspace_id: str) -> object:
        return SimpleNamespace(workspace_id=workspace_id)

    async def build_runtime(
        workspace_settings_value: object, embedding_runtime: object | None = None
    ) -> WorkspaceRuntime:
        workspace_id = cast(Any, workspace_settings_value).workspace_id
        assert embedding_runtime is shared
        received.append(embedding_runtime)

        async def close() -> None:
            events.append(f"workspace:close:{workspace_id}")

        return WorkspaceRuntime(_services(workspace_id), close)

    monkeypatch.setattr("backend.composition.load_settings", lambda: settings)
    monkeypatch.setattr("backend.composition.settings_for_workspace", workspace_settings)
    monkeypatch.setattr("backend.api.app._build_workspace_runtime", build_runtime)
    monkeypatch.setattr(
        "backend.embeddings.local_bge_m3.runtime.LocalBgeM3Runtime", lambda _: shared
    )

    with TestClient(create_app()):
        assert len(received) == 2
        assert received[0] is received[1]

    assert events[0] == "model:start"
    assert events[-1] == "model:close"
    assert all(event.startswith("workspace:close:") for event in events[1:-1])
