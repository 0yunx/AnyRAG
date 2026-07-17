"""JSON-only API that injects workflows and maps typed failures safely."""

import logging
import re
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Annotated, AsyncIterator, Literal, cast
from urllib.parse import unquote
from uuid import uuid4

from fastapi import Body, Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from backend.agents.rag_agent import AgentChatWorkflow, AgentGroundingError
from backend.core.contracts import (
    QueryOptions,
    RagAnswer,
    RagRetrievalError,
    RagSynthesisError,
    RerankCandidateLimitError,
    RerankerNetworkError,
    RerankerServiceError,
)
from backend.logging import InvocationContext
from backend.logging.trace_reader import TraceReader
from backend.loaders.markdown_source import (
    DocumentEncodingError,
    DocumentNameError,
    DocumentNotFoundError,
)
from backend.persistence.repository import DocumentBusyError, MetadataStoreError
from backend.vector_store.chroma_store import VectorStoreError
from backend.workflows.document_library import (
    DocumentConflictError,
    DocumentLibrary,
    DocumentSizeError,
)
from backend.workflows.rag_answer import AnswerRagWorkflow

_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AppServices:
    """Application workflows injected once by the composition boundary."""

    answer_rag: AnswerRagWorkflow
    chat_agent: AgentChatWorkflow
    rerank_candidate_top_k: int
    documents: DocumentLibrary | None = None
    traces: TraceReader | None = None


class AskRagRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4_000)
    similarity_top_k: int = Field(default=5, ge=1, le=50)


class AgentChatRequest(AskRagRequest):
    """Stateless Agent chat accepts the same bounded RAG request shape."""


class SourceCitation(BaseModel):
    document_id: str
    chunk_id: str
    source_path: str
    score: float | None
    excerpt: str = Field(max_length=500)


class RagResponse(BaseModel):
    status: Literal["answered", "no_match"]
    answer: str
    sources: list[SourceCitation]


class DocumentSummaryResponse(BaseModel):
    document_id: str
    file_name: str
    status: str
    chunk_count: int
    updated_at: str | None
    content_hash: str | None
    error_code: str | None


class DocumentChunkResponse(BaseModel):
    chunk_id: str
    chunk_index: int
    text: str


class DocumentDetailResponse(BaseModel):
    summary: DocumentSummaryResponse
    chunks: list[DocumentChunkResponse]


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
            )
            for source in answer.sources
        ],
    )


def _error(code: str, message: str, status_code: int) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"error": {"code": code, "message": message}})


def get_services(request: Request) -> AppServices:
    """Resolve the lifespan-built service graph without exposing infrastructure clients."""
    return cast(AppServices, request.app.state.services)


def _validate_rerank_limit(*, similarity_top_k: int, services: AppServices) -> None:
    if similarity_top_k > services.rerank_candidate_top_k:
        raise RerankCandidateLimitError("The requested result count exceeds the reranking candidate pool.")


