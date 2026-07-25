"""
The sole runtime boundary that reads `.env` and constructs infrastructure settings.
这个模块负责读取 `.env` 文件并构建基础设施设置。
"""

import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Mapping
from urllib.parse import urlparse

from dotenv import load_dotenv

from backend.core.contracts import (
    MVP_EMBEDDING_MODEL,
    RESERVED_ANSWER_TOKENS,
    SERVER_MAX_INPUT_TOKENS,
)

if TYPE_CHECKING:
    from llama_index.core import VectorStoreIndex

    from backend.agents.rag_agent import AgentChatWorkflow
    from backend.chunkers.markdown_chunker import MarkdownChunker
    from backend.extractors.openai_compatible import OpenAICompatibleDescriptionSummarizer
    from backend.persistence.graph_repository import AsyncGraphRepository
    from backend.persistence.repository import DocumentRepository
    from backend.vector_store.async_chroma import AsyncChromaVectorStore
    from backend.vector_store.chroma_store import ChromaDocumentStore, CollectionIdentity
    from backend.workflows.extraction_runtime import RetryingCachedGraphExtractor
    from backend.workflows.gc_runtime import GraphGcRunner
    from backend.rerankers.local_installer import LocalRerankerManager
    from backend.workflows.document_library import GraphIndexer
    from backend.workflows.source_ingestion import IngestionService
    from backend.workflows.mixed_answer import MixedAnswerWorkflow
    from backend.workflows.rag_answer import LlamaIndexAnswerWorkflow
    from backend.workflows.retrieve_rag import RetrieveRagWorkflow


class RagConfigurationError(ValueError):
    """Raised before serving when required runtime configuration is invalid."""


@dataclass(frozen=True)
class EmbeddingSettings:
    """Added OpenAI-compatible embedding configuration; secrets never leave composition."""

    api_key: str
    base_url: str
    model: str
    batch_size: int


@dataclass(frozen=True)
class ChunkingSettings:
    """Local tokenizer asset and deterministic chunk policy settings."""

    tokenizer_path: Path
    max_tokens: int
    overlap_tokens: int


@dataclass(frozen=True)
class StorageSettings:
    """Added local persistence paths supplied by deployment configuration."""

    chroma_persist_directory: Path
    sqlite_database_url: str


@dataclass(frozen=True)
class LlmSettings:
    """OpenAI-compatible synthesis and Agent model settings kept at composition."""

    api_key: str
    base_url: str
    model: str


@dataclass(frozen=True)
class RerankSettings:
    """Cohere reranking configuration retained only at the composition boundary."""

    api_key: str
    model: str
    candidate_top_k: int


@dataclass(frozen=True)
class InvocationLogSettings:
    """Local invocation-record directory kept outside the source tree."""

    directory: Path


@dataclass(frozen=True)
class GraphSettings:
    workspace_id: str
    chunk_collection: str
    entity_collection: str
    relation_collection: str
    extraction_concurrency: int
    source_metadata_limit: int
    source_metadata_policy: str
    candidate_top_k: int
    candidate_cap: int
    chunk_score_threshold: float | None
    entity_score_threshold: float | None
    relation_score_threshold: float | None
    aware_retrieval_enabled: bool
    related_chunk_selection: Literal["VECTOR", "WEIGHT"]
    entity_context_max_tokens: int
    relation_context_max_tokens: int
    gc_retention_hours: int
    gc_retention_versions: int


@dataclass(frozen=True)
class LocalRerankerSettings:
    enabled: bool
    model_path: Path
    model_repo: str
    pinned_revision: str
    device: str
    download_enabled: bool


@dataclass(frozen=True)
class AdminSettings:
    api_token: str | None


@dataclass(frozen=True)
class AppSettings:
    """Validated settings passed from composition into infrastructure factories."""

    embedding: EmbeddingSettings
    chunking: ChunkingSettings
    storage: StorageSettings
    llm: LlmSettings
    rerank: RerankSettings
    invocation_log: InvocationLogSettings
    graph: GraphSettings
    local_reranker: LocalRerankerSettings
    admin: AdminSettings


