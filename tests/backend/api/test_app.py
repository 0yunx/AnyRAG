"""API tests exercise injected services only; they never construct providers or stores."""

import asyncio
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import logging
from pathlib import Path
from typing import cast

from fastapi.testclient import TestClient
import pytest

from backend.agents.rag_agent import AgentChatWorkflow, RagTool
from backend.api.app import AppServices, _recover_generation_backlog, create_app
from backend.core.contracts import (
    ContextBudgetReport,
    GraphContextReport,
    GraphEntityContext,
    GraphMatchReport,
    GraphRelationContext,
    QueryOptions,
    RagAnswer,
    RagSource,
    RagSynthesisError,
    RerankerReport,
    RetrievalCandidateReport,
    RetrievalReport,
    RerankerNetworkError,
    RerankerServiceError,
    VectorRecallItem,
)
from backend.core.documents import SourceSpan
from backend.logging import InvocationContext
from backend.loaders import markdown_source
from backend.parsers.csv_parser import CsvParser
from backend.parsers.markdown_parser import MarkdownParser
from backend.parsers.pdf_parser import PdfParser
from backend.parsers.registry import ParserRegistry
from backend.health import DependencyProbe, HealthProbeError, HealthService
from backend.persistence.graph_repository import (
    ReindexJobItemSnapshot,
    ReindexJobSnapshot,
    SourceLeaseConflictError,
)
from backend.persistence.vector_profile_migration import VectorProfileMigrationSnapshot
from backend.workflows.document_library import DocumentLibrary, DocumentSummary
from backend.workflows.graph_indexing import GraphIndexingError
from backend.workflows.gc_runtime import GcRunResult
from backend.workflows.retrieve_rag import RagRetrievalResult
from backend.workflows.vector_profile_migration import (
    VectorProfileMigrationError,
    VectorProfileMigrationView,
)
from backend.workflows.source_ingestion import ChunkerPort, IngestionService, SourceLoader
from backend.rerankers.local_installer import (
    ALLOWED_MODEL_REPOSITORY,
    PINNED_MODEL_REVISION,
    LocalRerankerStatus,
)


@dataclass
class FakeAnswerWorkflow:
    result: RagAnswer | Exception
    last_options: QueryOptions | None = None

    async def answer(
        self, *, question: str, options: QueryOptions, context: InvocationContext
    ) -> RagAnswer:
        assert context.trace_id
        self.last_options = options
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@dataclass
class FakeRetrieveWorkflow:
    result: RagRetrievalResult
    last_options: QueryOptions | None = None
    calls: int = 0

    async def retrieve(
        self, *, question: str, options: QueryOptions, context: InvocationContext
    ) -> RagRetrievalResult:
        assert question and context.trace_id
        self.calls += 1
        self.last_options = options
        return self.result


class ToolCallingRuntime:
    async def run(self, *, question: str, rag_tool: RagTool, context: InvocationContext) -> None:
        assert context.trace_id
        await rag_tool(question)


class FakeDocumentLibrary(DocumentLibrary):
    def __init__(self) -> None:
        self.deleted: list[str] = []

    def list(self) -> list[DocumentSummary]:
        return [
            DocumentSummary(
                document_id="doc-1",
                file_name="guide.md",
                status="indexed",
                chunk_count=2,
                updated_at=None,
                content_hash="hash",
                error_code=None,
            )
        ]

    def delete(self, document_id: str) -> None:
        self.deleted.append(document_id)

    def index_document(self, document_id: str) -> None:
        raise GraphIndexingError(f"private indexing failure for {document_id}")


def _validating_document_library() -> DocumentLibrary:
    ingestion = IngestionService(
        loader=cast(SourceLoader, object()),
        registry=ParserRegistry((MarkdownParser(), PdfParser(), CsvParser())),
        chunker=cast(ChunkerPort, object()),
    )
    return DocumentLibrary(ingestion_service=ingestion)


