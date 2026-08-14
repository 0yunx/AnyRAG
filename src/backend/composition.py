"""
The sole runtime boundary that reads `.env` and constructs infrastructure settings.
这个模块负责读取 `.env` 文件并构建基础设施设置。
"""

import asyncio
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Mapping, cast
from urllib.parse import urlparse

from dotenv import load_dotenv

from backend.auth import AuthConfigurationError, AuthSettings, parse_auth_settings
from backend.core.contracts import (
    BGE_M3_MODEL_REVISION,
    MVP_EMBEDDING_MODEL,
    RESERVED_ANSWER_TOKENS,
    SERVER_MAX_INPUT_TOKENS,
)

if TYPE_CHECKING:
    from backend.agents.rag_agent import AgentChatWorkflow
    from backend.extractors.openai_compatible import OpenAICompatibleDescriptionSummarizer
    from backend.persistence.graph_repository import AsyncGraphRepository
    from backend.embeddings.contracts import AsyncEmbeddingRuntime
    from backend.vector_store.contracts import AsyncVectorStore
    from backend.workflows.extraction_runtime import RetryingCachedGraphExtractor
    from backend.workflows.gc_runtime import GraphGcRunner
    from backend.rerankers.local_installer import LocalRerankerManager
    from backend.workflows.document_library import SourceIndexer
    from backend.workflows.source_ingestion import IngestionService
    from backend.workflows.mixed_answer import MixedAnswerWorkflow
    from backend.workflows.rag_answer import LlamaIndexAnswerWorkflow
    from backend.workflows.retrieve_rag import RetrieveRagWorkflow


class RagConfigurationError(ValueError):
    """Raised before serving when required runtime configuration is invalid."""


@dataclass(frozen=True)
class EmbeddingSettings:
    """Embedding profile plus rollback provider values; secrets stay in composition."""

    api_key: str | None
    base_url: str | None
    model: str
    batch_size: int
    backend: Literal["local_bge_m3", "openai_compatible"] = "openai_compatible"


@dataclass(frozen=True)
class LocalEmbeddingSettings:
    model_path: Path
    model_repo: str
    pinned_revision: str
    device: Literal["cuda", "cpu"]
    use_fp16: bool
    batch_size: int
    max_concurrency: int
    queue_capacity: int
    runtime_protocol: str = "flagembedding-bge-m3-v1"


@dataclass(frozen=True)
class HybridRetrievalSettings:
    sparse_enabled: bool
    sparse_backend: Literal["bge_m3", "bm25"]
    sparse_candidate_top_k: int
    rrf_k: int
    dense_weight: float
    sparse_weight: float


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
    vector_backend: Literal["chroma", "qdrant"]
    vector_profile: Literal["v1", "v2"]
    qdrant_url: str | None
    qdrant_api_key: str | None = field(repr=False)
    qdrant_timeout_seconds: int


@dataclass(frozen=True)
class CacheSettings:
    """Optional disposable Redis cache settings."""

    enabled: bool
    redis_url: str | None = field(repr=False)
    socket_timeout_seconds: int
    parser_ttl_seconds: int
    retrieval_ttl_seconds: int
    parser_max_entry_bytes: int
    retrieval_max_entry_bytes: int
    parser_schema_version: str = "parser-cache-v1"
    retrieval_schema_version: str = "retrieval-cache-v1"


@dataclass(frozen=True)
class LlmSettings:
    """OpenAI-compatible synthesis and Agent model settings kept at composition."""

    api_key: str
    base_url: str
    model: str


@dataclass(frozen=True)
class VisionSettings:
    """Isolated vision-LLM channel for multimodal ingestion (never mixes with LLM_*)."""

    enabled: bool
    api_key: str = field(repr=False, default="")
    base_url: str = ""
    model: str = ""
    timeout_seconds: int = 60
    max_images_per_source: int = 50
    max_image_bytes: int = 4 * 1024 * 1024
    concurrency: int = 2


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
    source_metadata_policy: Literal["KEEP", "FIFO"]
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
    unified_golden_parity_passed: bool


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
    local_embedding: LocalEmbeddingSettings
    hybrid_retrieval: HybridRetrievalSettings
    chunking: ChunkingSettings
    storage: StorageSettings
    cache: CacheSettings
    llm: LlmSettings
    vision: VisionSettings
    rerank: RerankSettings
    invocation_log: InvocationLogSettings
    graph: GraphSettings
    local_reranker: LocalRerankerSettings
    admin: AdminSettings
    auth: AuthSettings
    uvicorn_workers: int