@dataclass(frozen=True)
class IndexingDependencies:
    """Concrete infrastructure assembled once at the composition boundary."""

    settings: AppSettings
    identity: "CollectionIdentity"
    chunker: "MarkdownChunker"
    repository: "DocumentRepository"
    vector_store: "ChromaDocumentStore"
    index: "VectorStoreIndex"


@dataclass(frozen=True)
class ChatDependencies:
    """Complete stateless RAG and Agent workflow graph for API construction."""

    indexing: IndexingDependencies
    answer_rag: "LlamaIndexAnswerWorkflow | MixedAnswerWorkflow"
    chat_agent: "AgentChatWorkflow"
    graph: "GraphDependencies"


@dataclass(frozen=True)
class GraphDependencies:
    repository: "AsyncGraphRepository"
    chunk_store: "AsyncChromaVectorStore"
    entity_store: "AsyncChromaVectorStore"
    relation_store: "AsyncChromaVectorStore"
    retrieve_rag: "RetrieveRagWorkflow"
    answer_rag: "MixedAnswerWorkflow"
    extractor: "RetryingCachedGraphExtractor"
    summarize: "OpenAICompatibleDescriptionSummarizer"
    index_document: "GraphIndexer"
    gc_runner: "GraphGcRunner"
    local_reranker: "LocalRerankerManager"
    embedding_health: Callable[[], Awaitable[None]]
    llm_health: Callable[[], Awaitable[None]]
    reranker_health: Callable[[], Awaitable[None]]


def _required(environment: Mapping[str, str], name: str) -> str:
    value = environment.get(name)
    if not value:
        raise RagConfigurationError(f"Missing required configuration: {name}.")
    return value