def create_app(services: AppServices | None = None) -> FastAPI:
    """Create routes from injected workflows; no route constructs infrastructure clients."""
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if services is None:
            from backend.composition import build_chat_dependencies

            dependencies = build_chat_dependencies()
            app.state.services = AppServices(
                answer_rag=dependencies.answer_rag,
                chat_agent=dependencies.chat_agent,
                rerank_candidate_top_k=dependencies.indexing.settings.rerank.candidate_top_k,
                documents=DocumentLibrary(
                    repository=dependencies.indexing.repository,
                    vector_store=dependencies.indexing.vector_store,
                    identity=dependencies.indexing.identity,
                    index=dependencies.indexing.index,
                ),
                traces=TraceReader(dependencies.indexing.settings.invocation_log.directory),
            )
        else:
            app.state.services = services
        yield

    app = FastAPI(lifespan=lifespan)
    if services is not None:
        app.state.services = services

    @app.middleware("http")
    async def request_id(request: Request, call_next: RequestResponseEndpoint) -> Response:
        supplied = request.headers.get("X-Request-ID")
        request_id_value = supplied if supplied and _REQUEST_ID.fullmatch(supplied) else uuid4().hex
        request.state.request_id = request_id_value
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id_value
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, _: RequestValidationError) -> JSONResponse:
        return _error("validation_error", "Request validation failed.", 422)

    @app.exception_handler(RagRetrievalError)
    @app.exception_handler(RagSynthesisError)
    @app.exception_handler(AgentGroundingError)
    async def unavailable_error(request: Request, error: Exception) -> JSONResponse:
        _logger.warning("rag request unavailable: request_id=%s cause=%s", request.state.request_id, type(error).__name__)
        return _error("rag_unavailable", "The grounded answer service is unavailable.", 503)

    @app.exception_handler(RerankCandidateLimitError)
    async def rerank_limit_error(request: Request, error: RerankCandidateLimitError) -> JSONResponse:
        _logger.warning("rerank limit rejected: request_id=%s cause=%s", request.state.request_id, type(error).__name__)
        return _error("rerank_candidate_limit_exceeded", "Requested result count exceeds the reranking limit.", 422)

    @app.exception_handler(RerankerNetworkError)
    async def reranker_network_error(request: Request, error: RerankerNetworkError) -> JSONResponse:
        _logger.warning("reranker unavailable: request_id=%s cause=%s", request.state.request_id, type(error).__name__)
        return _error("reranker_network_unavailable", "The reranker network is unavailable.", 503)

    @app.exception_handler(RerankerServiceError)
    async def reranker_service_error(request: Request, error: RerankerServiceError) -> JSONResponse:
        _logger.warning("reranker unavailable: request_id=%s cause=%s", request.state.request_id, type(error).__name__)
        return _error("reranker_service_unavailable", "The reranker service is unavailable.", 503)

    @app.exception_handler(DocumentNameError)
    @app.exception_handler(DocumentEncodingError)
    @app.exception_handler(DocumentSizeError)
    async def document_validation_error(request: Request, error: Exception) -> JSONResponse:
        return _error("invalid_document", str(error), 422)

    @app.exception_handler(DocumentNotFoundError)
    async def document_not_found(request: Request, error: DocumentNotFoundError) -> JSONResponse:
        return _error("document_not_found", str(error), 404)

    @app.exception_handler(DocumentConflictError)
    @app.exception_handler(DocumentBusyError)
    async def document_conflict(request: Request, error: Exception) -> JSONResponse:
        return _error("document_conflict", str(error), 409)

    @app.exception_handler(MetadataStoreError)
    @app.exception_handler(VectorStoreError)
    async def document_unavailable(request: Request, error: Exception) -> JSONResponse:
        _logger.warning("document service unavailable: request_id=%s cause=%s", request.state.request_id, type(error).__name__)
        return _error("document_service_unavailable", "The document service is unavailable.", 503)

    @app.get("/health")
    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/rag/ask", response_model=RagResponse)
    @app.post("/rag/ask", response_model=RagResponse)
    async def ask_rag(
        request: Request,
        request_body: AskRagRequest,
        services: Annotated[AppServices, Depends(get_services)],
    ) -> RagResponse:
        _validate_rerank_limit(
            similarity_top_k=request_body.similarity_top_k,
            services=services,
        )
        return _response(
            await services.answer_rag.answer(
                question=request_body.question,
                options=QueryOptions(similarity_top_k=request_body.similarity_top_k),
                context=InvocationContext(request.state.request_id, "/rag/ask"),
            )
        )

    @app.post("/api/agent/chat", response_model=RagResponse)
    @app.post("/agent/chat", response_model=RagResponse)
    async def agent_chat(
        request: Request,
        request_body: AgentChatRequest,
        services: Annotated[AppServices, Depends(get_services)],
    ) -> RagResponse:
        _validate_rerank_limit(
            similarity_top_k=request_body.similarity_top_k,
            services=services,
        )
        return _response(
            await services.chat_agent.answer(
                question=request_body.question,
                options=QueryOptions(similarity_top_k=request_body.similarity_top_k),
                context=InvocationContext(request.state.request_id, "/agent/chat"),
            )
        )

    @app.get("/api/documents", response_model=list[DocumentSummaryResponse])
    def list_documents(
        services: Annotated[AppServices, Depends(get_services)],
    ) -> list[dict[str, object]]:
        return [asdict(item) for item in _required_service(services.documents).list()]

    @app.post("/api/documents", response_model=DocumentSummaryResponse, status_code=201)
    def upload_document(
        services: Annotated[AppServices, Depends(get_services)],
        body: Annotated[bytes, Body(media_type="text/markdown")],
        file_name: Annotated[str, Header(alias="X-File-Name")],
    ) -> dict[str, object]:
        return asdict(
            _required_service(services.documents).upload(
                file_name=unquote(file_name), content=body
            )
        )

    @app.get("/api/documents/{document_id}", response_model=DocumentDetailResponse)
    def document_detail(
        document_id: str, services: Annotated[AppServices, Depends(get_services)],
    ) -> dict[str, object]:
        return asdict(_required_service(services.documents).detail(document_id))

    @app.post("/api/documents/{document_id}/index")
    def index_document_route(
        document_id: str, services: Annotated[AppServices, Depends(get_services)],
    ) -> dict[str, object]:
        return asdict(_required_service(services.documents).index_document(document_id))

    @app.delete("/api/documents/{document_id}", status_code=204)
    def delete_document_route(
        document_id: str, services: Annotated[AppServices, Depends(get_services)],
    ) -> Response:
        _required_service(services.documents).delete(document_id)
        return Response(status_code=204)

    @app.get("/api/traces")
    def list_traces(services: Annotated[AppServices, Depends(get_services)]) -> list[dict[str, object]]:
        return [asdict(item) for item in _required_service(services.traces).list()]

    @app.get("/api/traces/{trace_id}", response_model=None)
    def trace_detail(
        trace_id: str, services: Annotated[AppServices, Depends(get_services)],
    ) -> dict[str, object] | JSONResponse:
        detail = _required_service(services.traces).detail(trace_id)
        if detail is None:
            return _error("trace_not_found", "The requested trace does not exist.", 404)
        return detail

    frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    assets = frontend_dist / "assets"
    if (frontend_dist / "index.html").is_file() and assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="frontend-assets")

        @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
        async def frontend_fallback(full_path: str) -> Response:
            if full_path.startswith("api/"):
                return _error("not_found", "The requested API route does not exist.", 404)
            return FileResponse(frontend_dist / "index.html")

    return app