class FakeLocalReranker:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str, bool]] = []
        self.current = LocalRerankerStatus(
            "not_installed", ALLOWED_MODEL_REPOSITORY, PINNED_MODEL_REVISION, 0
        )

    async def status(self) -> LocalRerankerStatus:
        return self.current

    async def start(
        self,
        *,
        supplied_admin_token: str | None,
        repository: str,
        revision: str,
        confirmed: bool,
    ) -> LocalRerankerStatus:
        self.calls.append((supplied_admin_token or "", repository, revision, confirmed))
        self.current = LocalRerankerStatus("installing", repository, revision, 0)
        return self.current

    async def cancel(self) -> LocalRerankerStatus:
        self.current = LocalRerankerStatus(
            "cancelled", self.current.repository, self.current.revision, self.current.progress
        )
        return self.current

    async def aclose(self) -> None:
        return None


class FakeReindexService:
    def __init__(self) -> None:
        self.created: list[list[str] | None] = []
        now = datetime.now(timezone.utc)
        self.job = ReindexJobSnapshot(
            job_id="job-1",
            state="RUNNING",
            requested_by="admin",
            created_at=now,
            updated_at=now,
            finished_at=None,
            items=(
                ReindexJobItemSnapshot(
                    item_id="item-1",
                    document_id="doc-1",
                    state="FAILED",
                    retry_count=1,
                    error_code="indexing_unavailable",
                    updated_at=now,
                ),
            ),
        )

    async def create_job(self, document_ids: list[str] | None = None) -> ReindexJobSnapshot:
        self.created.append(document_ids)
        return self.job

    async def status(self, job_id: str) -> ReindexJobSnapshot | None:
        return self.job if job_id == self.job.job_id else None


class FakeVectorProfileMigration:
    def __init__(self, job: ReindexJobSnapshot) -> None:
        self.job = job
        self.calls: list[tuple[str, bool, bool]] = []
        self.migration = VectorProfileMigrationSnapshot(
            migration_id="migration-1",
            workspace_id="default",
            state="REBUILDING",
            reindex_job_id=job.job_id,
            from_profile="remote-v1",
            to_profile="local-v2",
            baseline_index_version=7,
            expected_counts=(2, 1, 1),
            actual_counts=(0, 0, 0),
            evaluation_acknowledged=False,
            failure_code=None,
        )

    async def status(self) -> VectorProfileMigrationView:
        return VectorProfileMigrationView(self.migration, self.job)

    async def start(self, *, confirmed: bool) -> VectorProfileMigrationView:
        self.calls.append(("start", confirmed, False))
        if not confirmed:
            raise VectorProfileMigrationError(
                "confirmation_required", "Explicit migration confirmation is required."
            )
        return await self.status()

    async def commit(
        self, *, confirmed: bool, evaluation_acknowledged: bool
    ) -> VectorProfileMigrationView:
        self.calls.append(("commit", confirmed, evaluation_acknowledged))
        self.migration = replace(
            self.migration,
            state="COMMITTED",
            actual_counts=self.migration.expected_counts,
            evaluation_acknowledged=evaluation_acknowledged,
        )
        return await self.status()

    async def rollback(self, *, confirmed: bool) -> VectorProfileMigrationView:
        self.calls.append(("rollback", confirmed, False))
        self.migration = replace(self.migration, state="ROLLED_BACK")
        return await self.status()


def _answer() -> RagAnswer:
    return RagAnswer(
        "answered", "Grounded answer", [RagSource("doc", "chunk", "guide.md", 0.7, "excerpt")]
    )


def test_document_openapi_declares_raw_uploads_and_typed_spans() -> None:
    schema = create_app().openapi()

    upload_content = schema["paths"]["/api/documents"]["post"]["requestBody"]["content"]
    assert set(upload_content) == {
        "text/markdown",
        "application/pdf",
        "text/csv",
    }
    span_items = schema["components"]["schemas"]["DocumentChunkResponse"][
        "properties"
    ]["spans"]["items"]
    assert span_items == {"$ref": "#/components/schemas/SourceSpanResponse"}


