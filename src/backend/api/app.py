"""JSON-only API that injects workflows and maps typed failures safely."""

from __future__ import annotations

import logging
import re
import secrets
import asyncio
import json
from datetime import datetime
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Annotated, AsyncIterator, Literal, Protocol, cast
from urllib.parse import unquote
from uuid import uuid4

from fastapi import Body, Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, field_validator
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from backend.agents.rag_agent import AgentChatWorkflow, AgentGroundingError
from backend.auth import (
    AuthHandler,
    AuthenticationError,
    Principal,
    parse_auth_settings,
)
from backend.core.contracts import (
    CHUNKING_POLICY_VERSION,
    ContextBudgetLimitError,
    MVP_EMBEDDING_MODEL,
    QueryOptions,
    RagAnswer,
    RagRetrievalError,
    RagSynthesisError,
    RerankCandidateLimitError,
    RerankerNetworkError,
    RerankerServiceError,
    RESERVED_ANSWER_TOKENS,
    SERVER_MAX_INPUT_TOKENS,
)
from backend.embeddings.contracts import AsyncEmbeddingRuntime
from backend.core.documents import DocumentParseError
from backend.loging import InvocationContext
from backend.loging.trace_reader import TraceReader
from backend.loaders.document_source import (
    DocumentContentError,
    DocumentMediaMismatchError,
    DocumentSizeError,
    UnsupportedDocumentTypeError,
)
from backend.loaders.markdown_source import (
    DocumentEncodingError,
    DocumentNameError,
    DocumentNotFoundError,
)
from backend.persistence.repository import DocumentBusyError, MetadataStoreError
from backend.persistence.conversation_repository import ConversationRepository
from backend.persistence.graph_repository import (
    DocumentLeaseConflictError,
    GraphMetadataStoreError,
    ReindexJobSnapshot,
    SourceLeaseConflictError,
)
from backend.retrievers.mixed_retriever import RetrievalRouteUnavailableError
from backend.embeddings.openai_compatible import EmbeddingError
from backend.workflows.extraction_runtime import GraphExtractionError
from backend.workflows.graph_indexing import GraphIndexingError
from backend.workflows.gc_runtime import GcRunResult
from backend.rerankers.local_installer import (
    LocalRerankerInstallError,
    LocalRerankerStatus,
    PINNED_MODEL_REVISION,
    ALLOWED_MODEL_REPOSITORY,
)
from backend.vector_store.chroma_store import VectorStoreError
from backend.vector_store.contracts import AsyncVectorStoreError
from backend.workflows.document_library import (
    DocumentConflictError,
    DocumentLibrary,
)
from backend.workflows.rag_answer import AnswerRagWorkflow
from backend.workflows.retrieve_rag import RagRetrievalResult, RetrieveRagWorkflow
from backend.workflows.vector_profile_migration import (
    VectorProfileMigrationError,
    VectorProfileMigrationView,
)
from backend.health import DependencyProbe, HealthProbeError, HealthReport, HealthService

if TYPE_CHECKING:
    from backend.persistence.vector_profile_migration import (
        VectorProfileMigrationRepository,
    )

_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_logger = logging.getLogger(__name__)


class GenerationRecoveryRepository(Protocol):
    async def recover_abandoned_generations(self, *, limit: int = 100) -> int: ...

    async def recover_abandoned_source_generations(self, *, limit: int = 100) -> int: ...


async def _recover_generation_backlog(
    repository: GenerationRecoveryRepository, *, limit: int = 100
) -> int:
    legacy = await repository.recover_abandoned_generations(limit=limit)
    source = await repository.recover_abandoned_source_generations(limit=limit)
    return legacy + source


class LocalRerankerService(Protocol):
    async def status(self) -> LocalRerankerStatus: ...

    async def start(
        self,
        *,
        supplied_admin_token: str | None,
        repository: str,
        revision: str,
        confirmed: bool,
    ) -> LocalRerankerStatus: ...

    async def cancel(self) -> LocalRerankerStatus: ...

    async def aclose(self) -> None: ...


class ReindexService(Protocol):
    async def create_job(self, document_ids: list[str] | None = None) -> ReindexJobSnapshot: ...

    async def status(self, job_id: str) -> ReindexJobSnapshot | None: ...


class VectorProfileMigrationService(Protocol):
    async def status(self) -> VectorProfileMigrationView: ...

    async def start(self, *, confirmed: bool) -> VectorProfileMigrationView: ...

    async def commit(
        self, *, confirmed: bool, evaluation_acknowledged: bool
    ) -> VectorProfileMigrationView: ...

    async def rollback(self, *, confirmed: bool) -> VectorProfileMigrationView: ...


class UnifiedReadPathUnavailableError(RuntimeError):
    """Raised while the source-generation cutover is incomplete."""


@dataclass(frozen=True)
class AppServices:
    """Application workflows injected once by the composition boundary."""

    answer_rag: AnswerRagWorkflow
    chat_agent: AgentChatWorkflow
    rerank_candidate_top_k: int
    documents: DocumentLibrary | None = None
    traces: TraceReader | None = None
    health: HealthService | None = None
    conversations: ConversationRepository | None = None
    admin_token: str | None = None
    recover_graph: Callable[[], Awaitable[int]] | None = None
    collect_graph: Callable[[], Awaitable[GcRunResult]] | None = None
    local_reranker: LocalRerankerService | None = None
    reindex: ReindexService | None = None
    retrieve_rag: RetrieveRagWorkflow | None = None
    retrieval_candidate_top_k: int | None = None
    max_input_tokens: int = SERVER_MAX_INPUT_TOKENS
    reserved_answer_tokens: int = RESERVED_ANSWER_TOKENS
    embedding_model: str = MVP_EMBEDDING_MODEL
    chunking_policy_version: str = CHUNKING_POLICY_VERSION
    reranker_model: str | None = None
    embedding_backend: str = "openai_compatible"
    vector_profile: str = "v1"
    vector_profile_identity: str = "legacy-v1"
    embedding_revision: str | None = None
    sparse_enabled: bool = False
    rrf_k: int = 60
    rrf_dense_weight: float = 1.0
    rrf_sparse_weight: float = 1.0
    read_path_ready: Callable[[], Awaitable[bool]] | None = None
    vector_profile_migration: VectorProfileMigrationService | None = None
    vector_profile_target: str | None = None

    @property
    def effective_candidate_top_k(self) -> int:
        """Use one candidate ceiling across retrieval, answer, and Agent paths."""
        if self.retrieval_candidate_top_k is None:
            return self.rerank_candidate_top_k
        return min(self.rerank_candidate_top_k, self.retrieval_candidate_top_k)


@dataclass(frozen=True)
class WorkspaceRuntime:
    services: AppServices
    close_callback: Callable[[], Awaitable[None]]

    async def close(self) -> None:
        await self.close_callback()


async def _require_read_path_ready(services: AppServices) -> None:
    if services.read_path_ready is not None and not await services.read_path_ready():
        raise UnifiedReadPathUnavailableError("The unified retrieval migration has not completed.")


class AskRagRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4_000)
    similarity_top_k: int = Field(default=5, ge=1, le=50)
    retrieval_mode: Literal["direct", "entity", "relation", "mix"] = "mix"
    session_id: str | None = Field(default=None, max_length=255)

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Question must not be blank.")
        return value


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=4_096)


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    auth_mode: Literal["enabled", "disabled"]
    username: str
    role: Literal["user", "guest"]


class AuthConfigResponse(BaseModel):
    auth_configured: bool
    auth_mode: Literal["enabled", "disabled"]
    access_token: str | None = None
    token_type: Literal["bearer"] | None = None
    username: str | None = None
    role: Literal["guest"] | None = None


class AgentChatRequest(AskRagRequest):
    """Stateless Agent chat accepts the same bounded RAG request shape."""


class RetrieveRagRequest(AskRagRequest):
    candidate_top_k: int | None = Field(default=None, ge=1, le=100)
    max_input_tokens: int | None = Field(default=None, ge=1)
    direct_method: Literal["hybrid", "dense", "sparse"] = "hybrid"


class LocalRerankerInstallRequest(BaseModel):
    repository: str = ALLOWED_MODEL_REPOSITORY
    revision: str = PINNED_MODEL_REVISION
    confirm: StrictBool = False


class LocalRerankerStatusResponse(BaseModel):
    status: Literal["disabled", "not_installed", "installing", "ready", "failed", "cancelled"]
    repository: str
    revision: str
    progress: int = Field(ge=0, le=100)
    error_code: str | None = None


class ReindexRequest(BaseModel):
    document_ids: list[str] | None = Field(default=None, max_length=500)


class VectorProfileActionRequest(BaseModel):
    confirm: StrictBool = False


class VectorProfileCommitRequest(VectorProfileActionRequest):
    evaluation_acknowledged: StrictBool = False


class ReindexItemResponse(BaseModel):
    document_id: str
    state: str
    retry_count: int
    error_code: str | None = None
    updated_at: str