@dataclass(frozen=True)
class IndexingDependencies:
    """Unified source-preparation dependencies assembled once at startup."""

    settings: AppSettings
    chunking_policy_identity: str
    ingestion_service: "IngestionService"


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
    chunk_store: "AsyncVectorStore"
    entity_store: "AsyncVectorStore"
    relation_store: "AsyncVectorStore"
    retrieve_rag: "RetrieveRagWorkflow"
    answer_rag: "MixedAnswerWorkflow"
    extractor: "RetryingCachedGraphExtractor"
    summarize: "OpenAICompatibleDescriptionSummarizer"
    index_document: "SourceIndexer"
    gc_runner: "GraphGcRunner"
    local_reranker: "LocalRerankerManager"
    embedding_runtime: "AsyncEmbeddingRuntime | None"
    embedding_health: Callable[[], Awaitable[None]]
    llm_health: Callable[[], Awaitable[None]]
    reranker_health: Callable[[], Awaitable[None]]
    close_infrastructure: Callable[[], Awaitable[None]]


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


def _validate_service_url(
    value: str,
    *,
    name: str,
    schemes: set[str],
) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in schemes or not parsed.netloc:
        expected = " or ".join(f"{scheme}://" for scheme in sorted(schemes))
        raise RagConfigurationError(f"{name} must be an absolute {expected} URL.")
    return value


def _validate_database_url(database_url: str) -> None:
    """Accept SQLite and PostgreSQL SQLAlchemy URLs used for metadata persistence.

    SQLite remains the default local store; PostgreSQL enables multi-process
    enterprise deployments that SQLite cannot serve safely.
    """
    allowed = ("sqlite:///", "postgresql://", "postgresql+psycopg://")
    if not database_url.startswith(allowed):
        raise RagConfigurationError(
            "SQLITE_DATABASE_URL must use the sqlite:///, postgresql://, or "
            "postgresql+psycopg:// scheme."
        )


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