def _retrieval() -> RagRetrievalResult:
    return RagRetrievalResult(
        status="matched",
        vector_recall=(VectorRecallItem("direct", "chunk", "chunk", 1, 0.8, ("chunk",)),),
        candidates=(
            RetrievalCandidateReport(
                document_id="doc",
                chunk_id="chunk",
                source_path="guide.pdf",
                start_offset=10,
                end_offset=20,
                excerpt="x" * 500,
                pre_rerank_rank=2,
                post_rerank_rank=1,
                rank_change=1,
                duplicate_occurrences=2,
                retrieval_paths=("direct", "entity"),
                route_scores={"direct": 0.8, "entity": 0.9},
                included_in_context=True,
                spans=(
                    SourceSpan(
                        source_id="source",
                        relative_locator="guide.pdf",
                        page_number=2,
                        start_offset=10,
                        end_offset=20,
                        offset_basis="parsed_character",
                    ),
                ),
            ),
        ),
        prompt="private prompt",
        contexts=(),
        entities=(),
        relations=(),
        retrieval=RetrievalReport("mix", ("direct", "entity")),
        reranker=RerankerReport("remote"),
        budget=ContextBudgetReport(12_000, 5_000, 1_200, 3_800, 100),
    )


def _client(
    answer: RagAnswer | Exception, *, documents: DocumentLibrary | None = None
) -> TestClient:
    rag = FakeAnswerWorkflow(answer)
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())
    return TestClient(
        create_app(
            AppServices(
                answer_rag=rag,
                chat_agent=agent,
                rerank_candidate_top_k=20,
                documents=documents,
            )
        )
    )


def test_agent_chat_returns_grounded_sources_and_request_id() -> None:
    response = _client(_answer()).post(
        "/agent/chat", json={"question": "What is indexed?", "similarity_top_k": 2}
    )

    assert response.status_code == 200
    assert response.json()["sources"][0]["source_path"] == "guide.md"
    assert response.headers["X-Request-ID"]


def test_retrieval_mode_is_additive_and_defaults_to_mix() -> None:
    rag = FakeAnswerWorkflow(_answer())
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())
    client = TestClient(create_app(AppServices(rag, agent, rerank_candidate_top_k=20)))

    explicit = client.post(
        "/rag/ask", json={"question": "What is indexed?", "retrieval_mode": "entity"}
    )
    assert explicit.status_code == 200
    assert rag.last_options is not None and rag.last_options.retrieval_mode == "entity"

    defaulted = client.post("/rag/ask", json={"question": "What is indexed?"})
    assert defaulted.status_code == 200
    assert rag.last_options is not None and rag.last_options.retrieval_mode == "mix"


def test_answer_and_agent_share_the_effective_candidate_ceiling() -> None:
    rag = FakeAnswerWorkflow(_answer())
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())
    retrieval = FakeRetrieveWorkflow(_retrieval())
    client = TestClient(
        create_app(
            AppServices(
                rag,
                agent,
                rerank_candidate_top_k=20,
                retrieve_rag=retrieval,  # type: ignore[arg-type]
                retrieval_candidate_top_k=7,
            )
        )
    )

    for path in ("/rag/ask", "/agent/chat"):
        response = client.post(path, json={"question": "What is indexed?"})
        assert response.status_code == 200
        assert rag.last_options is not None
        assert rag.last_options.candidate_top_k == 7

    response = client.post("/rag/retrieve", json={"question": "What is indexed?"})
    assert response.status_code == 200
    assert retrieval.last_options is not None
    assert retrieval.last_options.candidate_top_k == 7


def test_legacy_answer_service_keeps_its_rerank_candidate_ceiling() -> None:
    rag = FakeAnswerWorkflow(_answer())
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())
    client = TestClient(create_app(AppServices(rag, agent, rerank_candidate_top_k=50)))

    response = client.post(
        "/rag/ask",
        json={"question": "What is indexed?", "similarity_top_k": 21},
    )

    assert response.status_code == 200
    assert rag.last_options is not None
    assert rag.last_options.candidate_top_k == 50


@pytest.mark.parametrize("path", ("/rag/retrieve", "/rag/ask", "/agent/chat"))
def test_rag_routes_reject_whitespace_only_questions(path: str) -> None:
    response = _client(_answer()).post(path, json={"question": "   "})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize("path", ("/rag/retrieve", "/rag/ask", "/agent/chat"))
def test_rag_routes_remain_unavailable_until_unified_cutover(path: str) -> None:
    rag = FakeAnswerWorkflow(_answer())
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())
    retrieval = FakeRetrieveWorkflow(_retrieval())

    async def read_path_ready() -> bool:
        return False

    client = TestClient(
        create_app(
            AppServices(
                rag,
                agent,
                rerank_candidate_top_k=20,
                retrieve_rag=retrieval,  # type: ignore[arg-type]
                read_path_ready=read_path_ready,
            )
        )
    )

    response = client.post(path, json={"question": "What is indexed?"})

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "unified_migration_pending"
    assert rag.last_options is None
    assert retrieval.calls == 0