class ReindexJobResponse(BaseModel):
    job_id: str
    state: str
    total: int
    pending: int
    running: int
    succeeded: int
    failed: int
    progress: int = Field(ge=0, le=100)
    created_at: str
    updated_at: str
    finished_at: str | None = None
    items: list[ReindexItemResponse]


class VectorProfileCountsResponse(BaseModel):
    chunk: int = Field(ge=0)
    entity: int = Field(ge=0)
    relation: int = Field(ge=0)


class VectorProfileMigrationResponse(BaseModel):
    target_profile: str
    migration_id: str | None = None
    state: str
    reindex_job_id: str | None = None
    from_profile: str | None = None
    to_profile: str | None = None
    expected_counts: VectorProfileCountsResponse
    actual_counts: VectorProfileCountsResponse
    evaluation_acknowledged: bool
    ready_to_commit: bool
    rollback_available: bool
    failure_code: str | None = None
    reindex: ReindexJobResponse | None = None


class GraphMatchResponse(BaseModel):
    route: Literal["entity", "relation"]
    kind: Literal["entity", "relation"]
    logical_id: str
    origin: Literal["vector", "expanded"]
    expanded_from: str | None = None
    vector_score: float | None = None


class SourceCitation(BaseModel):
    document_id: str
    chunk_id: str
    source_path: str
    score: float | None
    excerpt: str = Field(max_length=500)
    retrieval_paths: list[str] = Field(default_factory=list)
    matched_logical_ids: list[str] = Field(default_factory=list)
    route_scores: dict[str, float] = Field(default_factory=dict)
    graph_matches: list[GraphMatchResponse] = Field(default_factory=list)


class GraphEntityContextResponse(BaseModel):
    entity_id: str
    display_name: str
    entity_type: str | None
    description: str = Field(max_length=2000)
    degree: int
    origin: Literal["vector", "expanded"]
    expanded_from: list[str] = Field(default_factory=list)
    vector_score: float | None = None


class GraphRelationContextResponse(BaseModel):
    relation_id: str
    canonical_source: str
    canonical_target: str
    keywords: list[str]
    description: str = Field(max_length=2000)
    weight: int
    endpoint_degree: int
    origin: Literal["vector", "expanded"]
    expanded_from: list[str] = Field(default_factory=list)
    vector_score: float | None = None


class GraphContextResponse(BaseModel):
    entities: list[GraphEntityContextResponse] = Field(default_factory=list)
    relations: list[GraphRelationContextResponse] = Field(default_factory=list)


class RetrievalDiagnosticResponse(BaseModel):
    requested_mode: Literal["direct", "entity", "relation", "mix"]
    effective_routes: list[str]
    degraded: bool
    reasons: list[str]


class RerankerDiagnosticResponse(BaseModel):
    status: Literal["remote", "local", "unavailable", "not_requested"]
    degraded: bool
    reason: str | None = None


class RagResponse(BaseModel):
    status: Literal["answered", "no_match"]
    answer: str
    sources: list[SourceCitation]
    degraded: bool = False
    retrieval: RetrievalDiagnosticResponse | None = None
    reranker: RerankerDiagnosticResponse | None = None
    graph_context: GraphContextResponse | None = None
    session_id: str | None = None
    turn_id: str | None = None


class VectorRecallResponse(BaseModel):
    route: Literal["direct", "entity", "relation"]
    record_kind: Literal["chunk", "entity", "relation"]
    record_id: str
    rank: int = Field(ge=1)
    score: float
    source_chunk_ids: list[str]
    method: Literal["dense", "sparse"] = "dense"
    rrf_contribution: float | None = None


class SourceSpanResponse(BaseModel):
    relative_locator: str
    page_number: int | None
    row_number: int | None
    start_offset: int | None
    end_offset: int | None
    offset_basis: Literal["raw_character", "parsed_character"]


class RetrievalCandidateResponse(BaseModel):
    document_id: str
    chunk_id: str
    source_path: str
    start_offset: int = Field(ge=0)
    end_offset: int = Field(ge=0)
    excerpt: str = Field(max_length=500)
    pre_rerank_rank: int = Field(ge=1)
    post_rerank_rank: int | None = Field(default=None, ge=1)
    rank_change: int | None = None
    duplicate_occurrences: int = Field(ge=1)
    retrieval_paths: list[str]
    route_scores: dict[str, float]
    included_in_context: bool
    exclusion_reason: Literal["rerank_not_selected", "context_budget"] | None = None
    spans: list[SourceSpanResponse] = Field(default_factory=list)


class ContextBudgetResponse(BaseModel):
    server_max_input_tokens: int = Field(ge=1)
    requested_max_input_tokens: int = Field(ge=1)
    reserved_answer_tokens: int = Field(ge=0)
    available_prompt_tokens: int = Field(ge=1)
    used_input_tokens: int = Field(ge=0)


class RetrievalConfigurationResponse(BaseModel):
    embedding_model: str
    chunking_policy_version: str
    reranker_model: str | None = None
    embedding_backend: str
    vector_profile: str
    vector_profile_identity: str
    embedding_revision: str | None = None
    sparse_enabled: bool
    rrf_k: int = Field(ge=1)
    rrf_dense_weight: float = Field(gt=0)
    rrf_sparse_weight: float = Field(gt=0)


class RagRetrieveResponse(BaseModel):
    status: Literal["matched", "no_match"]
    similarity_top_k: int = Field(ge=1)
    candidate_top_k: int = Field(ge=1)
    vector_recall: list[VectorRecallResponse]
    candidates: list[RetrievalCandidateResponse]
    degraded: bool
    retrieval: RetrievalDiagnosticResponse
    reranker: RerankerDiagnosticResponse
    budget: ContextBudgetResponse
    configuration: RetrievalConfigurationResponse


class DocumentSummaryResponse(BaseModel):
    document_id: str
    file_name: str
    status: str
    chunk_count: int
    updated_at: str | None
    content_hash: str | None
    error_code: str | None
    media_type: str
    has_warnings: bool


class DocumentChunkResponse(BaseModel):
    chunk_id: str
    chunk_index: int
    text: str
    token_count: int
    heading_path: list[str]
    start_offset: int
    end_offset: int
    chunking_policy_version: str
    spans: list[SourceSpanResponse] = Field(default_factory=list)


class ParseDiagnosticResponse(BaseModel):
    code: str
    severity: str
    relative_locator: str
    page_number: int | None
    row_number: int | None


class DocumentDetailResponse(BaseModel):
    summary: DocumentSummaryResponse
    chunks: list[DocumentChunkResponse]
    diagnostics: list[ParseDiagnosticResponse]

class ConversationTurnResponse(BaseModel):
    turn_id: str
    turn_no: int = Field(ge=1)
    question: str
    mode: str
    retrieval_mode: str
    top_k: int = Field(ge=1)
    status: str
    answer: str
    sources_json: str
    error: str | None = None
    request_id: str | None = None
    created_at: datetime


class ConversationDetailResponse(BaseModel):
    session_id: str
    workspace_id: str
    title: str
    created_at: datetime
    updated_at: datetime
    turns: list[ConversationTurnResponse]


class ConversationSummaryResponse(BaseModel):
    session_id: str
    workspace_id: str
    title: str
    turn_count: int = Field(ge=0)
    last_question: str | None = None
    created_at: datetime
    updated_at: datetime


class CreateConversationRequest(BaseModel):
    title: str = Field(default="New conversation", max_length=128)


def _required_service[T](service: T | None) -> T:
    if service is None:
        raise RuntimeError("The requested local console service is unavailable.")
    return service


def _response(answer: RagAnswer) -> RagResponse:
    return RagResponse(
        status=answer.status,
        answer=answer.answer,
        sources=[
            SourceCitation(
                document_id=source.document_id,
                chunk_id=source.chunk_id,
                source_path=source.source_path,
                score=source.score,
                excerpt=source.text,
                retrieval_paths=list(source.retrieval_paths),
                matched_logical_ids=list(source.matched_logical_ids),
                route_scores=dict(source.route_scores or {}),
                graph_matches=[
                    GraphMatchResponse(
                        route=match.route,
                        kind=match.kind,
                        logical_id=match.logical_id,
                        origin=match.origin,
                        expanded_from=match.expanded_from,
                        vector_score=match.vector_score,
                    )
                    for match in source.graph_matches
                ],
            )
            for source in answer.sources
        ],
        degraded=answer.degraded,
        retrieval=(
            RetrievalDiagnosticResponse(
                requested_mode=answer.retrieval.requested_mode,
                effective_routes=list(answer.retrieval.effective_routes),
                degraded=answer.retrieval.degraded,
                reasons=list(answer.retrieval.reasons),
            )
            if answer.retrieval is not None
            else None
        ),
        reranker=(
            RerankerDiagnosticResponse(
                status=answer.reranker.status,
                degraded=answer.reranker.degraded,
                reason=answer.reranker.reason,
            )
            if answer.reranker is not None
            else None
        ),
        graph_context=(
            GraphContextResponse(
                entities=[
                    GraphEntityContextResponse(
                        entity_id=entity.entity_id,
                        display_name=entity.display_name,
                        entity_type=entity.entity_type,
                        description=entity.description[:2000],
                        degree=entity.degree,
                        origin=entity.origin,
                        expanded_from=list(entity.expanded_from),
                        vector_score=entity.vector_score,
                    )
                    for entity in answer.graph_context.entities
                ],
                relations=[
                    GraphRelationContextResponse(
                        relation_id=relation.relation_id,
                        canonical_source=relation.canonical_source,
                        canonical_target=relation.canonical_target,
                        keywords=list(relation.keywords),
                        description=relation.description[:2000],
                        weight=relation.weight,
                        endpoint_degree=relation.endpoint_degree,
                        origin=relation.origin,
                        expanded_from=list(relation.expanded_from),
                        vector_score=relation.vector_score,
                    )
                    for relation in answer.graph_context.relations
                ],
            )
            if answer.graph_context is not None
            else None
        ),
    )