def _defaulted_float(
    environment: Mapping[str, str], *, name: str, default: float, minimum: float, maximum: float
) -> float:
    raw = environment.get(name, str(default))
    try:
        value = float(raw)
    except ValueError as error:
        raise RagConfigurationError(f"{name} must be a number.") from error
    if not minimum <= value <= maximum:
        raise RagConfigurationError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _local_model_path(value: str) -> Path:
    if not value.strip():
        raise RagConfigurationError("LOCAL_EMBEDDING_MODEL_PATH must not be empty.")
    project_root = Path(__file__).resolve().parents[2]
    venv_root = (project_root / ".venv").resolve()
    candidate = Path(value)
    resolved = (candidate if candidate.is_absolute() else project_root / candidate).resolve()
    if resolved == venv_root or venv_root not in resolved.parents:
        raise RagConfigurationError("LOCAL_EMBEDDING_MODEL_PATH must be below project .venv.")
    return candidate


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
    raw_embedding_backend = (
        environment.get("EMBEDDING_BACKEND", "openai_compatible").strip().casefold()
    )
    if raw_embedding_backend not in {"local_bge_m3", "openai_compatible"}:
        raise RagConfigurationError("EMBEDDING_BACKEND must be local_bge_m3 or openai_compatible.")
    embedding_backend: Literal["local_bge_m3", "openai_compatible"] = (
        "local_bge_m3" if raw_embedding_backend == "local_bge_m3" else "openai_compatible"
    )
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
    raw_embedding_api_key = environment.get("EMBEDDING_API_KEY", "").strip()
    raw_embedding_base_url = environment.get("EMBEDDING_BASE_URL", "").strip()
    embedding_base_url: str | None
    if embedding_backend == "openai_compatible":
        if not raw_embedding_api_key:
            raise RagConfigurationError("Missing required configuration: EMBEDDING_API_KEY.")
        if not raw_embedding_base_url:
            raise RagConfigurationError("Missing required configuration: EMBEDDING_BASE_URL.")
        embedding_base_url = _validate_base_url(raw_embedding_base_url, name="EMBEDDING_BASE_URL")
    else:
        embedding_base_url = (
            _validate_base_url(raw_embedding_base_url, name="EMBEDDING_BASE_URL")
            if raw_embedding_base_url
            else None
        )
    embedding = EmbeddingSettings(
        api_key=raw_embedding_api_key or None,
        base_url=embedding_base_url,
        model=model,
        batch_size=batch_size,
        backend=embedding_backend,
    )
    raw_local_device = environment.get("LOCAL_EMBEDDING_DEVICE", "cuda").strip().casefold()
    if raw_local_device not in {"cuda", "cpu"}:
        raise RagConfigurationError("LOCAL_EMBEDDING_DEVICE must be cuda or cpu.")
    local_device: Literal["cuda", "cpu"] = "cuda" if raw_local_device == "cuda" else "cpu"
    local_embedding = LocalEmbeddingSettings(
        model_path=_local_model_path(
            environment.get("LOCAL_EMBEDDING_MODEL_PATH", ".venv/models/bge-m3")
        ),
        model_repo=environment.get("LOCAL_EMBEDDING_MODEL_REPO", MVP_EMBEDDING_MODEL).strip(),
        pinned_revision=environment.get(
            "LOCAL_EMBEDDING_PINNED_REVISION", BGE_M3_MODEL_REVISION
        ).strip(),
        device=local_device,
        use_fp16=_boolean(environment, "LOCAL_EMBEDDING_USE_FP16", default=True),
        batch_size=_defaulted_int(
            environment,
            name="LOCAL_EMBEDDING_BATCH_SIZE",
            default=8,
            minimum=1,
            maximum=64,
        ),
        max_concurrency=_defaulted_int(
            environment,
            name="LOCAL_EMBEDDING_MAX_CONCURRENCY",
            default=1,
            minimum=1,
            maximum=8,
        ),
        queue_capacity=_defaulted_int(
            environment,
            name="LOCAL_EMBEDDING_QUEUE_CAPACITY",
            default=8,
            minimum=1,
            maximum=256,
        ),
    )
    if local_embedding.model_repo != MVP_EMBEDDING_MODEL:
        raise RagConfigurationError("LOCAL_EMBEDDING_MODEL_REPO is not allowlisted.")
    if local_embedding.pinned_revision != BGE_M3_MODEL_REVISION:
        raise RagConfigurationError(
            "LOCAL_EMBEDDING_PINNED_REVISION must be immutable and allowlisted."
        )
    if local_embedding.device == "cpu" and local_embedding.use_fp16:
        raise RagConfigurationError("LOCAL_EMBEDDING_USE_FP16 must be false on cpu.")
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
    _validate_database_url(sqlite_database_url)
    raw_vector_backend = environment.get("VECTOR_STORE_BACKEND", "chroma").strip().casefold()
    if raw_vector_backend not in {"chroma", "qdrant"}:
        raise RagConfigurationError("VECTOR_STORE_BACKEND must be chroma or qdrant.")
    vector_backend: Literal["chroma", "qdrant"] = (
        "qdrant" if raw_vector_backend == "qdrant" else "chroma"
    )
    raw_vector_profile = environment.get("VECTOR_COLLECTION_PROFILE", "v1").strip().casefold()
    if raw_vector_profile not in {"v1", "v2"}:
        raise RagConfigurationError("VECTOR_COLLECTION_PROFILE must be v1 or v2.")
    vector_profile: Literal["v1", "v2"] = "v2" if raw_vector_profile == "v2" else "v1"
    raw_qdrant_url = environment.get("QDRANT_URL", "").strip()
    qdrant_url = (
        _validate_service_url(
            raw_qdrant_url,
            name="QDRANT_URL",
            schemes={"http", "https"},
        )
        if raw_qdrant_url
        else None
    )
    if vector_backend == "qdrant" and qdrant_url is None:
        raise RagConfigurationError("QDRANT_URL is required when Qdrant is selected.")
    raw_qdrant_api_key = environment.get("QDRANT_API_KEY", "").strip()
    storage = StorageSettings(
        chroma_persist_directory=chroma_path,
        sqlite_database_url=sqlite_database_url,
        vector_backend=vector_backend,
        vector_profile=vector_profile,
        qdrant_url=qdrant_url,
        qdrant_api_key=raw_qdrant_api_key or None,
        qdrant_timeout_seconds=_defaulted_int(
            environment,
            name="QDRANT_TIMEOUT_SECONDS",
            default=10,
            minimum=1,
            maximum=300,
        ),
    )
    raw_sparse_backend = environment.get("HYBRID_SPARSE_BACKEND", "bge_m3").strip().casefold()
    if raw_sparse_backend not in {"bge_m3", "bm25"}:
        raise RagConfigurationError("HYBRID_SPARSE_BACKEND must be bge_m3 or bm25.")
    sparse_backend = cast(Literal["bge_m3", "bm25"], raw_sparse_backend)

    hybrid_retrieval = HybridRetrievalSettings(
        sparse_enabled=_boolean(environment, "HYBRID_SPARSE_ENABLED"),
        sparse_backend=sparse_backend,
        sparse_candidate_top_k=_defaulted_int(
            environment,
            name="HYBRID_SPARSE_CANDIDATE_TOP_K",
            default=20,
            minimum=1,
            maximum=1000,
        ),
        rrf_k=_defaulted_int(
            environment, name="HYBRID_RRF_K", default=60, minimum=1, maximum=10000
        ),
        dense_weight=_defaulted_float(
            environment,
            name="HYBRID_DENSE_WEIGHT",
            default=1.0,
            minimum=0.000001,
            maximum=100.0,
        ),
        sparse_weight=_defaulted_float(
            environment,
            name="HYBRID_SPARSE_WEIGHT",
            default=1.0,
            minimum=0.000001,
            maximum=100.0,
        ),
    )
    if embedding_backend == "local_bge_m3":
        if vector_backend != "qdrant" or vector_profile != "v2":
            raise RagConfigurationError("local_bge_m3 requires the Qdrant v2 vector profile.")
    elif vector_profile != "v1":
        raise RagConfigurationError("openai_compatible requires the v1 vector profile.")
    if (
        hybrid_retrieval.sparse_enabled
        and hybrid_retrieval.sparse_backend == "bge_m3"
        and embedding_backend != "local_bge_m3"
    ):
        raise RagConfigurationError("Learned sparse retrieval requires local_bge_m3.")
    cache_enabled = _boolean(environment, "REDIS_CACHE_ENABLED")
    raw_redis_url = environment.get("REDIS_URL", "").strip()
    redis_url = (
        _validate_service_url(
            raw_redis_url,
            name="REDIS_URL",
            schemes={"redis", "rediss"},
        )
        if raw_redis_url
        else None
    )
    if cache_enabled and redis_url is None:
        raise RagConfigurationError("REDIS_URL is required when Redis caching is enabled.")
    cache = CacheSettings(
        enabled=cache_enabled,
        redis_url=redis_url,
        socket_timeout_seconds=_defaulted_int(
            environment,
            name="REDIS_SOCKET_TIMEOUT_SECONDS",
            default=2,
            minimum=1,
            maximum=30,
        ),
        parser_ttl_seconds=_defaulted_int(
            environment,
            name="REDIS_PARSER_TTL_SECONDS",
            default=604800,
            minimum=60,
            maximum=2592000,
        ),
        retrieval_ttl_seconds=_defaulted_int(
            environment,
            name="REDIS_RETRIEVAL_TTL_SECONDS",
            default=300,
            minimum=1,
            maximum=86400,
        ),
        parser_max_entry_bytes=_defaulted_int(
            environment,
            name="REDIS_PARSER_MAX_ENTRY_BYTES",
            default=8388608,
            minimum=1024,
            maximum=67108864,
        ),
        retrieval_max_entry_bytes=_defaulted_int(
            environment,
            name="REDIS_RETRIEVAL_MAX_ENTRY_BYTES",
            default=2097152,
            minimum=1024,
            maximum=16777216,
        ),
    )
    llm = LlmSettings(
        api_key=_required(environment, "LLM_API_KEY"),
        base_url=_validate_base_url(_required(environment, "LLM_BASE_URL"), name="LLM_BASE_URL"),
        model=_required(environment, "LLM_MODEL"),
    )
    vision_enabled = _boolean(environment, "VISION_ENABLED")
    if vision_enabled:
        vision = VisionSettings(
            enabled=True,
            api_key=_required(environment, "VISION_API_KEY"),
            base_url=_validate_base_url(
                _required(environment, "VISION_BASE_URL"), name="VISION_BASE_URL"
            ),
            model=_required(environment, "VISION_MODEL"),
            timeout_seconds=_defaulted_int(
                environment,
                name="VISION_TIMEOUT_SECONDS",
                default=60,
                minimum=1,
                maximum=600,
            ),
            max_images_per_source=_defaulted_int(
                environment,
                name="VISION_MAX_IMAGES_PER_SOURCE",
                default=50,
                minimum=1,
                maximum=5000,
            ),
            max_image_bytes=_defaulted_int(
                environment,
                name="VISION_MAX_IMAGE_BYTES",
                default=4 * 1024 * 1024,
                minimum=64 * 1024,
                maximum=32 * 1024 * 1024,
            ),
            concurrency=_defaulted_int(
                environment,
                name="VISION_CONCURRENCY",
                default=2,
                minimum=1,
                maximum=16,
            ),
        )
    else:
        vision = VisionSettings(enabled=False)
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
    raw_source_metadata_policy = environment.get("GRAPH_SOURCE_METADATA_POLICY", "KEEP").upper()
    if raw_source_metadata_policy not in {"KEEP", "FIFO"}:
        raise RagConfigurationError("GRAPH_SOURCE_METADATA_POLICY must be KEEP or FIFO.")
    source_metadata_policy: Literal["KEEP", "FIFO"] = (
        "FIFO" if raw_source_metadata_policy == "FIFO" else "KEEP"
    )
    raw_related_chunk_selection = (
        environment.get("GRAPH_RELATED_CHUNK_SELECTION", "VECTOR").strip().upper()
    )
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
    default_chunk_collection = (
        "anyrag_chunks_graph_v2" if vector_profile == "v2" else "anyrag_chunks_graph_v1"
    )
    default_entity_collection = (
        "anyrag_entities_v2" if vector_profile == "v2" else "anyrag_entities_v1"
    )
    default_relation_collection = (
        "anyrag_relations_v2" if vector_profile == "v2" else "anyrag_relations_v1"
    )
    graph = GraphSettings(
        workspace_id=workspace_id,
        chunk_collection=environment.get("CHUNK_COLLECTION_NAME", default_chunk_collection),
        entity_collection=environment.get("ENTITY_COLLECTION_NAME", default_entity_collection),
        relation_collection=environment.get(
            "RELATION_COLLECTION_NAME", default_relation_collection
        ),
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
        unified_golden_parity_passed=_boolean(
            environment,
            "UNIFIED_GOLDEN_PARITY_PASSED",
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
    uvicorn_workers = _defaulted_int(
        environment, name="UVICORN_WORKERS", default=1, minimum=1, maximum=1
    )
    try:
        auth = parse_auth_settings(
            auth_accounts=environment.get("AUTH_ACCOUNTS", ""),
            token_secret=environment.get("TOKEN_SECRET"),
            default_account=environment.get("AUTH_DEFAULT_ACCOUNT"),
            whitelist_paths=environment.get("WHITELIST_PATHS", ""),
        )
    except AuthConfigurationError as error:
        raise RagConfigurationError(str(error)) from error
    return AppSettings(
        embedding=embedding,
        local_embedding=local_embedding,
        hybrid_retrieval=hybrid_retrieval,
        chunking=chunking,
        storage=storage,
        cache=cache,
        llm=llm,
        vision=vision,
        rerank=rerank,
        invocation_log=InvocationLogSettings(Path(invocation_log_value)),
        graph=graph,
        local_reranker=local_reranker,
        admin=AdminSettings(admin_token if admin_token and admin_token.strip() else None),
        auth=auth,
        uvicorn_workers=uvicorn_workers,
    )


def load_embedding_settings() -> EmbeddingSettings:
    """Compatibility helper for consumers that only need embedding settings."""
    return load_settings().embedding


def load_storage_settings() -> StorageSettings:
    """Load local Chroma and SQLite locations; request paths cannot override either."""
    return load_settings().storage


def settings_for_workspace(settings: AppSettings, workspace_id: str) -> AppSettings:
    """Derive one immutable workspace graph without rereading deployment settings."""
    if not workspace_id:
        raise RagConfigurationError("Workspace ID must not be empty.")
    log_directory = settings.invocation_log.directory
    if workspace_id != settings.graph.workspace_id:
        log_directory = log_directory / sha256(workspace_id.encode("utf-8")).hexdigest()[:16]
    return replace(
        settings,
        graph=replace(settings.graph, workspace_id=workspace_id),
        invocation_log=replace(settings.invocation_log, directory=log_directory),
    )


def build_indexing_dependencies(settings: AppSettings | None = None) -> IndexingDependencies:
    """Construct the format-neutral prepare path used by source publication."""
    from backend.chunkers.document_chunker import (
        ChunkPolicy,
        DocumentChunker,
        HuggingFaceMarkdownTokenizer,
    )
    from backend.loaders import markdown_source
    from backend.loaders.source_file import SourceFileLoader
    from backend.parsers.csv_parser import CsvParser
    from backend.parsers.docx_parser import DocxParser
    from backend.parsers.markdown_parser import MarkdownParser
    from backend.parsers.pdf_parser import PdfParser
    from backend.parsers.registry import ParserRegistry
    from backend.parsers.txt_parser import TxtParser
    from backend.parsers.xlsx_parser import XlsxParser
    from backend.workflows.source_ingestion import IngestionService

    settings = settings or load_settings()
    tokenizer = HuggingFaceMarkdownTokenizer.from_file(
        model_id=settings.embedding.model,
        tokenizer_path=settings.chunking.tokenizer_path,
    )
    policy = ChunkPolicy(settings.chunking.max_tokens, settings.chunking.overlap_tokens)
    document_chunker = DocumentChunker(tokenizer, policy)
    document_root = markdown_source.MVP_DOCUMENT_DIRECTORY
    if settings.graph.workspace_id != "default":
        document_root = (
            document_root / sha256(settings.graph.workspace_id.encode("utf-8")).hexdigest()[:16]
        )
    vision_describer = None
    if settings.vision.enabled:
        from backend.vision import openai_compatible as vision_openai

        vision_describer = vision_openai.OpenAICompatibleVisionDescriber(settings.vision)
    vision_suffix = f"-vision-{settings.vision.model}" if vision_describer is not None else ""
    parser_cache = None
    if settings.cache.enabled:
        from backend.cache.parser_cache import ParserResultCache
        from backend.cache.redis_backend import build_sync_redis_cache

        if settings.cache.redis_url is None:
            raise RagConfigurationError("REDIS_URL is required when Redis caching is enabled.")
        parser_cache = ParserResultCache(
            backend=build_sync_redis_cache(
                url=settings.cache.redis_url,
                socket_timeout_seconds=settings.cache.socket_timeout_seconds,
            ),
            schema_version=settings.cache.parser_schema_version,
            ttl_seconds=settings.cache.parser_ttl_seconds,
            max_entry_bytes=settings.cache.parser_max_entry_bytes,
        )
    ingestion_service = IngestionService(
        loader=SourceFileLoader(
            workspace_id=settings.graph.workspace_id,
            root=document_root,
        ),
        registry=ParserRegistry(
            (
                MarkdownParser(),
                TxtParser(),
                PdfParser(
                    image_describer=vision_describer,
                    vision_budget=settings.vision.max_images_per_source,
                    vision_max_image_bytes=settings.vision.max_image_bytes,
                    vision_concurrency=settings.vision.concurrency,
                    parser_version=PdfParser().parser_version + vision_suffix,
                ),
                CsvParser(),
                XlsxParser(),
                DocxParser(
                    image_describer=vision_describer,
                    vision_budget=settings.vision.max_images_per_source,
                    parser_version=DocxParser().parser_version + vision_suffix,
                ),
            )
        ),
        chunker=document_chunker,
        parser_cache=parser_cache,
    )
    return IndexingDependencies(
        settings=settings,
        chunking_policy_identity=document_chunker.policy_version,
        ingestion_service=ingestion_service,
    )


def build_ingestion_service() -> "IngestionService":
    """Construct the single unified source-preparation entry point."""
    return build_indexing_dependencies().ingestion_service


def build_chat_dependencies(
    settings: AppSettings | None = None,
    *,
    embedding_runtime: "AsyncEmbeddingRuntime | None" = None,
) -> ChatDependencies:
    """Assemble LlamaIndex answer synthesis and the single-tool LangChain Agent."""
    from langchain_openai import ChatOpenAI
    from pydantic import SecretStr

    from backend.agents.rag_agent import AgentChatWorkflow, LangChainAgentRuntime
    from backend.loging import InvocationLogger, JsonInvocationLogSink

    indexing = build_indexing_dependencies(settings)
    invocation_logger = InvocationLogger(
        JsonInvocationLogSink(indexing.settings.invocation_log.directory)
    )
    chat_model = ChatOpenAI(
        model=indexing.settings.llm.model,
        api_key=SecretStr(indexing.settings.llm.api_key),
        base_url=indexing.settings.llm.base_url,
        temperature=0,
    )
    graph = build_graph_dependencies(indexing.settings, embedding_runtime=embedding_runtime)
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


def build_graph_dependencies(
    settings: AppSettings,
    *,
    embedding_runtime: "AsyncEmbeddingRuntime | None" = None,
) -> GraphDependencies:
    """Build the async graph/query stack from already validated settings."""
    from uuid import uuid4

    from tiktoken import encoding_for_model, get_encoding

    from backend.core.documents import PreparedSourceSnapshot
    from backend.embeddings.contracts import AsyncDenseEmbeddingClient
    from backend.embeddings.local_bge_m3.runtime import DenseEmbeddingClient
    from backend.embeddings.openai_compatible import build_async_embedding_client
    from backend.extractors.openai_compatible import (
        OpenAICompatibleAnswerGenerator,
        OpenAICompatibleDescriptionSummarizer,
        OpenAICompatibleGraphExtractionModel,
        OpenAICompatibleKeywordModel,
    )
    from backend.persistence.extraction_cache import SqlLlmCache
    from backend.persistence.graph_repository import AsyncGraphRepository
    from backend.rerankers.cohere import CohereRemoteReranker
    from backend.rerankers.fallback import FallbackReranker, LocalBgeReranker
    from backend.rerankers.local_installer import LocalRerankerManager, SecureLocalRerankerInstaller
    from backend.retrievers.mixed_retriever import MixedRetriever, RetrievalSettings
    from backend.retrievers.bm25_scorer import AsyncBm25Scorer
    from backend.vector_store.contracts import AsyncVectorStore, VectorCollectionIdentity
    from backend.workflows.context_budget import ContextBudgeter
    from backend.workflows.extraction_runtime import RetryingCachedGraphExtractor
    from backend.workflows.gc_runtime import GraphGcRunner
    from backend.workflows.graph_indexing import (
        GraphIndexingResult,
        index_prepared_source,
    )
    from backend.workflows.mixed_answer import MixedAnswerWorkflow
    from backend.workflows.retrieve_rag import RetrieveRagWorkflow
    from backend.health.providers import OpenAICompatibleProviderProbe
    from backend.health import HealthProbeError

    repository = AsyncGraphRepository(
        settings.storage.sqlite_database_url,
        workspace_id=settings.graph.workspace_id,
    )
    if settings.storage.vector_profile == "v2":
        identity_options: dict[str, object] = {
            "schema_version": "source-vector-v2",
            "embedding_protocol": settings.local_embedding.runtime_protocol,
            "embedding_revision": settings.local_embedding.pinned_revision,
            "dense_normalized": True,
        }
        identities = (
            VectorCollectionIdentity(
                settings.graph.chunk_collection,
                "chunk",
                vector_profile="named-dense-sparse-v2",
                sparse_protocol="bge-m3-lexical-weights-v1",
                **identity_options,  # type: ignore[arg-type]
            ),
            VectorCollectionIdentity(
                settings.graph.entity_collection,
                "entity",
                vector_profile="named-dense-v2",
                **identity_options,  # type: ignore[arg-type]
            ),
            VectorCollectionIdentity(
                settings.graph.relation_collection,
                "relation",
                vector_profile="named-dense-v2",
                **identity_options,  # type: ignore[arg-type]
            ),
        )
    else:
        identities = (
            VectorCollectionIdentity(
                settings.graph.chunk_collection,
                "chunk",
                schema_version="source-vector-v1",
            ),
            VectorCollectionIdentity(
                settings.graph.entity_collection,
                "entity",
                schema_version="source-vector-v1",
            ),
            VectorCollectionIdentity(
                settings.graph.relation_collection,
                "relation",
                schema_version="source-vector-v1",
            ),
        )
    infrastructure_closers: list[Callable[[], Awaitable[None]]] = []
    stores: tuple[AsyncVectorStore, AsyncVectorStore, AsyncVectorStore]
    if settings.storage.vector_backend == "qdrant":
        from qdrant_client import QdrantClient

        from backend.vector_store.qdrant_store import build_qdrant_store

        if settings.storage.qdrant_url is None:
            raise RagConfigurationError("QDRANT_URL is required when Qdrant is selected.")
        qdrant_client = QdrantClient(
            url=settings.storage.qdrant_url,
            api_key=settings.storage.qdrant_api_key,
            timeout=settings.storage.qdrant_timeout_seconds,
            check_compatibility=True,
        )

        def build_qdrant(identity: VectorCollectionIdentity) -> AsyncVectorStore:
            return build_qdrant_store(
                identity=identity,
                client=qdrant_client,
                timeout_seconds=settings.storage.qdrant_timeout_seconds,
                source_metadata_limit=settings.graph.source_metadata_limit,
                source_metadata_policy=settings.graph.source_metadata_policy,
            )

        stores = (
            build_qdrant(identities[0]),
            build_qdrant(identities[1]),
            build_qdrant(identities[2]),
        )

        async def close_qdrant() -> None:
            await asyncio.to_thread(qdrant_client.close)

        infrastructure_closers.append(close_qdrant)
    else:
        from backend.vector_store.async_chroma import build_async_chroma_store

        def build_chroma(identity: VectorCollectionIdentity) -> AsyncVectorStore:
            return build_async_chroma_store(
                persist_directory=settings.storage.chroma_persist_directory,
                identity=identity,
                source_metadata_limit=settings.graph.source_metadata_limit,
                source_metadata_policy=settings.graph.source_metadata_policy,
            )

        stores = (
            build_chroma(identities[0]),
            build_chroma(identities[1]),
            build_chroma(identities[2]),
        )
    chunk_store, entity_store, relation_store = stores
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
    embedding: AsyncDenseEmbeddingClient
    if settings.embedding.backend == "local_bge_m3":
        if embedding_runtime is None:
            raise RagConfigurationError("The local BGE-M3 runtime is required by this profile.")
        embedding = DenseEmbeddingClient(embedding_runtime)
    else:
        embedding = build_async_embedding_client(settings.embedding)
    summarizer = OpenAICompatibleDescriptionSummarizer(settings.llm, cache=llm_cache)
    retrieval_cache = None
    if settings.cache.enabled:
        from backend.cache.redis_backend import build_async_redis_cache
        from backend.cache.retrieval_cache import RetrievalResultCache

        if settings.cache.redis_url is None:
            raise RagConfigurationError("REDIS_URL is required when Redis caching is enabled.")
        retrieval_cache = RetrievalResultCache(
            backend=build_async_redis_cache(
                url=settings.cache.redis_url,
                socket_timeout_seconds=settings.cache.socket_timeout_seconds,
            ),
            schema_version=settings.cache.retrieval_schema_version,
            ttl_seconds=settings.cache.retrieval_ttl_seconds,
            max_entry_bytes=settings.cache.retrieval_max_entry_bytes,
        )
        infrastructure_closers.append(retrieval_cache.close)
    retriever = MixedRetriever(
        repository=repository,
        chunk_store=chunk_store,
        entity_store=entity_store,
        relation_store=relation_store,
        embedding=embedding,
        keyword_model=OpenAICompatibleKeywordModel(settings.llm, cache=llm_cache),
        embedding_runtime=embedding_runtime,
        bm25_scorer=(
            AsyncBm25Scorer(repository)
            if settings.hybrid_retrieval.sparse_enabled
            and settings.hybrid_retrieval.sparse_backend == "bm25"
            else None
        ),
        settings=RetrievalSettings(
            candidate_top_k=settings.graph.candidate_top_k,
            candidate_cap=settings.graph.candidate_cap,
            chunk_score_threshold=settings.graph.chunk_score_threshold,
            entity_score_threshold=settings.graph.entity_score_threshold,
            relation_score_threshold=settings.graph.relation_score_threshold,
            graph_aware_enabled=settings.graph.aware_retrieval_enabled,
            related_chunk_selection=settings.graph.related_chunk_selection,
            sparse_enabled=settings.hybrid_retrieval.sparse_enabled,
            sparse_backend=settings.hybrid_retrieval.sparse_backend,
            sparse_candidate_top_k=settings.hybrid_retrieval.sparse_candidate_top_k,
            rrf_k=settings.hybrid_retrieval.rrf_k,
            dense_weight=settings.hybrid_retrieval.dense_weight,
            sparse_weight=settings.hybrid_retrieval.sparse_weight,
        ),
        cache=retrieval_cache,
        embedding_model=(
            embedding_runtime.identity.cache_key
            if embedding_runtime is not None
            else settings.embedding.model
        ),
        keyword_model_name=settings.llm.model,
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

    async def source_indexer(
        snapshot: PreparedSourceSnapshot, tombstone: bool
    ) -> tuple[GraphIndexingResult, ...]:
        return await index_prepared_source(
            snapshot=snapshot,
            repository=repository,
            chunk_store=chunk_store,
            entity_store=entity_store,
            relation_store=relation_store,
            embedding=embedding,
            embedding_runtime=embedding_runtime,
            extractor=extraction,
            summarize=summarizer,
            owner_id=uuid4().hex,
            extraction_concurrency=settings.graph.extraction_concurrency,
            tombstone=tombstone,
        )

    async def close_infrastructure() -> None:
        for close in reversed(infrastructure_closers):
            await close()

    return GraphDependencies(
        repository=repository,
        chunk_store=chunk_store,
        entity_store=entity_store,
        relation_store=relation_store,
        retrieve_rag=retrieval,
        answer_rag=answer,
        extractor=extraction,
        summarize=summarizer,
        index_document=source_indexer,
        gc_runner=gc_runner,
        local_reranker=local_reranker_manager,
        embedding_runtime=embedding_runtime,
        embedding_health=embedding_health,
        llm_health=llm_provider_probe.check,
        reranker_health=reranker_health,
        close_infrastructure=close_infrastructure,
    )