def test_retrieve_route_exposes_bounded_rank_dedup_and_budget_diagnostics() -> None:
    rag = FakeAnswerWorkflow(_answer())
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())
    retrieval = FakeRetrieveWorkflow(_retrieval())
    client = TestClient(
        create_app(
            AppServices(
                rag,
                agent,
                rerank_candidate_top_k=20,
                retrieve_rag=retrieval,  # type: ignore[arg-type]
                retrieval_candidate_top_k=20,
            )
        )
    )

    for path in ("/rag/retrieve", "/api/rag/retrieve"):
        response = client.post(
            path,
            json={
                "question": "What is indexed?",
                "similarity_top_k": 2,
                "candidate_top_k": 3,
                "max_input_tokens": 5_000,
                "direct_method": "dense",
            },
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "matched"
        assert payload["vector_recall"][0]["score"] == 0.8
        assert payload["candidates"][0]["rank_change"] == 1
        assert payload["candidates"][0]["duplicate_occurrences"] == 2
        assert payload["candidates"][0]["spans"][0]["page_number"] == 2
        assert len(payload["candidates"][0]["excerpt"]) == 500
        assert payload["budget"]["requested_max_input_tokens"] == 5_000
        assert payload["configuration"] == {
            "embedding_model": "BAAI/bge-m3",
            "chunking_policy_version": "markdown-clean-bge-v2",
            "reranker_model": None,
            "embedding_backend": "openai_compatible",
            "vector_profile": "v1",
            "vector_profile_identity": "legacy-v1",
            "embedding_revision": None,
            "sparse_enabled": False,
            "rrf_k": 60,
            "rrf_dense_weight": 1.0,
            "rrf_sparse_weight": 1.0,
        }
        assert "private prompt" not in response.text

    assert retrieval.calls == 2
    assert retrieval.last_options == QueryOptions(
        similarity_top_k=2,
        retrieval_mode="mix",
        candidate_top_k=3,
        max_input_tokens=5_000,
        direct_method="dense",
    )


def test_retrieve_route_rejects_candidate_and_context_budget_overrides() -> None:
    rag = FakeAnswerWorkflow(_answer())
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())
    retrieval = FakeRetrieveWorkflow(_retrieval())
    client = TestClient(
        create_app(
            AppServices(
                rag,
                agent,
                rerank_candidate_top_k=20,
                retrieve_rag=retrieval,  # type: ignore[arg-type]
                retrieval_candidate_top_k=10,
            )
        )
    )

    candidates = client.post(
        "/rag/retrieve",
        json={"question": "q", "similarity_top_k": 2, "candidate_top_k": 1},
    )
    budget = client.post(
        "/rag/retrieve",
        json={"question": "q", "max_input_tokens": 1_200},
    )

    assert candidates.status_code == 422
    assert candidates.json()["error"]["code"] == "rerank_candidate_limit_exceeded"
    assert budget.status_code == 422
    assert budget.json()["error"]["code"] == "context_budget_limit_exceeded"
    assert retrieval.calls == 0


def test_graph_diagnostics_are_additive_bounded_and_keep_sources_chunk_only() -> None:
    answer = RagAnswer(
        "answered",
        "Grounded answer",
        [
            RagSource(
                "doc",
                "chunk",
                "guide.md",
                None,
                "excerpt",
                retrieval_paths=("entity",),
                matched_logical_ids=("ent-1", "rel-1"),
                route_scores={"entity": 0.9},
                graph_matches=(
                    GraphMatchReport(
                        "entity", "relation", "rel-1", "expanded", "ent-1", 0.9
                    ),
                ),
            )
        ],
        graph_context=GraphContextReport(
            entities=(
                GraphEntityContext(
                    "ent-1", "Azure", "service", "x" * 2500, 2, "vector", (), 0.9
                ),
            ),
            relations=(
                GraphRelationContext(
                    "rel-1",
                    "azure",
                    "oauth",
                    ("supports",),
                    "Supports OAuth",
                    1,
                    3,
                    "expanded",
                    ("ent-1",),
                    0.9,
                ),
            ),
        ),
    )


    response = _client(answer).post("/rag/ask", json={"question": "What is indexed?"})

    assert response.status_code == 200
    payload = response.json()
    assert [source["chunk_id"] for source in payload["sources"]] == ["chunk"]
    assert payload["sources"][0]["graph_matches"][0]["expanded_from"] == "ent-1"
    assert payload["graph_context"]["entities"][0]["entity_id"] == "ent-1"
    assert len(payload["graph_context"]["entities"][0]["description"]) == 2000
    assert payload["graph_context"]["relations"][0]["relation_id"] == "rel-1"