def _retrieve_response(
    result: RagRetrievalResult,
    *,
    similarity_top_k: int,
    candidate_top_k: int,
    services: AppServices,
) -> RagRetrieveResponse:
    return RagRetrieveResponse(
        status=cast(Literal["matched", "no_match"], result.status),
        similarity_top_k=similarity_top_k,
        candidate_top_k=candidate_top_k,
        vector_recall=[
            VectorRecallResponse(
                route=item.route,
                record_kind=item.record_kind,
                record_id=item.record_id,
                rank=item.rank,
                score=item.score,
                source_chunk_ids=list(item.source_chunk_ids),
                method=item.method,
                rrf_contribution=item.rrf_contribution,
            )
            for item in result.vector_recall
        ],
        candidates=[
            RetrievalCandidateResponse(
                document_id=item.document_id,
                chunk_id=item.chunk_id,
                source_path=item.source_path,
                start_offset=item.start_offset,
                end_offset=item.end_offset,
                excerpt=item.excerpt,
                pre_rerank_rank=item.pre_rerank_rank,
                post_rerank_rank=item.post_rerank_rank,
                rank_change=item.rank_change,
                duplicate_occurrences=item.duplicate_occurrences,
                retrieval_paths=list(item.retrieval_paths),
                route_scores=dict(item.route_scores),
                included_in_context=item.included_in_context,
                exclusion_reason=item.exclusion_reason,
                spans=[
                    SourceSpanResponse(
                        relative_locator=span.relative_locator,
                        page_number=span.page_number,
                        row_number=span.row_number,
                        start_offset=span.start_offset,
                        end_offset=span.end_offset,
                        offset_basis=span.offset_basis,
                    )
                    for span in item.spans
                ],
            )
            for item in result.candidates
        ],
        degraded=result.degraded,
        retrieval=RetrievalDiagnosticResponse(
            requested_mode=result.retrieval.requested_mode,
            effective_routes=list(result.retrieval.effective_routes),
            degraded=result.retrieval.degraded,
            reasons=list(result.retrieval.reasons),
        ),
        reranker=RerankerDiagnosticResponse(
            status=result.reranker.status,
            degraded=result.reranker.degraded,
            reason=result.reranker.reason,
        ),
        budget=ContextBudgetResponse(**asdict(result.budget)),
        configuration=RetrievalConfigurationResponse(
            embedding_model=services.embedding_model,
            chunking_policy_version=services.chunking_policy_version,
            reranker_model=services.reranker_model,
            embedding_backend=services.embedding_backend,
            vector_profile=services.vector_profile,
            vector_profile_identity=services.vector_profile_identity,
            embedding_revision=services.embedding_revision,
            sparse_enabled=services.sparse_enabled,
            rrf_k=services.rrf_k,
            rrf_dense_weight=services.rrf_dense_weight,
            rrf_sparse_weight=services.rrf_sparse_weight,
        ),
    )


def _serialize_answer_sources(answer: RagAnswer) -> str:
    """Serialize the grounded sources snapshot for offline replay.

    Only the safe, already-projected citation fields are stored; the raw
    retrieval diagnostics remain in the trace log. This keeps the turn
    record a compact, self-contained replay view.
    """
    sources_payload = [
        {
            "document_id": source.document_id,
            "chunk_id": source.chunk_id,
            "source_path": source.source_path,
            "score": source.score,
            "excerpt": source.text,
            "retrieval_paths": list(source.retrieval_paths),
            "matched_logical_ids": list(source.matched_logical_ids),
            "route_scores": dict(source.route_scores or {}),
        }
        for source in answer.sources
    ]
    return json.dumps(sources_payload, ensure_ascii=False)


async def _persist_conversation_turn(
    *,
    services: AppServices,
    request_body: AskRagRequest,
    answer: RagAnswer,
    mode: Literal["rag", "agent"],
    request_id: str,
) -> tuple[str, str] | None:
    """Append a turn when the caller supplied a session_id.

    Returns ``(session_id, turn_id)`` when persisted, or ``None`` when
    conversation history is disabled or no session was referenced. Failures
    are logged and swallowed so a persistence error never breaks the answer.
    """
    repository = services.conversations
    session_id = request_body.session_id
    if repository is None or not session_id:
        return None
    try:
        turn = await repository.add_turn(
            session_id=session_id,
            question=request_body.question,
            mode=mode,
            retrieval_mode=request_body.retrieval_mode,
            top_k=request_body.similarity_top_k,
            status=answer.status,
            answer=answer.answer,
            sources_json=_serialize_answer_sources(answer),
            request_id=request_id,
        )
    except Exception as error:  # noqa: BLE001 - persistence must not break answers
        _logger.warning("conversation turn persist failed: cause=%s", type(error).__name__)
        return None
    return (session_id, turn.turn_id)



def _error(code: str, message: str, status_code: int) -> JSONResponse:
    return JSONResponse(
        status_code=status_code, content={"error": {"code": code, "message": message}}
    )


def _health_response(report: HealthReport, *, detailed: bool) -> dict[str, object]:
    return {
        "status": report.status,
        "ready": report.ready,
        "checked_at": report.checked_at,
        "failures": list(report.failures),
        "checks": {
            name: {
                "status": check.status,
                "required": check.required,
                "latency_ms": check.latency_ms,
                "error_code": check.error_code,
                **(
                    {"message": check.message, "last_success": check.last_success}
                    if detailed
                    else {}
                ),
            }
            for name, check in report.checks.items()
        },
    }


def _reindex_response(job: ReindexJobSnapshot) -> ReindexJobResponse:
    counts = {
        state: sum(item.state == state for item in job.items)
        for state in ("PENDING", "RUNNING", "SUCCEEDED", "FAILED")
    }
    total = len(job.items)
    completed = counts["SUCCEEDED"] + sum(
        item.state == "FAILED" and job.state == "PARTIAL_FAILED" for item in job.items
    )
    return ReindexJobResponse(
        job_id=job.job_id,
        state=job.state,
        total=total,
        pending=counts["PENDING"],
        running=counts["RUNNING"],
        succeeded=counts["SUCCEEDED"],
        failed=counts["FAILED"],
        progress=100 if total == 0 else round(completed * 100 / total),
        created_at=job.created_at.isoformat(),
        updated_at=job.updated_at.isoformat(),
        finished_at=job.finished_at.isoformat() if job.finished_at else None,
        items=[
            ReindexItemResponse(
                document_id=item.document_id,
                state=item.state,
                retry_count=item.retry_count,
                error_code=item.error_code,
                updated_at=item.updated_at.isoformat(),
            )
            for item in job.items
        ],
    )


def _vector_profile_response(
    view: VectorProfileMigrationView, *, target_profile: str
) -> VectorProfileMigrationResponse:
    migration = view.migration
    expected = migration.expected_counts if migration is not None else (0, 0, 0)
    actual = migration.actual_counts if migration is not None else (0, 0, 0)
    return VectorProfileMigrationResponse(
        target_profile=target_profile,
        migration_id=migration.migration_id if migration is not None else None,
        state=migration.state if migration is not None else "NOT_STARTED",
        reindex_job_id=migration.reindex_job_id if migration is not None else None,
        from_profile=migration.from_profile if migration is not None else None,
        to_profile=migration.to_profile if migration is not None else None,
        expected_counts=VectorProfileCountsResponse(
            chunk=expected[0], entity=expected[1], relation=expected[2]
        ),
        actual_counts=VectorProfileCountsResponse(
            chunk=actual[0], entity=actual[1], relation=actual[2]
        ),
        evaluation_acknowledged=(
            migration.evaluation_acknowledged if migration is not None else False
        ),
        ready_to_commit=view.ready_to_commit,
        rollback_available=view.rollback_available,
        failure_code=migration.failure_code if migration is not None else None,
        reindex=(
            _reindex_response(view.reindex_job) if view.reindex_job is not None else None
        ),
    )


def _vector_profile_error(error: VectorProfileMigrationError) -> JSONResponse:
    status = {
        "confirmation_required": 422,
        "evaluation_required": 422,
        "vector_profile_migration_not_found": 404,
        "vector_profile_migration_conflict": 409,
        "vector_profile_not_ready": 409,
        "vector_profile_mismatch": 409,
        "vector_count_mismatch": 409,
        "vector_profile_rollback_conflict": 409,
    }.get(error.code, 503)
    return _error(error.code, str(error), status)