def _validate_base_url(value: str, *, name: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc:
        raise RagConfigurationError(f"{name} must be an absolute HTTPS URL.")
    return value


def _bounded_positive_int(environment: Mapping[str, str], *, name: str, maximum: int) -> int:
    try:
        value = int(_required(environment, name))
    except ValueError as error:
        raise RagConfigurationError(f"{name} must be an integer.") from error
    if not 1 <= value <= maximum:
        raise RagConfigurationError(f"{name} must be between 1 and {maximum}.")
    return value


def _defaulted_int(
    environment: Mapping[str, str], *, name: str, default: int, minimum: int, maximum: int
) -> int:
    raw = environment.get(name, str(default))
    try:
        value = int(raw)
    except ValueError as error:
        raise RagConfigurationError(f"{name} must be an integer.") from error
    if not minimum <= value <= maximum:
        raise RagConfigurationError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _optional_threshold(environment: Mapping[str, str], name: str) -> float | None:
    raw = environment.get(name, "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError as error:
        raise RagConfigurationError(f"{name} must be a number or blank.") from error
    if not -1 <= value <= 1:
        raise RagConfigurationError(f"{name} must be between -1 and 1.")
    return value


def _boolean(environment: Mapping[str, str], name: str, *, default: bool = False) -> bool:
    raw = environment.get(name, "true" if default else "false").strip().casefold()
    if raw not in {"true", "false"}:
        raise RagConfigurationError(f"{name} must be true or false.")
    return raw == "true"


def load_settings(environment: Mapping[str, str] | None = None) -> AppSettings:
    """Load `.env` once and return all typed MVP runtime settings.

    Tests pass a mapping so they never consult a developer's environment.
    """
    if environment is None:
        load_dotenv()
        environment = os.environ
    raw_batch_size = environment.get("EMBEDDING_BATCH_SIZE", "32")
    try:
        batch_size = int(raw_batch_size)
    except ValueError as error:
        raise RagConfigurationError("EMBEDDING_BATCH_SIZE must be an integer.") from error
    if batch_size <= 0:
        raise RagConfigurationError("EMBEDDING_BATCH_SIZE must be positive.")
    model = _required(environment, "EMBEDDING_MODEL")
    if model != MVP_EMBEDDING_MODEL:
        raise RagConfigurationError("The MVP embedding model must be BAAI/bge-m3.")
    embedding = EmbeddingSettings(
        api_key=_required(environment, "EMBEDDING_API_KEY"),
        base_url=_validate_base_url(
            _required(environment, "EMBEDDING_BASE_URL"), name="EMBEDDING_BASE_URL"
        ),
        model=model,
        batch_size=batch_size,
    )
    tokenizer_path_value = environment.get(
        "EMBEDDING_TOKENIZER_PATH", "data/models/bge-m3/tokenizer.json"
    )
    if not tokenizer_path_value.strip():
        raise RagConfigurationError("EMBEDDING_TOKENIZER_PATH must not be empty.")
    max_chunk_tokens = _defaulted_int(
        environment, name="CHUNK_MAX_TOKENS", default=800, minimum=1, maximum=8192
    )
    overlap_tokens = _defaulted_int(
        environment,
        name="CHUNK_OVERLAP_TOKENS",
        default=100,
        minimum=0,
        maximum=max_chunk_tokens - 1,
    )
    chunking = ChunkingSettings(Path(tokenizer_path_value), max_chunk_tokens, overlap_tokens)
    chroma_path = Path(_required(environment, "CHROMA_PERSIST_DIRECTORY"))
    if not str(chroma_path):
        raise RagConfigurationError("CHROMA_PERSIST_DIRECTORY must not be empty.")
    sqlite_database_url = _required(environment, "SQLITE_DATABASE_URL")
    if not sqlite_database_url.startswith("sqlite:///"):
        raise RagConfigurationError("SQLITE_DATABASE_URL must use the sqlite:/// scheme.")
    llm = LlmSettings(
        api_key=_required(environment, "LLM_API_KEY"),
        base_url=_validate_base_url(_required(environment, "LLM_BASE_URL"), name="LLM_BASE_URL"),
        model=_required(environment, "LLM_MODEL"),
    )
    rerank = RerankSettings(
        api_key=_required(environment, "COHERE_API_KEY"),
        model=_required(environment, "COHERE_RERANK_MODEL"),
        candidate_top_k=_bounded_positive_int(
            environment, name="RERANK_CANDIDATE_TOP_K", maximum=50
        ),
    )
    invocation_log_value = environment.get("INVOCATION_LOG_DIRECTORY", "data/logs")
    if not invocation_log_value.strip():
        raise RagConfigurationError("INVOCATION_LOG_DIRECTORY must not be empty.")
    workspace_id = environment.get("WORKSPACE_ID", "default").strip()
    if not workspace_id:
        raise RagConfigurationError("WORKSPACE_ID must not be empty.")
    source_metadata_policy = environment.get("GRAPH_SOURCE_METADATA_POLICY", "KEEP").upper()
    if source_metadata_policy not in {"KEEP", "FIFO"}:
        raise RagConfigurationError("GRAPH_SOURCE_METADATA_POLICY must be KEEP or FIFO.")
    raw_related_chunk_selection = environment.get(
        "GRAPH_RELATED_CHUNK_SELECTION", "VECTOR"
    ).strip().upper()
    if raw_related_chunk_selection not in {"VECTOR", "WEIGHT"}:
        raise RagConfigurationError("GRAPH_RELATED_CHUNK_SELECTION must be VECTOR or WEIGHT.")
    related_chunk_selection: Literal["VECTOR", "WEIGHT"] = (
        "VECTOR" if raw_related_chunk_selection == "VECTOR" else "WEIGHT"
    )
    entity_context_max_tokens = _defaulted_int(
        environment,
        name="GRAPH_ENTITY_CONTEXT_MAX_TOKENS",
        default=2000,
        minimum=1,
        maximum=SERVER_MAX_INPUT_TOKENS - RESERVED_ANSWER_TOKENS - 1,
    )
    relation_context_max_tokens = _defaulted_int(
        environment,
        name="GRAPH_RELATION_CONTEXT_MAX_TOKENS",
        default=3000,
        minimum=1,
        maximum=SERVER_MAX_INPUT_TOKENS - RESERVED_ANSWER_TOKENS - 1,
    )
    if (
        entity_context_max_tokens + relation_context_max_tokens
        >= SERVER_MAX_INPUT_TOKENS - RESERVED_ANSWER_TOKENS
    ):
        raise RagConfigurationError(
            "Graph context token limits must leave room for the question and source chunks."
        )
    graph = GraphSettings(
        workspace_id=workspace_id,
        chunk_collection=environment.get("CHUNK_COLLECTION_NAME", "anyrag_chunks_graph_v1"),
        entity_collection=environment.get("ENTITY_COLLECTION_NAME", "anyrag_entities_v1"),
        relation_collection=environment.get("RELATION_COLLECTION_NAME", "anyrag_relations_v1"),
        extraction_concurrency=_defaulted_int(
            environment, name="GRAPH_EXTRACTION_CONCURRENCY", default=4, minimum=1, maximum=32
        ),
        source_metadata_limit=_defaulted_int(
            environment, name="GRAPH_SOURCE_METADATA_LIMIT", default=200, minimum=1, maximum=1000
        ),
        source_metadata_policy=source_metadata_policy,
        candidate_top_k=_defaulted_int(
            environment, name="RETRIEVAL_CANDIDATE_TOP_K", default=20, minimum=1, maximum=100
        ),
        candidate_cap=_defaulted_int(
            environment, name="RETRIEVAL_CANDIDATE_CAP", default=100, minimum=1, maximum=1000
        ),
        chunk_score_threshold=_optional_threshold(environment, "CHUNK_SCORE_THRESHOLD"),
        entity_score_threshold=_optional_threshold(environment, "ENTITY_SCORE_THRESHOLD"),
        relation_score_threshold=_optional_threshold(environment, "RELATION_SCORE_THRESHOLD"),
        aware_retrieval_enabled=_boolean(
            environment, "GRAPH_AWARE_RETRIEVAL_ENABLED", default=True
        ),
        related_chunk_selection=related_chunk_selection,
        entity_context_max_tokens=entity_context_max_tokens,
        relation_context_max_tokens=relation_context_max_tokens,
        gc_retention_hours=_defaulted_int(
            environment, name="GC_RETENTION_HOURS", default=24, minimum=24, maximum=8760
        ),
        gc_retention_versions=_defaulted_int(
            environment, name="GC_RETENTION_VERSIONS", default=2, minimum=2, maximum=100
        ),
    )
    from backend.rerankers.local_installer import (
        ALLOWED_MODEL_REPOSITORY,
        PINNED_MODEL_REVISION,
    )

    local_reranker = LocalRerankerSettings(
        enabled=_boolean(environment, "LOCAL_RERANKER_ENABLED"),
        model_path=Path(
            environment.get("LOCAL_RERANKER_MODEL_PATH", ".venv/models/bge-reranker-v2-m3")
        ),
        model_repo=environment.get("LOCAL_RERANKER_MODEL_REPO", ALLOWED_MODEL_REPOSITORY),
        pinned_revision=environment.get("LOCAL_RERANKER_PINNED_REVISION", PINNED_MODEL_REVISION),
        device=environment.get("LOCAL_RERANKER_DEVICE", "auto"),
        download_enabled=_boolean(environment, "LOCAL_RERANKER_DOWNLOAD_ENABLED"),
    )
    if local_reranker.model_repo != ALLOWED_MODEL_REPOSITORY:
        raise RagConfigurationError("LOCAL_RERANKER_MODEL_REPO is not allowlisted.")
    if local_reranker.pinned_revision != PINNED_MODEL_REVISION:
        raise RagConfigurationError(
            "LOCAL_RERANKER_PINNED_REVISION must be immutable and allowlisted."
        )
    admin_token = environment.get("ADMIN_API_TOKEN")
    return AppSettings(
        embedding=embedding,
        chunking=chunking,
        storage=StorageSettings(chroma_path, sqlite_database_url),
        llm=llm,
        rerank=rerank,
        invocation_log=InvocationLogSettings(Path(invocation_log_value)),
        graph=graph,
        local_reranker=local_reranker,
        admin=AdminSettings(admin_token if admin_token and admin_token.strip() else None),
    )


def load_embedding_settings() -> EmbeddingSettings:
    """Compatibility helper for consumers that only need embedding settings."""
    return load_settings().embedding


def load_storage_settings() -> StorageSettings:
    """Load local Chroma and SQLite locations; request paths cannot override either."""
    return load_settings().storage


def build_indexing_dependencies() -> IndexingDependencies:
    """Construct the explicit persistent-indexing graph without global LlamaIndex state."""
    from backend.chunkers.markdown_chunker import (
        ChunkPolicy,
        HuggingFaceMarkdownTokenizer,
        MarkdownChunker,
    )
    from backend.embeddings.openai_compatible import build_llamaindex_embedding
    from backend.persistence.repository import DocumentRepository
    from backend.vector_store.chroma_store import CollectionIdentity, build_chroma_store
    from backend.workflows.llamaindex_index import create_storage_context, create_vector_index

    settings = load_settings()
    tokenizer = HuggingFaceMarkdownTokenizer.from_file(
        model_id=settings.embedding.model,
        tokenizer_path=settings.chunking.tokenizer_path,
    )
    chunker = MarkdownChunker(
        tokenizer,
        ChunkPolicy(settings.chunking.max_tokens, settings.chunking.overlap_tokens),
    )
    identity = CollectionIdentity(
        embedding_model=settings.embedding.model,
        chunking_policy_version=chunker.policy_version,
    )
    vector_store = build_chroma_store(
        embedding=settings.embedding, storage=settings.storage, identity=identity
    )
    index = create_vector_index(
        storage_context=create_storage_context(vector_store=vector_store.as_llamaindex_store()),
        embed_model=build_llamaindex_embedding(settings.embedding),
    )
    return IndexingDependencies(
        settings=settings,
        identity=identity,
        chunker=chunker,
        repository=DocumentRepository(
            settings.storage.sqlite_database_url,
            workspace_id=settings.graph.workspace_id,
        ),
        vector_store=vector_store,
        index=index,
    )


def build_ingestion_service() -> "IngestionService":
    """Construct the unified prepare entry point additively.

    Wires the real ``SourceFileLoader`` / ``ParserRegistry`` /
    ``DocumentChunker`` behind ``IngestionService.prepare`` without
    rewiring the existing direct/graph publishers, which still consume the
    legacy ``MarkdownChunker`` path until items 3-5 of implement.md step 5
    migrate them onto ``PreparedSourceSnapshot``.
    """
    from backend.chunkers.document_chunker import ChunkPolicy, DocumentChunker
    from backend.chunkers.markdown_chunker import HuggingFaceMarkdownTokenizer
    from backend.loaders.source_file import SourceFileLoader
    from backend.parsers.markdown_parser import MarkdownParser
    from backend.parsers.registry import ParserRegistry
    from backend.workflows.source_ingestion import IngestionService

    settings = load_settings()
    tokenizer = HuggingFaceMarkdownTokenizer.from_file(
        model_id=settings.embedding.model,
        tokenizer_path=settings.chunking.tokenizer_path,
    )
    chunker = DocumentChunker(
        tokenizer,
        ChunkPolicy(settings.chunking.max_tokens, settings.chunking.overlap_tokens),
    )
    return IngestionService(
        loader=SourceFileLoader(workspace_id=settings.graph.workspace_id),
        registry=ParserRegistry((MarkdownParser(),)),
        chunker=chunker,
    )


def build_chat_dependencies() -> ChatDependencies:
    """Assemble LlamaIndex answer synthesis and the single-tool LangChain Agent."""
    from langchain_openai import ChatOpenAI
    from pydantic import SecretStr

    from backend.agents.rag_agent import AgentChatWorkflow, LangChainAgentRuntime
    from backend.logging import InvocationLogger, JsonInvocationLogSink

    indexing = build_indexing_dependencies()
    invocation_logger = InvocationLogger(
        JsonInvocationLogSink(indexing.settings.invocation_log.directory)
    )
    chat_model = ChatOpenAI(
        model=indexing.settings.llm.model,
        api_key=SecretStr(indexing.settings.llm.api_key),
        base_url=indexing.settings.llm.base_url,
        temperature=0,
    )
    graph = build_graph_dependencies(indexing.settings)
    answer_rag = graph.answer_rag
    return ChatDependencies(
        indexing=indexing,
        answer_rag=answer_rag,
        chat_agent=AgentChatWorkflow(
            answer_rag=answer_rag,
            runtime=LangChainAgentRuntime(
                chat_model,
                invocation_logger=invocation_logger,
                provider="openai_compatible",
                model_name=indexing.settings.llm.model,
            ),
        ),
        graph=graph,
    )


def build_graph_dependencies(settings: AppSettings) -> GraphDependencies:
    """Build the async graph/query stack from already validated settings."""
    from collections.abc import Sequence
    from uuid import uuid4

    from tiktoken import encoding_for_model, get_encoding

    from backend.core.contracts import MarkdownChunk
    from backend.embeddings.openai_compatible import build_async_embedding_client
    from backend.extractors.openai_compatible import (
        OpenAICompatibleAnswerGenerator,
        OpenAICompatibleDescriptionSummarizer,
        OpenAICompatibleGraphExtractionModel,
        OpenAICompatibleKeywordModel,
    )
    from backend.persistence.extraction_cache import SqlLlmCache
    from backend.persistence.graph_repository import AsyncGraphRepository
    from backend.loaders.markdown_source import MarkdownDocument
    from backend.rerankers.cohere import CohereRemoteReranker
    from backend.rerankers.fallback import FallbackReranker, LocalBgeReranker
    from backend.rerankers.local_installer import LocalRerankerManager, SecureLocalRerankerInstaller
    from backend.retrievers.mixed_retriever import MixedRetriever, RetrievalSettings
    from backend.vector_store.async_chroma import build_async_chroma_store
    from backend.vector_store.contracts import VectorCollectionIdentity
    from backend.workflows.context_budget import ContextBudgeter
    from backend.workflows.extraction_runtime import RetryingCachedGraphExtractor
    from backend.workflows.gc_runtime import GraphGcRunner
    from backend.workflows.graph_indexing import GraphIndexingResult, index_graph_document
    from backend.workflows.mixed_answer import MixedAnswerWorkflow
    from backend.workflows.retrieve_rag import RetrieveRagWorkflow
    from backend.health.providers import OpenAICompatibleProviderProbe
    from backend.health import HealthProbeError

    repository = AsyncGraphRepository(
        settings.storage.sqlite_database_url,
        workspace_id=settings.graph.workspace_id,
    )
    store_kwargs = {
        "persist_directory": settings.storage.chroma_persist_directory,
        "source_metadata_limit": settings.graph.source_metadata_limit,
        "source_metadata_policy": settings.graph.source_metadata_policy,
    }
    chunk_store = build_async_chroma_store(
        identity=VectorCollectionIdentity(settings.graph.chunk_collection, "chunk"),
        **store_kwargs,  # type: ignore[arg-type]
    )
    entity_store = build_async_chroma_store(
        identity=VectorCollectionIdentity(settings.graph.entity_collection, "entity"),
        **store_kwargs,  # type: ignore[arg-type]
    )
    relation_store = build_async_chroma_store(
        identity=VectorCollectionIdentity(settings.graph.relation_collection, "relation"),
        **store_kwargs,  # type: ignore[arg-type]
    )
    gc_runner = GraphGcRunner(
        repository=repository,
        stores={
            "chunk": chunk_store,
            "entity": entity_store,
            "relation": relation_store,
        },
        owner_id=uuid4().hex,
        retention_versions=settings.graph.gc_retention_versions,
    )
    llm_cache = SqlLlmCache(repository)
    extraction = RetryingCachedGraphExtractor(
        client=OpenAICompatibleGraphExtractionModel(settings.llm),
        model=settings.llm.model,
        prompt_version="graph-extraction-v1",
        schema_version="graph-schema-v1",
        cache=llm_cache,
    )
    embedding = build_async_embedding_client(settings.embedding)
    summarizer = OpenAICompatibleDescriptionSummarizer(settings.llm, cache=llm_cache)
    retriever = MixedRetriever(
        repository=repository,
        chunk_store=chunk_store,
        entity_store=entity_store,
        relation_store=relation_store,
        embedding=embedding,
        keyword_model=OpenAICompatibleKeywordModel(settings.llm, cache=llm_cache),
        settings=RetrievalSettings(
            candidate_top_k=settings.graph.candidate_top_k,
            candidate_cap=settings.graph.candidate_cap,
            chunk_score_threshold=settings.graph.chunk_score_threshold,
            entity_score_threshold=settings.graph.entity_score_threshold,
            relation_score_threshold=settings.graph.relation_score_threshold,
            graph_aware_enabled=settings.graph.aware_retrieval_enabled,
            related_chunk_selection=settings.graph.related_chunk_selection,
        ),
    )
    local = (
        LocalBgeReranker(
            model_path=settings.local_reranker.model_path,
            device=settings.local_reranker.device,
        )
        if settings.local_reranker.enabled
        else None
    )
    local_reranker_manager = LocalRerankerManager(
        SecureLocalRerankerInstaller(
            destination=settings.local_reranker.model_path,
            feature_enabled=settings.local_reranker.enabled,
            download_enabled=settings.local_reranker.download_enabled,
            configured_admin_token=settings.admin.api_token,
        )
    )
    remote = CohereRemoteReranker(
        api_key=settings.rerank.api_key,
        model=settings.rerank.model,
    )
    llm_provider_probe = OpenAICompatibleProviderProbe(
        api_key=settings.llm.api_key,
        base_url=settings.llm.base_url,
        error_code="llm_provider_unavailable",
    )

    async def embedding_health() -> None:
        try:
            await embedding.ping()
        except Exception as error:
            raise HealthProbeError(
                "embedding_provider_unavailable",
                "Embedding provider connectivity check failed.",
            ) from error

    async def reranker_health() -> None:
        try:
            await remote.ping()
        except Exception as error:
            raise HealthProbeError(
                "reranker_provider_unavailable",
                "Reranker provider connectivity check failed.",
            ) from error

    try:
        tokenizer_encoding = encoding_for_model(settings.llm.model)
    except KeyError:
        tokenizer_encoding = get_encoding("cl100k_base")

    class Tokenizer:
        def count(self, text: str) -> int:
            return len(tokenizer_encoding.encode(text))

        def truncate(self, text: str, max_tokens: int) -> str:
            return tokenizer_encoding.decode(tokenizer_encoding.encode(text)[:max_tokens])

    retrieval = RetrieveRagWorkflow(
        retriever=retriever,
        reranker=FallbackReranker(remote=remote, local=local),
        budgeter=ContextBudgeter(
            tokenizer=Tokenizer(),
            server_max_input_tokens=SERVER_MAX_INPUT_TOKENS,
            reserved_answer_tokens=RESERVED_ANSWER_TOKENS,
            entity_max_tokens=settings.graph.entity_context_max_tokens,
            relation_max_tokens=settings.graph.relation_context_max_tokens,
        ),
    )
    answer = MixedAnswerWorkflow(
        retrieval=retrieval,
        generator=OpenAICompatibleAnswerGenerator(settings.llm),
    )

    async def graph_indexer(
        document: MarkdownDocument,
        chunks: Sequence[MarkdownChunk],
        tombstone: bool,
        chunking_policy_version: str,
    ) -> GraphIndexingResult:
        return await index_graph_document(
            document=document,
            chunks=chunks,
            chunking_policy_version=chunking_policy_version,
            repository=repository,
            chunk_store=chunk_store,
            entity_store=entity_store,
            relation_store=relation_store,
            embedding=embedding,
            extractor=extraction,
            summarize=summarizer,
            owner_id=uuid4().hex,
            extraction_concurrency=settings.graph.extraction_concurrency,
            tombstone=tombstone,
        )

    return GraphDependencies(
        repository=repository,
        chunk_store=chunk_store,
        entity_store=entity_store,
        relation_store=relation_store,
        retrieve_rag=retrieval,
        answer_rag=answer,
        extractor=extraction,
        summarize=summarizer,
        index_document=graph_indexer,
        gc_runner=gc_runner,
        local_reranker=local_reranker_manager,
        embedding_health=embedding_health,
        llm_health=llm_provider_probe.check,
        reranker_health=reranker_health,
    )