def test_agent_chat_rejects_invalid_input_and_maps_unavailable_failure() -> None:
    invalid = _client(_answer()).post("/agent/chat", json={"question": ""})
    unavailable = _client(RagSynthesisError("provider payload must remain private")).post(
        "/rag/ask", json={"question": "What is indexed?"}
    )

    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"
    assert unavailable.status_code == 503
    assert unavailable.json()["error"]["code"] == "rag_unavailable"


def test_routes_reject_final_count_above_reranker_candidates() -> None:
    client = _client(_answer())

    direct = client.post("/rag/ask", json={"question": "What is indexed?", "similarity_top_k": 21})
    agent = client.post(
        "/agent/chat", json={"question": "What is indexed?", "similarity_top_k": 21}
    )

    assert direct.status_code == 422
    assert agent.status_code == 422
    assert direct.json()["error"]["code"] == "rerank_candidate_limit_exceeded"


def test_routes_map_distinct_reranker_failures_without_exposing_details() -> None:
    network = _client(RerankerNetworkError("private network detail")).post(
        "/rag/ask", json={"question": "What is indexed?"}
    )
    service = _client(RerankerServiceError("private provider detail")).post(
        "/agent/chat", json={"question": "What is indexed?"}
    )

    assert network.status_code == 503
    assert network.json()["error"]["code"] == "reranker_network_unavailable"
    assert "private" not in network.text
    assert service.status_code == 503
    assert service.json()["error"]["code"] == "reranker_service_unavailable"
    assert "private" not in service.text


def test_backend_does_not_serve_frontend_routes_or_assets() -> None:
    client = _client(_answer())

    for path in ("/", "/documents", "/assets/index.js", "/unknown"):
        response = client.get(path)

        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/json")
        assert response.json() == {"detail": "Not Found"}


def test_api_module_does_not_import_format_parser_implementations() -> None:
    source = Path("src/backend/api/app.py").read_text(encoding="utf-8")

    assert "backend.parsers" not in source
    assert "pymupdf" not in source


def test_document_collection_api_remains_available() -> None:
    response = _client(_answer(), documents=FakeDocumentLibrary()).get("/api/documents")

    assert response.status_code == 200
    assert response.json()[0]["file_name"] == "guide.md"
    assert response.json()[0]["media_type"] == "text/markdown"
    assert response.json()[0]["has_warnings"] is False


def test_document_upload_accepts_csv_and_rejects_media_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    documents = _validating_document_library()
    client = _client(_answer(), documents=documents)

    accepted = client.post(
        "/api/documents",
        content=b"name,value\nalpha,one\n",
        headers={"X-File-Name": "rows.csv", "Content-Type": "text/csv"},
    )
    mismatch = client.post(
        "/api/documents",
        content=b"name,value\nalpha,one\n",
        headers={"X-File-Name": "wrong.csv", "Content-Type": "application/pdf"},
    )

    assert accepted.status_code == 201
    assert accepted.json()["media_type"] == "text/csv"
    assert (tmp_path / "rows.csv").read_bytes() == b"name,value\nalpha,one\n"
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "DOCUMENT_MEDIA_MISMATCH"
    assert not (tmp_path / "wrong.csv").exists()