async def _run_vector_profile_operation(
    operation: Callable[[], Awaitable[VectorProfileMigrationView]],
    *,
    target_profile: str,
    request_id: str,
    success_status: int = 200,
) -> JSONResponse:
    try:
        view = await operation()
    except VectorProfileMigrationError as error:
        return _vector_profile_error(error)
    except Exception as error:
        _logger.warning(
            "vector-profile operation failed: request_id=%s cause=%s",
            request_id,
            type(error).__name__,
        )
        return _error(
            "vector_profile_unavailable",
            "Vector-profile migration is unavailable.",
            503,
        )
    return JSONResponse(
        status_code=success_status,
        content=_vector_profile_response(view, target_profile=target_profile).model_dump(),
    )


def _admin_authorized(*, supplied: str | None, configured: str | None) -> bool:
    return bool(supplied and configured and secrets.compare_digest(supplied, configured))


def get_services(request: Request) -> AppServices:
    """Resolve the principal's workspace graph without exposing infrastructure clients."""
    workspace_id = getattr(request.state, "workspace_id", None)
    if not isinstance(workspace_id, str):
        raise RuntimeError("Authenticated workspace context is missing.")
    services = cast(Mapping[str, AppServices], request.app.state.workspace_services)
    try:
        return services[workspace_id]
    except KeyError as error:
        raise RuntimeError("Authenticated workspace service is unavailable.") from error


def _validate_rerank_limit(*, similarity_top_k: int, services: AppServices) -> None:
    if similarity_top_k > services.effective_candidate_top_k:
        raise RerankCandidateLimitError(
            "The requested result count exceeds the reranking candidate pool."
        )


def _retrieve_limits(
    *, request_body: RetrieveRagRequest, services: AppServices
) -> tuple[int, int | None]:
    ceiling = services.effective_candidate_top_k
    candidates = request_body.candidate_top_k or ceiling
    if candidates > ceiling or request_body.similarity_top_k > candidates:
        raise RerankCandidateLimitError(
            "The requested result count exceeds the retrieval candidate pool."
        )
    max_input_tokens = request_body.max_input_tokens
    if max_input_tokens is not None and not (
        services.reserved_answer_tokens < max_input_tokens <= services.max_input_tokens
    ):
        raise ContextBudgetLimitError("The requested input-token budget is invalid.")
    return candidates, max_input_tokens


def _local_install_error(error: LocalRerankerInstallError) -> JSONResponse:
    status = {
        "admin_unauthorized": 401,
        "install_disabled": 503,
        "install_in_progress": 409,
        "confirmation_required": 422,
        "repository_not_allowed": 422,
        "revision_not_allowed": 422,
    }.get(error.code, 503)
    message = (
        "Administrator authorization is required."
        if error.code == "admin_unauthorized"
        else "Local reranker installation request was rejected."
    )
    return _error(error.code, message, status)


async def _build_workspace_runtime(
    settings: object, embedding_runtime: AsyncEmbeddingRuntime | None = None
) -> WorkspaceRuntime:
    """Build and own one immutable workspace service graph."""
    from backend.composition import AppSettings, build_chat_dependencies
    from backend.workflows.ingestion_runtime import IngestionCoordinator
    from backend.workflows.reindex_runtime import ReindexCoordinator

    if not isinstance(settings, AppSettings):
        raise TypeError("Workspace runtime settings are invalid.")

    dependencies = build_chat_dependencies(settings, embedding_runtime=embedding_runtime)
    graph_repository = dependencies.graph.repository
    local_reranker_service = dependencies.graph.local_reranker
    reindex_service: ReindexCoordinator | None = None
    ingestion_service: IngestionCoordinator | None = None
    vector_profile_repository: VectorProfileMigrationRepository | None = None
    vector_profile_service: VectorProfileMigrationService | None = None
    recovery_task: asyncio.Task[None] | None = None

    async def close_runtime() -> None:
        if recovery_task is not None:
            recovery_task.cancel()
            await asyncio.gather(recovery_task, return_exceptions=True)
        if ingestion_service is not None:
            await ingestion_service.aclose()
        if reindex_service is not None:
            await reindex_service.aclose()
        if vector_profile_repository is not None:
            await vector_profile_repository.close()
        await conversation_repository.close()
        await dependencies.graph.close_infrastructure()
        await graph_repository.close()
        await local_reranker_service.aclose()
        dependencies.indexing.ingestion_service.close()

    try:

        async def graph_sql_health() -> None:
            await graph_repository.ping()

        async def recovery_backlog_health() -> None:
            if await graph_repository.recovery_backlog():
                raise HealthProbeError(
                    "recovery_backlog_pending",
                    "Recovery work is waiting to be resumed.",
                )

        async def model_installation_health() -> None:
            status = await local_reranker_service.status()
            if status.status not in {"disabled", "ready"}:
                raise HealthProbeError(
                    status.error_code or f"local_model_{status.status}",
                    "Local model is not ready.",
                )

        async def recover_generations() -> int:
            return await _recover_generation_backlog(graph_repository)

        document_library = DocumentLibrary(
            ingestion_service=dependencies.indexing.ingestion_service,
            source_indexer=dependencies.graph.index_document,
            async_repository=graph_repository,
            workspace_id=graph_repository.workspace_id,
        )
        conversation_repository = ConversationRepository(
            settings.storage.sqlite_database_url,
            workspace_id=settings.graph.workspace_id,
        )
        reindex_service = ReindexCoordinator(
            repository=graph_repository,
            documents=document_library,
        )
        ingestion_service = IngestionCoordinator(
            repository=graph_repository,
            ingestion_service=dependencies.indexing.ingestion_service,
            source_indexer=dependencies.graph.index_document,
        )
        expected_vector_profile = "|".join(
            (
                settings.embedding.backend,
                settings.local_embedding.runtime_protocol,
                settings.local_embedding.pinned_revision,
                dependencies.graph.chunk_store.identity.physical_name,
                dependencies.graph.entity_store.identity.physical_name,
                dependencies.graph.relation_store.identity.physical_name,
            )
        )
        rollback_vector_profile = "|".join(
            (
                "openai_compatible",
                "openai-compatible-v1",
                settings.embedding.model,
                "anyrag_chunks_graph_v1",
                "anyrag_entities_v1",
                "anyrag_relations_v1",
            )
        )
        if settings.storage.vector_profile == "v2":
            from backend.persistence.vector_profile_migration import (
                VectorProfileMigrationRepository,
            )
            from backend.vector_store.qdrant_store import QdrantVectorStore
            from backend.workflows.vector_profile_migration import (
                VectorProfileMigrationCoordinator,
            )

            vector_profile_repository = VectorProfileMigrationRepository(
                settings.storage.sqlite_database_url,
                workspace_id=settings.graph.workspace_id,
            )
            vector_stores = (
                dependencies.graph.chunk_store,
                dependencies.graph.entity_store,
                dependencies.graph.relation_store,
            )
            if not all(isinstance(store, QdrantVectorStore) for store in vector_stores):
                raise RuntimeError("Qdrant v2 migration requires Qdrant vector stores.")

            async def count_v2_vectors() -> tuple[int, int, int]:
                counts = await asyncio.gather(
                    *(
                        cast(QdrantVectorStore, store).count_workspace(
                            settings.graph.workspace_id
                        )
                        for store in vector_stores
                    )
                )
                return cast(tuple[int, int, int], tuple(counts))

            async def cleanup_v2_vectors() -> None:
                await asyncio.gather(
                    *(
                        cast(QdrantVectorStore, store).delete_workspace(
                            settings.graph.workspace_id
                        )
                        for store in vector_stores
                    )
                )
                if await count_v2_vectors() != (0, 0, 0):
                    raise RuntimeError("Qdrant v2 workspace cleanup was incomplete.")

            vector_profile_service = VectorProfileMigrationCoordinator(
                repository=vector_profile_repository,
                reindex=reindex_service,
                from_profile=rollback_vector_profile,
                to_profile=expected_vector_profile,
                count_vectors=count_v2_vectors,
                cleanup_vectors=cleanup_v2_vectors,
            )
        await recover_generations()
        migration_job = None
        if settings.storage.vector_profile == "v1":
            migration_job = await reindex_service.reconcile_unified_sources(
                dependencies.indexing.chunking_policy_identity,
                policy_identity_for=dependencies.indexing.ingestion_service.policy_identity_for,
            )
        await reindex_service.start()
        await ingestion_service.start()
        cutover_complete = migration_job is None and settings.storage.vector_profile == "v1"

        async def unified_read_path_ready() -> bool:
            nonlocal cutover_complete
            if vector_profile_repository is not None:
                profile = await vector_profile_repository.current()
                return (
                    profile is not None
                    and profile.state == "COMMITTED"
                    and profile.to_profile == expected_vector_profile
                )
            if cutover_complete:
                return True
            if migration_job is None:
                return False
            status = await reindex_service.cutover_status(
                migration_job.job_id,
                golden_parity_passed=settings.graph.unified_golden_parity_passed,
            )
            cutover_complete = status is not None and status.ready
            return cutover_complete

        async def unified_cutover_health() -> None:
            if not await unified_read_path_ready():
                raise HealthProbeError(
                    "unified_migration_pending",
                    "The unified retrieval migration is not ready.",
                )

        app_services = AppServices(
            answer_rag=dependencies.answer_rag,
            chat_agent=dependencies.chat_agent,
            rerank_candidate_top_k=settings.rerank.candidate_top_k,
            retrieve_rag=dependencies.graph.retrieve_rag,
            retrieval_candidate_top_k=settings.graph.candidate_top_k,
            max_input_tokens=SERVER_MAX_INPUT_TOKENS,
            reserved_answer_tokens=RESERVED_ANSWER_TOKENS,
            embedding_model=settings.embedding.model,
            chunking_policy_version=dependencies.indexing.chunking_policy_identity,
            reranker_model=settings.rerank.model,
            embedding_backend=settings.embedding.backend,
            vector_profile=settings.storage.vector_profile,
            vector_profile_identity=(
                expected_vector_profile
                if settings.storage.vector_profile == "v2"
                else rollback_vector_profile
            ),
            embedding_revision=(
                settings.local_embedding.pinned_revision
                if settings.storage.vector_profile == "v2"
                else None
            ),
            sparse_enabled=settings.hybrid_retrieval.sparse_enabled,
            rrf_k=settings.hybrid_retrieval.rrf_k,
            rrf_dense_weight=settings.hybrid_retrieval.dense_weight,
            rrf_sparse_weight=settings.hybrid_retrieval.sparse_weight,
            read_path_ready=unified_read_path_ready,
            vector_profile_migration=vector_profile_service,
            vector_profile_target=(
                expected_vector_profile if vector_profile_service is not None else None
            ),
            conversations=conversation_repository,
            documents=document_library,
            traces=TraceReader(settings.invocation_log.directory),
            health=HealthService(
                [
                    DependencyProbe("sqlite", True, graph_sql_health),
                    DependencyProbe("unified_cutover", True, unified_cutover_health),
                    DependencyProbe(
                        f"{settings.storage.vector_backend}_chunk",
                        True,
                        dependencies.graph.chunk_store.ping,
                    ),
                    DependencyProbe(
                        f"{settings.storage.vector_backend}_entity",
                        True,
                        dependencies.graph.entity_store.ping,
                    ),
                    DependencyProbe(
                        f"{settings.storage.vector_backend}_relation",
                        True,
                        dependencies.graph.relation_store.ping,
                    ),
                    DependencyProbe(
                        "embedding_provider", True, dependencies.graph.embedding_health
                    ),
                    DependencyProbe("llm_provider", True, dependencies.graph.llm_health),
                    DependencyProbe("remote_reranker", False, dependencies.graph.reranker_health),
                    DependencyProbe("reindex_worker", False, reindex_service.check_health),
                    DependencyProbe("recovery_backlog", False, recovery_backlog_health),
                    DependencyProbe("local_model_installation", False, model_installation_health),
                ]
            ),
            admin_token=settings.admin.api_token,
            recover_graph=recover_generations,
            collect_graph=dependencies.graph.gc_runner.run_once,
            local_reranker=local_reranker_service,
            reindex=reindex_service,
        )

        async def recovery_loop() -> None:
            while True:
                await asyncio.sleep(60)
                try:
                    await _recover_generation_backlog(graph_repository)
                    await dependencies.graph.gc_runner.run_once()
                except Exception as error:
                    _logger.warning("graph recovery scan failed: cause=%s", type(error).__name__)

        recovery_task = asyncio.create_task(recovery_loop())
        return WorkspaceRuntime(app_services, close_runtime)
    except BaseException:
        await close_runtime()
        raise