def test_document_upload_rejects_parser_failures_before_storage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    client = _client(_answer(), documents=_validating_document_library())

    invalid_pdf = client.post(
        "/api/documents",
        content=b"%PDF-not-valid",
        headers={"X-File-Name": "broken.pdf", "Content-Type": "application/pdf"},
    )
    invalid_csv = client.post(
        "/api/documents",
        content=b"name,value\nmissing\n",
        headers={"X-File-Name": "broken.csv", "Content-Type": "text/csv"},
    )

    assert invalid_pdf.status_code == 422
    assert invalid_pdf.json()["error"]["code"] == "INVALID_PDF"
    assert invalid_csv.status_code == 422
    assert invalid_csv.json()["error"]["code"] == "CSV_ROW_WIDTH_INVALID"
    assert not (tmp_path / "broken.pdf").exists()
    assert not (tmp_path / "broken.csv").exists()


def test_document_upload_exposes_stable_type_and_limit_codes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    client = _client(_answer(), documents=DocumentLibrary())

    unsupported = client.post(
        "/api/documents",
        content=b"plain text",
        headers={"X-File-Name": "notes.txt", "Content-Type": "text/plain"},
    )
    oversized = client.post(
        "/api/documents",
        content=b"x" * (2 * 1024 * 1024 + 1),
        headers={"X-File-Name": "large.md", "Content-Type": "text/markdown"},
    )

    assert unsupported.status_code == 422
    assert unsupported.json()["error"]["code"] == "UNSUPPORTED_DOCUMENT_TYPE"
    assert oversized.status_code == 422
    assert oversized.json()["error"]["code"] == "SOURCE_LIMIT_EXCEEDED"
    assert not (tmp_path / "notes.txt").exists()
    assert not (tmp_path / "large.md").exists()


def test_document_delete_returns_no_content_and_delegates_once() -> None:
    documents = FakeDocumentLibrary()

    response = _client(_answer(), documents=documents).delete("/api/documents/doc-1")

    assert response.status_code == 204
    assert response.content == b""
    assert documents.deleted == ["doc-1"]


def test_graph_indexing_failure_maps_to_safe_service_error() -> None:
    response = _client(_answer(), documents=FakeDocumentLibrary()).post(
        "/api/documents/doc-1/index"
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "document_service_unavailable"
    assert "private" not in response.text


def test_source_indexing_conflict_preserves_document_conflict_response() -> None:
    class BusySourceLibrary(FakeDocumentLibrary):
        def index_document(self, document_id: str) -> None:
            raise SourceLeaseConflictError(f"private source conflict for {document_id}")

    response = _client(_answer(), documents=BusySourceLibrary()).post(
        "/api/documents/doc-1/index"
    )

    assert response.status_code == 409
    assert response.json()["error"] == {
        "code": "document_conflict",
        "message": "Document indexing is already in progress.",
    }
    assert "private" not in response.text


def test_generation_recovery_covers_legacy_and_source_domains() -> None:
    class RecoveryRepository:
        def __init__(self) -> None:
            self.calls: list[tuple[str, int]] = []

        async def recover_abandoned_generations(self, *, limit: int) -> int:
            self.calls.append(("legacy", limit))
            return 2

        async def recover_abandoned_source_generations(self, *, limit: int) -> int:
            self.calls.append(("source", limit))
            return 3

    repository = RecoveryRepository()

    recovered = asyncio.run(_recover_generation_backlog(repository, limit=7))

    assert recovered == 5
    assert repository.calls == [("legacy", 7), ("source", 7)]


def test_ready_status_and_admin_detail_auth_are_safe() -> None:
    async def failed() -> None:
        raise HealthProbeError("connection_timeout", "Safe timeout.")

    rag = FakeAnswerWorkflow(_answer())
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())
    client = TestClient(
        create_app(
            AppServices(
                rag,
                agent,
                rerank_candidate_top_k=20,
                health=HealthService([DependencyProbe("chroma", True, failed)]),
                admin_token="secret",
            )
        )
    )
    ready = client.get("/health/ready")
    assert ready.status_code == 503
    assert ready.json()["failures"] == ["chroma:connection_timeout"]
    assert "Safe timeout" not in ready.text
    assert client.get("/health/detail").status_code == 401
    detail = client.get("/health/detail", headers={"X-Admin-Token": "secret"})
    assert detail.status_code == 503
    assert detail.json()["checks"]["chroma"]["message"] == "Safe timeout."