def create_app(
    services: AppServices | None = None,
    *,
    auth_handler: AuthHandler | None = None,
    workspace_services: Mapping[str, AppServices] | None = None,
    base_workspace_id: str = "default",
) -> FastAPI:
    """Create routes from injected workflows; no route constructs infrastructure clients."""

    if services is not None and workspace_services is not None:
        raise ValueError("Inject either services or workspace_services, not both.")
    injected_handler = auth_handler or AuthHandler(
        parse_auth_settings(
            auth_accounts="",
            token_secret=None,
            default_account=None,
            whitelist_paths="",
        )
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        runtimes: dict[str, WorkspaceRuntime] = {}
        shared_embedding_runtime = None
        if services is None and workspace_services is None:
            from backend.composition import load_settings, settings_for_workspace

            settings = load_settings()
            if settings.embedding.backend == "local_bge_m3":
                from backend.embeddings.local_bge_m3.runtime import LocalBgeM3Runtime

                shared_embedding_runtime = LocalBgeM3Runtime(settings.local_embedding)
                await shared_embedding_runtime.start()
            active_handler = AuthHandler(settings.auth)
            active_base_workspace = settings.graph.workspace_id
            workspace_ids = {active_base_workspace}
            workspace_ids.update(
                active_handler.workspace_for_username(
                    account.username,
                    base_workspace_id=active_base_workspace,
                )
                for account in settings.auth.accounts
            )
            try:
                for workspace_id in sorted(workspace_ids):
                    runtimes[workspace_id] = await _build_workspace_runtime(
                        settings_for_workspace(settings, workspace_id),
                        shared_embedding_runtime,
                    )
            except BaseException:
                for runtime in reversed(tuple(runtimes.values())):
                    await runtime.close()
                if shared_embedding_runtime is not None:
                    await shared_embedding_runtime.aclose()
                raise
            active_services = {
                workspace_id: runtime.services for workspace_id, runtime in runtimes.items()
            }
        else:
            active_handler = injected_handler
            active_base_workspace = base_workspace_id
            active_services = (
                dict(workspace_services)
                if workspace_services is not None
                else {base_workspace_id: cast(AppServices, services)}
            )
        app.state.auth_handler = active_handler
        app.state.base_workspace_id = active_base_workspace
        app.state.workspace_services = active_services
        try:
            yield
        finally:
            for runtime in reversed(tuple(runtimes.values())):
                await runtime.close()
            if shared_embedding_runtime is not None:
                await shared_embedding_runtime.aclose()

    app = FastAPI(lifespan=lifespan)
    if services is not None or workspace_services is not None:
        app.state.auth_handler = injected_handler
        app.state.base_workspace_id = base_workspace_id
        app.state.workspace_services = (
            dict(workspace_services)
            if workspace_services is not None
            else {base_workspace_id: cast(AppServices, services)}
        )

    @app.middleware("http")
    async def request_context(request: Request, call_next: RequestResponseEndpoint) -> Response:
        supplied = request.headers.get("X-Request-ID")
        request_id_value = supplied if supplied and _REQUEST_ID.fullmatch(supplied) else uuid4().hex
        request.state.request_id = request_id_value
        handler = cast(AuthHandler, request.app.state.auth_handler)
        base_workspace = cast(str, request.app.state.base_workspace_id)
        principal: Principal | None = None
        token: str | None = None
        if not handler.configured:
            principal = handler.guest_principal()
            request.state.workspace_id = base_workspace
        elif handler.is_public_path(request.url.path):
            principal = handler.public_principal()
            request.state.workspace_id = base_workspace
        else:
            authorization = request.headers.get("Authorization", "")
            scheme, separator, supplied_token = authorization.partition(" ")
            if not separator or scheme.casefold() != "bearer" or not supplied_token:
                error_response = _error(
                    "auth_unauthorized",
                    "Authentication is required.",
                    401,
                )
                error_response.headers["X-Request-ID"] = request_id_value
                return error_response
            token = supplied_token
            try:
                principal = handler.validate_token(token)
            except AuthenticationError:
                error_response = _error(
                    "auth_unauthorized",
                    "Authentication is required.",
                    401,
                )
                error_response.headers["X-Request-ID"] = request_id_value
                return error_response
            request.state.workspace_id = handler.workspace_for(
                principal,
                base_workspace_id=base_workspace,
            )
        request.state.principal = principal
        response = await call_next(request)
        if (
            response.status_code < 400
            and principal is not None
            and token is not None
            and handler.should_renew(principal)
        ):
            response.headers["X-New-Token"] = handler.create_token(principal)
        response.headers["X-Request-ID"] = request_id_value
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, _: RequestValidationError) -> JSONResponse:
        return _error("validation_error", "Request validation failed.", 422)

    @app.exception_handler(RagRetrievalError)
    @app.exception_handler(RagSynthesisError)
    @app.exception_handler(AgentGroundingError)
    async def unavailable_error(request: Request, error: Exception) -> JSONResponse:
        _logger.warning(
            "rag request unavailable: request_id=%s cause=%s",
            request.state.request_id,
            type(error).__name__,
        )
        return _error("rag_unavailable", "The grounded answer service is unavailable.", 503)

    @app.exception_handler(RerankCandidateLimitError)
    async def rerank_limit_error(
        request: Request, error: RerankCandidateLimitError
    ) -> JSONResponse:
        _logger.warning(
            "rerank limit rejected: request_id=%s cause=%s",
            request.state.request_id,
            type(error).__name__,
        )
        return _error(
            "rerank_candidate_limit_exceeded",
            "Requested result count exceeds the reranking limit.",
            422,
        )

    @app.exception_handler(ContextBudgetLimitError)
    async def context_budget_limit_error(
        request: Request, error: ContextBudgetLimitError
    ) -> JSONResponse:
        _logger.warning(
            "context budget rejected: request_id=%s cause=%s",
            request.state.request_id,
            type(error).__name__,
        )
        return _error(
            "context_budget_limit_exceeded",
            "Requested input-token budget exceeds the server limit.",
            422,
        )

    @app.exception_handler(RerankerNetworkError)
    async def reranker_network_error(request: Request, error: RerankerNetworkError) -> JSONResponse:
        _logger.warning(
            "reranker unavailable: request_id=%s cause=%s",
            request.state.request_id,
            type(error).__name__,
        )
        return _error("reranker_network_unavailable", "The reranker network is unavailable.", 503)

    @app.exception_handler(RerankerServiceError)
    async def reranker_service_error(request: Request, error: RerankerServiceError) -> JSONResponse:
        _logger.warning(
            "reranker unavailable: request_id=%s cause=%s",
            request.state.request_id,
            type(error).__name__,
        )
        return _error("reranker_service_unavailable", "The reranker service is unavailable.", 503)

    @app.exception_handler(UnifiedReadPathUnavailableError)
    async def unified_read_path_unavailable(
        request: Request, error: UnifiedReadPathUnavailableError
    ) -> JSONResponse:
        _logger.warning(
            "unified retrieval unavailable: request_id=%s cause=%s",
            request.state.request_id,
            type(error).__name__,
        )
        return _error(
            "unified_migration_pending",
            "Retrieval is unavailable while document migration completes.",
            503,
        )

    @app.exception_handler(UnsupportedDocumentTypeError)
    async def unsupported_document_type(
        request: Request, error: UnsupportedDocumentTypeError
    ) -> JSONResponse:
        return _error("UNSUPPORTED_DOCUMENT_TYPE", str(error), 422)

    @app.exception_handler(DocumentMediaMismatchError)
    async def document_media_mismatch(
        request: Request, error: DocumentMediaMismatchError
    ) -> JSONResponse:
        return _error("DOCUMENT_MEDIA_MISMATCH", str(error), 422)

    @app.exception_handler(DocumentSizeError)
    async def document_size_error(request: Request, error: DocumentSizeError) -> JSONResponse:
        return _error("SOURCE_LIMIT_EXCEEDED", str(error), 422)

    @app.exception_handler(DocumentNameError)
    @app.exception_handler(DocumentEncodingError)
    @app.exception_handler(DocumentContentError)
    async def document_validation_error(request: Request, error: Exception) -> JSONResponse:
        return _error("invalid_document", str(error), 422)

    @app.exception_handler(DocumentParseError)
    async def document_parse_error(request: Request, error: DocumentParseError) -> JSONResponse:
        return _error(error.code, str(error), 422)

    @app.exception_handler(DocumentNotFoundError)
    async def document_not_found(request: Request, error: DocumentNotFoundError) -> JSONResponse:
        return _error("document_not_found", str(error), 404)

    @app.exception_handler(DocumentConflictError)
    @app.exception_handler(DocumentBusyError)
    async def document_conflict(request: Request, error: Exception) -> JSONResponse:
        return _error("document_conflict", str(error), 409)

    @app.exception_handler(MetadataStoreError)
    @app.exception_handler(VectorStoreError)
    @app.exception_handler(GraphMetadataStoreError)
    @app.exception_handler(AsyncVectorStoreError)
    @app.exception_handler(RetrievalRouteUnavailableError)
    @app.exception_handler(EmbeddingError)
    @app.exception_handler(GraphExtractionError)
    @app.exception_handler(GraphIndexingError)
    async def document_unavailable(request: Request, error: Exception) -> JSONResponse:
        _logger.warning(
            "document service unavailable: request_id=%s cause=%s",
            request.state.request_id,
            type(error).__name__,
        )
        return _error("document_service_unavailable", "The document service is unavailable.", 503)

    @app.exception_handler(DocumentLeaseConflictError)
    @app.exception_handler(SourceLeaseConflictError)
    async def graph_document_conflict(
        request: Request, error: DocumentLeaseConflictError | SourceLeaseConflictError
    ) -> JSONResponse:
        return _error("document_conflict", "Document indexing is already in progress.", 409)

    @app.get("/auth/config", response_model=AuthConfigResponse)
    async def auth_config(request: Request) -> AuthConfigResponse:
        handler = cast(AuthHandler, request.app.state.auth_handler)
        if handler.configured:
            return AuthConfigResponse(auth_configured=True, auth_mode="enabled")
        guest = handler.guest_principal()
        return AuthConfigResponse(
            auth_configured=False,
            auth_mode="disabled",
            access_token=handler.create_token(guest),
            token_type="bearer",
            username=guest.username,
            role="guest",
        )

    @app.post("/login", response_model=LoginResponse)
    async def login(request: Request, request_body: LoginRequest) -> LoginResponse | JSONResponse:
        handler = cast(AuthHandler, request.app.state.auth_handler)
        if not handler.configured:
            principal = handler.guest_principal()
        else:
            try:
                principal = handler.authenticate(request_body.username, request_body.password)
            except AuthenticationError:
                return _error("auth_unauthorized", "Incorrect username or password.", 401)
        return LoginResponse(
            access_token=handler.create_token(principal),
            auth_mode="enabled" if handler.configured else "disabled",
            username=principal.username,
            role=principal.role,
        )

    @app.get("/health")
    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/live")
    async def health_live() -> dict[str, object]:
        return {"status": "alive", "live": True}

    @app.get("/health/ready")
    async def health_ready(
        services: Annotated[AppServices, Depends(get_services)],
    ) -> JSONResponse:
        report = await (
            services.health.check() if services.health is not None else HealthService(()).check()
        )
        return JSONResponse(
            status_code=200 if report.ready else 503,
            content=_health_response(report, detailed=False),
        )

    @app.get("/health/detail")
    async def health_detail(
        services: Annotated[AppServices, Depends(get_services)],
        admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    ) -> JSONResponse:
        if not _admin_authorized(supplied=admin_token, configured=services.admin_token):
            return _error("admin_unauthorized", "Administrator authorization is required.", 401)
        report = await (
            services.health.check(detailed=True)
            if services.health is not None
            else HealthService(()).check(detailed=True)
        )
        return JSONResponse(
            status_code=200 if report.ready else 503,
            content=_health_response(report, detailed=True),
        )

    @app.post("/admin/recovery")
    @app.post("/api/admin/recovery")
    async def recover_graph(
        request: Request,
        services: Annotated[AppServices, Depends(get_services)],
        admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    ) -> JSONResponse:
        if not _admin_authorized(supplied=admin_token, configured=services.admin_token):
            return _error("admin_unauthorized", "Administrator authorization is required.", 401)
        if services.recover_graph is None:
            return _error("admin_unavailable", "Graph recovery is unavailable.", 503)
        try:
            recovered = await services.recover_graph()
        except Exception as error:
            _logger.warning(
                "manual graph recovery failed: request_id=%s cause=%s",
                request.state.request_id,
                type(error).__name__,
            )
            return _error("recovery_unavailable", "Graph recovery is unavailable.", 503)
        return JSONResponse(status_code=200, content={"recovered": recovered})

    @app.post("/admin/gc")
    @app.post("/api/admin/gc")
    async def run_gc(
        services: Annotated[AppServices, Depends(get_services)],
        admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    ) -> JSONResponse:
        if not _admin_authorized(supplied=admin_token, configured=services.admin_token):
            return _error("admin_unauthorized", "Administrator authorization is required.", 401)
        if services.collect_graph is None:
            return _error("admin_unavailable", "Graph GC is unavailable.", 503)
        try:
            result = await services.collect_graph()
        except Exception as error:
            _logger.warning("manual graph GC failed: cause=%s", type(error).__name__)
            return _error("gc_unavailable", "Graph GC is unavailable.", 503)
        return JSONResponse(status_code=200, content=asdict(result))

    @app.post("/admin/reindex", response_model=ReindexJobResponse, status_code=202)
    @app.post("/api/admin/reindex", response_model=ReindexJobResponse, status_code=202)
    async def create_reindex_job(
        services: Annotated[AppServices, Depends(get_services)],
        request_body: Annotated[ReindexRequest | None, Body()] = None,
        admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    ) -> Response:
        if not _admin_authorized(supplied=admin_token, configured=services.admin_token):
            return _error("admin_unauthorized", "Administrator authorization is required.", 401)
        if services.reindex is None:
            return _error("admin_unavailable", "Document reindexing is unavailable.", 503)
        if services.vector_profile_migration is not None:
            await _require_read_path_ready(services)
        document_ids = request_body.document_ids if request_body is not None else None
        if document_ids is not None and any(
            not document_id.strip() or len(document_id) > 255 for document_id in document_ids
        ):
            return _error("invalid_reindex_request", "Document IDs are invalid.", 422)
        job = await services.reindex.create_job(document_ids)
        return JSONResponse(status_code=202, content=_reindex_response(job).model_dump())

    @app.post("/admin/rebuild", response_model=ReindexJobResponse, status_code=202)
    @app.post("/api/admin/rebuild", response_model=ReindexJobResponse, status_code=202)
    async def create_rebuild_job(
        services: Annotated[AppServices, Depends(get_services)],
        admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    ) -> Response:
        if not _admin_authorized(supplied=admin_token, configured=services.admin_token):
            return _error("admin_unauthorized", "Administrator authorization is required.", 401)
        if services.reindex is None:
            return _error("admin_unavailable", "Document rebuilding is unavailable.", 503)
        if services.vector_profile_migration is not None:
            await _require_read_path_ready(services)
        job = await services.reindex.create_job(None)
        return JSONResponse(status_code=202, content=_reindex_response(job).model_dump())

    @app.get("/admin/reindex/{job_id}", response_model=ReindexJobResponse)
    @app.get("/api/admin/reindex/{job_id}", response_model=ReindexJobResponse)
    async def reindex_job_status(
        job_id: str,
        services: Annotated[AppServices, Depends(get_services)],
        admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    ) -> Response:
        if not _admin_authorized(supplied=admin_token, configured=services.admin_token):
            return _error("admin_unauthorized", "Administrator authorization is required.", 401)
        if services.reindex is None:
            return _error("admin_unavailable", "Document reindexing is unavailable.", 503)
        job = await services.reindex.status(job_id)
        if job is None:
            return _error("reindex_job_not_found", "The reindex job does not exist.", 404)
        return JSONResponse(status_code=200, content=_reindex_response(job).model_dump())

    @app.get("/admin/vector-profile", response_model=VectorProfileMigrationResponse)
    @app.get("/api/admin/vector-profile", response_model=VectorProfileMigrationResponse)
    async def vector_profile_status(
        request: Request,
        services: Annotated[AppServices, Depends(get_services)],
        admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    ) -> JSONResponse:
        if not _admin_authorized(supplied=admin_token, configured=services.admin_token):
            return _error("admin_unauthorized", "Administrator authorization is required.", 401)
        migration = services.vector_profile_migration
        target = services.vector_profile_target
        if migration is None or target is None:
            return _error(
                "vector_profile_unavailable",
                "Vector-profile migration is unavailable.",
                503,
            )
        return await _run_vector_profile_operation(
            migration.status,
            target_profile=target,
            request_id=request.state.request_id,
        )

    @app.post(
        "/admin/vector-profile/start",
        response_model=VectorProfileMigrationResponse,
        status_code=202,
    )
    @app.post(
        "/api/admin/vector-profile/start",
        response_model=VectorProfileMigrationResponse,
        status_code=202,
    )
    async def start_vector_profile_migration(
        request: Request,
        request_body: VectorProfileActionRequest,
        services: Annotated[AppServices, Depends(get_services)],
        admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    ) -> JSONResponse:
        if not _admin_authorized(supplied=admin_token, configured=services.admin_token):
            return _error("admin_unauthorized", "Administrator authorization is required.", 401)
        migration = services.vector_profile_migration
        target = services.vector_profile_target
        if migration is None or target is None:
            return _error(
                "vector_profile_unavailable",
                "Vector-profile migration is unavailable.",
                503,
            )
        return await _run_vector_profile_operation(
            lambda: migration.start(confirmed=request_body.confirm),
            target_profile=target,
            request_id=request.state.request_id,
            success_status=202,
        )

    @app.post(
        "/admin/vector-profile/commit", response_model=VectorProfileMigrationResponse
    )
    @app.post(
        "/api/admin/vector-profile/commit", response_model=VectorProfileMigrationResponse
    )
    async def commit_vector_profile_migration(
        request: Request,
        request_body: VectorProfileCommitRequest,
        services: Annotated[AppServices, Depends(get_services)],
        admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    ) -> JSONResponse:
        if not _admin_authorized(supplied=admin_token, configured=services.admin_token):
            return _error("admin_unauthorized", "Administrator authorization is required.", 401)
        migration = services.vector_profile_migration
        target = services.vector_profile_target
        if migration is None or target is None:
            return _error(
                "vector_profile_unavailable",
                "Vector-profile migration is unavailable.",
                503,
            )
        return await _run_vector_profile_operation(
            lambda: migration.commit(
                confirmed=request_body.confirm,
                evaluation_acknowledged=request_body.evaluation_acknowledged,
            ),
            target_profile=target,
            request_id=request.state.request_id,
        )

    @app.post(
        "/admin/vector-profile/rollback", response_model=VectorProfileMigrationResponse
    )
    @app.post(
        "/api/admin/vector-profile/rollback", response_model=VectorProfileMigrationResponse
    )
    async def rollback_vector_profile_migration(
        request: Request,
        request_body: VectorProfileActionRequest,
        services: Annotated[AppServices, Depends(get_services)],
        admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    ) -> JSONResponse:
        if not _admin_authorized(supplied=admin_token, configured=services.admin_token):
            return _error("admin_unauthorized", "Administrator authorization is required.", 401)
        migration = services.vector_profile_migration
        target = services.vector_profile_target
        if migration is None or target is None:
            return _error(
                "vector_profile_unavailable",
                "Vector-profile migration is unavailable.",
                503,
            )
        return await _run_vector_profile_operation(
            lambda: migration.rollback(confirmed=request_body.confirm),
            target_profile=target,
            request_id=request.state.request_id,
        )

    @app.get("/admin/reranker", response_model=LocalRerankerStatusResponse)
    @app.get("/api/admin/reranker", response_model=LocalRerankerStatusResponse)
    async def local_reranker_status(
        services: Annotated[AppServices, Depends(get_services)],
        admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    ) -> JSONResponse:
        if not _admin_authorized(supplied=admin_token, configured=services.admin_token):
            return _local_install_error(
                LocalRerankerInstallError(
                    "admin_unauthorized", "Administrator authorization is required."
                )
            )
        if services.local_reranker is None:
            return _error("admin_unavailable", "Local reranker management is unavailable.", 503)
        return JSONResponse(status_code=200, content=asdict(await services.local_reranker.status()))

    @app.post(
        "/admin/reranker/install", response_model=LocalRerankerStatusResponse, status_code=202
    )
    @app.post(
        "/api/admin/reranker/install", response_model=LocalRerankerStatusResponse, status_code=202
    )
    async def install_local_reranker(
        request_body: LocalRerankerInstallRequest,
        services: Annotated[AppServices, Depends(get_services)],
        admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    ) -> JSONResponse:
        if not _admin_authorized(supplied=admin_token, configured=services.admin_token):
            return _local_install_error(
                LocalRerankerInstallError(
                    "admin_unauthorized", "Administrator authorization is required."
                )
            )
        if services.local_reranker is None:
            return _error("admin_unavailable", "Local reranker management is unavailable.", 503)
        if not request_body.confirm:
            return _error(
                "confirmation_required",
                "Explicit installation confirmation is required.",
                422,
            )
        if request_body.repository != ALLOWED_MODEL_REPOSITORY:
            return _error(
                "repository_not_allowed", "The requested model repository is not allowed.", 422
            )
        if request_body.revision != PINNED_MODEL_REVISION:
            return _error(
                "revision_not_allowed", "The requested model revision is not allowed.", 422
            )
        try:
            status = await services.local_reranker.start(
                supplied_admin_token=admin_token,
                repository=request_body.repository,
                revision=request_body.revision,
                confirmed=request_body.confirm,
            )
        except LocalRerankerInstallError as error:
            return _local_install_error(error)
        return JSONResponse(status_code=202, content=asdict(status))

    @app.post("/admin/reranker/cancel", response_model=LocalRerankerStatusResponse)
    @app.post("/api/admin/reranker/cancel", response_model=LocalRerankerStatusResponse)
    async def cancel_local_reranker(
        services: Annotated[AppServices, Depends(get_services)],
        admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
    ) -> JSONResponse:
        if not _admin_authorized(supplied=admin_token, configured=services.admin_token):
            return _local_install_error(
                LocalRerankerInstallError(
                    "admin_unauthorized", "Administrator authorization is required."
                )
            )
        if services.local_reranker is None:
            return _error("admin_unavailable", "Local reranker management is unavailable.", 503)
        return JSONResponse(status_code=200, content=asdict(await services.local_reranker.cancel()))

    @app.post("/api/rag/retrieve", response_model=RagRetrieveResponse)
    @app.post("/rag/retrieve", response_model=RagRetrieveResponse)
    async def retrieve_rag(
        request: Request,
        request_body: RetrieveRagRequest,
        services: Annotated[AppServices, Depends(get_services)],
    ) -> RagRetrieveResponse:
        await _require_read_path_ready(services)
        candidate_top_k, max_input_tokens = _retrieve_limits(
            request_body=request_body,
            services=services,
        )
        if services.retrieve_rag is None:
            raise RagRetrievalError("The retrieval workflow is unavailable.")
        result = await services.retrieve_rag.retrieve(
            question=request_body.question,
            options=QueryOptions(
                similarity_top_k=request_body.similarity_top_k,
                retrieval_mode=request_body.retrieval_mode,
                candidate_top_k=candidate_top_k,
                max_input_tokens=max_input_tokens,
                direct_method=request_body.direct_method,
            ),
            context=InvocationContext(request.state.request_id, "/rag/retrieve"),
        )
        return _retrieve_response(
            result,
            similarity_top_k=request_body.similarity_top_k,
            candidate_top_k=candidate_top_k,
            services=services,
        )

    @app.post("/api/rag/ask", response_model=RagResponse)
    @app.post("/rag/ask", response_model=RagResponse)
    async def ask_rag(
        request: Request,
        request_body: AskRagRequest,
        services: Annotated[AppServices, Depends(get_services)],
    ) -> RagResponse:
        await _require_read_path_ready(services)
        _validate_rerank_limit(
            similarity_top_k=request_body.similarity_top_k,
            services=services,
        )
        answer = await services.answer_rag.answer(
            question=request_body.question,
            options=QueryOptions(
                similarity_top_k=request_body.similarity_top_k,
                retrieval_mode=request_body.retrieval_mode,
                candidate_top_k=services.effective_candidate_top_k,
            ),
            context=InvocationContext(request.state.request_id, "/rag/ask"),
        )
        response = _response(answer)
        persisted = await _persist_conversation_turn(
            services=services,
            request_body=request_body,
            answer=answer,
            mode="rag",
            request_id=request.state.request_id,
        )
        if persisted is not None:
            response.session_id = persisted[0]
            response.turn_id = persisted[1]
        return response

    @app.post("/api/agent/chat", response_model=RagResponse)
    @app.post("/agent/chat", response_model=RagResponse)
    async def agent_chat(
        request: Request,
        request_body: AgentChatRequest,
        services: Annotated[AppServices, Depends(get_services)],
    ) -> RagResponse:
        await _require_read_path_ready(services)
        _validate_rerank_limit(
            similarity_top_k=request_body.similarity_top_k,
            services=services,
        )
        answer = await services.chat_agent.answer(
            question=request_body.question,
            options=QueryOptions(
                similarity_top_k=request_body.similarity_top_k,
                retrieval_mode=request_body.retrieval_mode,
                candidate_top_k=services.effective_candidate_top_k,
            ),
            context=InvocationContext(request.state.request_id, "/agent/chat"),
        )
        response = _response(answer)
        persisted = await _persist_conversation_turn(
            services=services,
            request_body=request_body,
            answer=answer,
            mode="agent",
            request_id=request.state.request_id,
        )
        if persisted is not None:
            response.session_id = persisted[0]
            response.turn_id = persisted[1]
        return response

    @app.get("/api/documents", response_model=list[DocumentSummaryResponse])
    async def list_documents(
        services: Annotated[AppServices, Depends(get_services)],
    ) -> list[dict[str, object]]:
        return [asdict(item) for item in await _required_service(services.documents).list_async()]

    @app.post(
        "/api/documents",
        response_model=DocumentSummaryResponse,
        status_code=201,
        openapi_extra={
            "requestBody": {
                "content": {
                    "application/pdf": {"schema": {"type": "string", "format": "binary"}},
                    "text/csv": {"schema": {"type": "string", "format": "binary"}},
                    "text/plain": {"schema": {"type": "string", "format": "binary"}},
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {
                        "schema": {"type": "string", "format": "binary"}
                    },
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": {
                        "schema": {"type": "string", "format": "binary"}
                    },
                }
            }
        },
    )
    async def upload_document(
        services: Annotated[AppServices, Depends(get_services)],
        body: Annotated[bytes, Body(media_type="text/markdown")],
        file_name: Annotated[str, Header(alias="X-File-Name")],
        content_type: Annotated[str, Header(alias="Content-Type")],
    ) -> dict[str, object]:
        await _require_read_path_ready(services)
        document_service = _required_service(services.documents)
        if getattr(document_service, "_async_repository", None) is not None:
            summary = await document_service.upload_async(
                file_name=unquote(file_name),
                content=body,
                media_type=content_type,
            )
        else:
            summary = document_service.upload(
                file_name=unquote(file_name),
                content=body,
                media_type=content_type,
            )
        return asdict(summary)

    @app.get("/api/documents/{document_id}", response_model=DocumentDetailResponse)
    async def document_detail(
        document_id: str,
        services: Annotated[AppServices, Depends(get_services)],
    ) -> dict[str, object]:
        return asdict(await _required_service(services.documents).detail_async(document_id))

    @app.post("/api/documents/{document_id}/index")
    async def index_document_route(
        document_id: str,
        services: Annotated[AppServices, Depends(get_services)],
    ) -> dict[str, object]:
        await _require_read_path_ready(services)
        document_service = _required_service(services.documents)
        if (
            getattr(document_service, "_source_indexer", None) is not None
            or getattr(document_service, "_graph_indexer", None) is not None
        ):
            result = await document_service.index_document_async(document_id)
        else:
            result = document_service.index_document(document_id)
        return asdict(result)

    @app.delete("/api/documents/{document_id}", status_code=204)
    async def delete_document_route(
        document_id: str,
        services: Annotated[AppServices, Depends(get_services)],
    ) -> Response:
        await _require_read_path_ready(services)
        document_service = _required_service(services.documents)
        if (
            getattr(document_service, "_source_indexer", None) is not None
            or getattr(document_service, "_graph_indexer", None) is not None
        ):
            await document_service.delete_async(document_id)
        else:
            document_service.delete(document_id)
        return Response(status_code=204)

    @app.get("/api/traces")
    def list_traces(
        services: Annotated[AppServices, Depends(get_services)],
    ) -> list[dict[str, object]]:
        return [asdict(item) for item in _required_service(services.traces).list()]

    @app.get("/api/traces/{trace_id}", response_model=None)
    def trace_detail(
        trace_id: str,
        services: Annotated[AppServices, Depends(get_services)],
    ) -> dict[str, object] | JSONResponse:
        detail = _required_service(services.traces).detail(trace_id)
        if detail is None:
            return _error("trace_not_found", "The requested trace does not exist.", 404)
        return detail


    @app.post("/api/conversations", response_model=ConversationDetailResponse, status_code=201)
    async def create_conversation(
        request: Request,
        services: Annotated[AppServices, Depends(get_services)],
        request_body: CreateConversationRequest | None = None,
    ) -> ConversationDetailResponse:
        repository = _required_service(services.conversations)
        title = request_body.title if request_body is not None else "New conversation"
        session = await repository.create_session(title=title)
        return ConversationDetailResponse(
            session_id=session.session_id,
            workspace_id=session.workspace_id,
            title=session.title,
            created_at=session.created_at,
            updated_at=session.updated_at,
            turns=[],
        )

    @app.get("/api/conversations", response_model=list[ConversationSummaryResponse])
    async def list_conversations(
        services: Annotated[AppServices, Depends(get_services)],
        limit: int = Query(default=20, ge=1, le=100),
    ) -> list[ConversationSummaryResponse]:
        repository = _required_service(services.conversations)
        summaries = await repository.list_sessions(limit=limit)
        return [
            ConversationSummaryResponse(
                session_id=item.session_id,
                workspace_id=item.workspace_id,
                title=item.title,
                turn_count=item.turn_count,
                last_question=item.last_question,
                created_at=item.created_at,
                updated_at=item.updated_at,
            )
            for item in summaries
        ]

    @app.get("/api/conversations/{session_id}", response_model=ConversationDetailResponse)
    async def conversation_detail(
        session_id: str,
        services: Annotated[AppServices, Depends(get_services)],
    ) -> ConversationDetailResponse | JSONResponse:
        repository = _required_service(services.conversations)
        detail = await repository.get_session(session_id)
        if detail is None:
            return _error("conversation_not_found", "The requested conversation does not exist.", 404)
        return ConversationDetailResponse(
            session_id=detail.session_id,
            workspace_id=detail.workspace_id,
            title=detail.title,
            created_at=detail.created_at,
            updated_at=detail.updated_at,
            turns=[
                ConversationTurnResponse(
                    turn_id=turn.turn_id,
                    turn_no=turn.turn_no,
                    question=turn.question,
                    mode=turn.mode,
                    retrieval_mode=turn.retrieval_mode,
                    top_k=turn.top_k,
                    status=turn.status,
                    answer=turn.answer,
                    sources_json=turn.sources_json,
                    error=turn.error,
                    request_id=turn.request_id,
                    created_at=turn.created_at,
                )
                for turn in detail.turns
            ],
        )

    @app.delete("/api/conversations/{session_id}", status_code=204)
    async def delete_conversation(
        session_id: str,
        services: Annotated[AppServices, Depends(get_services)],
    ) -> Response:
        repository = _required_service(services.conversations)
        await repository.delete_session(session_id)
        return Response(status_code=204)

    return app