def test_local_reranker_admin_install_requires_authorization_and_confirmation() -> None:
    rag = FakeAnswerWorkflow(_answer())
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())
    local = FakeLocalReranker()
    client = TestClient(
        create_app(
            AppServices(
                rag,
                agent,
                rerank_candidate_top_k=20,
                admin_token="secret",
                local_reranker=local,
            )
        )
    )

    unauthorized = client.get("/api/admin/reranker")
    not_confirmed = client.post(
        "/api/admin/reranker/install",
        headers={"X-Admin-Token": "secret"},
        json={"confirm": False},
    )
    coerced_confirmation = client.post(
        "/api/admin/reranker/install",
        headers={"X-Admin-Token": "secret"},
        json={"confirm": "true"},
    )
    started = client.post(
        "/admin/reranker/install",
        headers={"X-Admin-Token": "secret"},
        json={"confirm": True},
    )
    cancelled = client.post("/api/admin/reranker/cancel", headers={"X-Admin-Token": "secret"})

    assert unauthorized.status_code == 401
    assert not_confirmed.status_code == 422
    assert not_confirmed.json()["error"]["code"] == "confirmation_required"
    assert coerced_confirmation.status_code == 422
    assert coerced_confirmation.json()["error"]["code"] == "validation_error"
    assert started.status_code == 202
    assert started.json()["status"] == "installing"
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert local.calls == [("secret", ALLOWED_MODEL_REPOSITORY, PINNED_MODEL_REVISION, True)]


def test_admin_reindex_routes_are_authorized_additive_and_sanitized() -> None:
    rag = FakeAnswerWorkflow(_answer())
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())
    reindex = FakeReindexService()
    client = TestClient(
        create_app(
            AppServices(
                rag,
                agent,
                rerank_candidate_top_k=20,
                admin_token="secret",
                reindex=reindex,
            )
        )
    )

    assert client.post("/api/admin/reindex", json={}).status_code == 401
    created = client.post(
        "/api/admin/reindex",
        headers={"X-Admin-Token": "secret"},
        json={"document_ids": ["doc-1"]},
    )
    rebuilt = client.post("/admin/rebuild", headers={"X-Admin-Token": "secret"})
    status = client.get("/api/admin/reindex/job-1", headers={"X-Admin-Token": "secret"})
    missing = client.get("/admin/reindex/missing", headers={"X-Admin-Token": "secret"})

    assert created.status_code == 202 and created.json()["job_id"] == "job-1"
    assert rebuilt.status_code == 202
    assert status.status_code == 200
    assert status.json()["items"][0] == {
        "document_id": "doc-1",
        "state": "FAILED",
        "retry_count": 1,
        "error_code": "indexing_unavailable",
        "updated_at": reindex.job.items[0].updated_at.isoformat(),
    }
    assert "private" not in status.text and "Traceback" not in status.text
    assert missing.status_code == 404
    assert reindex.created == [["doc-1"], None]


def test_vector_profile_admin_routes_require_token_and_explicit_confirmation() -> None:
    rag = FakeAnswerWorkflow(_answer())
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())
    reindex = FakeReindexService()
    migration = FakeVectorProfileMigration(reindex.job)
    client = TestClient(
        create_app(
            AppServices(
                rag,
                agent,
                rerank_candidate_top_k=20,
                admin_token="secret",
                vector_profile_migration=migration,
                vector_profile_target="local-v2",
            )
        )
    )

    assert client.get("/api/admin/vector-profile").status_code == 401
    status = client.get(
        "/admin/vector-profile", headers={"X-Admin-Token": "secret"}
    )
    unconfirmed = client.post(
        "/api/admin/vector-profile/start",
        headers={"X-Admin-Token": "secret"},
        json={"confirm": False},
    )
    invalid_confirmation = client.post(
        "/api/admin/vector-profile/start",
        headers={"X-Admin-Token": "secret"},
        json={"confirm": "true"},
    )
    started = client.post(
        "/admin/vector-profile/start",
        headers={"X-Admin-Token": "secret"},
        json={"confirm": True},
    )
    committed = client.post(
        "/api/admin/vector-profile/commit",
        headers={"X-Admin-Token": "secret"},
        json={"confirm": True, "evaluation_acknowledged": True},
    )
    rolled_back = client.post(
        "/admin/vector-profile/rollback",
        headers={"X-Admin-Token": "secret"},
        json={"confirm": True},
    )

    assert status.status_code == 200
    assert status.json()["target_profile"] == "local-v2"
    assert status.json()["expected_counts"] == {"chunk": 2, "entity": 1, "relation": 1}
    assert unconfirmed.status_code == 422
    assert unconfirmed.json()["error"]["code"] == "confirmation_required"
    assert invalid_confirmation.status_code == 422
    assert started.status_code == 202
    assert committed.status_code == 200 and committed.json()["state"] == "COMMITTED"
    assert rolled_back.status_code == 200 and rolled_back.json()["state"] == "ROLLED_BACK"
    assert migration.calls == [
        ("start", False, False),
        ("start", True, False),
        ("commit", True, True),
        ("rollback", True, False),
    ]


def test_vector_profile_maintenance_blocks_reads_writes_and_competing_reindex() -> None:
    rag = FakeAnswerWorkflow(_answer())
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())
    reindex = FakeReindexService()
    migration = FakeVectorProfileMigration(reindex.job)

    async def not_ready() -> bool:
        return False

    client = TestClient(
        create_app(
            AppServices(
                rag,
                agent,
                rerank_candidate_top_k=20,
                documents=FakeDocumentLibrary(),
                admin_token="secret",
                reindex=reindex,
                read_path_ready=not_ready,
                vector_profile_migration=migration,
                vector_profile_target="local-v2",
            )
        )
    )
    blocked = (
        client.post("/api/rag/ask", json={"question": "question"}),
        client.post("/api/agent/chat", json={"question": "question"}),
        client.post(
            "/api/documents",
            headers={
                "X-File-Name": "guide.md",
                "Content-Type": "text/markdown",
            },
            content=b"# Guide",
        ),
        client.post("/api/documents/doc-1/index"),
        client.delete("/api/documents/doc-1"),
        client.post(
            "/api/admin/reindex",
            headers={"X-Admin-Token": "secret"},
            json={"document_ids": ["doc-1"]},
        ),
        client.post("/api/admin/rebuild", headers={"X-Admin-Token": "secret"}),
    )
    status = client.get(
        "/api/admin/vector-profile", headers={"X-Admin-Token": "secret"}
    )
    job_status = client.get(
        "/api/admin/reindex/job-1", headers={"X-Admin-Token": "secret"}
    )

    assert all(response.status_code == 503 for response in blocked)
    assert all(
        response.json()["error"]["code"] == "unified_migration_pending"
        for response in blocked
    )
    assert status.status_code == 200
    assert job_status.status_code == 200
    assert reindex.created == []


def test_recovery_and_gc_aliases_are_authorized_and_redact_failures(
    caplog: pytest.LogCaptureFixture,
) -> None:
    rag = FakeAnswerWorkflow(_answer())
    agent = AgentChatWorkflow(answer_rag=rag, runtime=ToolCallingRuntime())

    async def recover() -> int:
        return 2

    async def collect() -> GcRunResult:
        return GcRunResult(claimed=3, deleted=2, failed=1, skipped=0, leader=True)

    client = TestClient(
        create_app(
            AppServices(
                rag,
                agent,
                rerank_candidate_top_k=20,
                admin_token="secret",
                recover_graph=recover,
                collect_graph=collect,
            )
        )
    )
    assert client.post("/api/admin/recovery").status_code == 401
    recovered = client.post("/api/admin/recovery", headers={"X-Admin-Token": "secret"})
    collected = client.post("/admin/gc", headers={"X-Admin-Token": "secret"})
    assert recovered.status_code == 200 and recovered.json() == {"recovered": 2}
    assert collected.status_code == 200 and collected.json()["deleted"] == 2

    async def failed_recovery() -> int:
        raise RuntimeError("private database path and stack")

    failed_client = TestClient(
        create_app(
            AppServices(
                rag,
                agent,
                rerank_candidate_top_k=20,
                admin_token="secret",
                recover_graph=failed_recovery,
            )
        )
    )
    with caplog.at_level(logging.WARNING, logger="backend.api.app"):
        failed = failed_client.post("/admin/recovery", headers={"X-Admin-Token": "secret"})
    assert failed.status_code == 503
    assert failed.json()["error"]["code"] == "recovery_unavailable"
    assert "private" not in failed.text and "Traceback" not in failed.text
    request_id = failed.headers["X-Request-ID"]
    assert any(request_id in record.getMessage() for record in caplog.records)
