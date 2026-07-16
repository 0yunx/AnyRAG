"""
The sole runtime boundary that reads `.env` and constructs infrastructure settings.
这个模块负责读取 `.env` 文件并构建基础设施设置。
"""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Mapping
from urllib.parse import urlparse

from dotenv import load_dotenv

from backend.core.contracts import MVP_EMBEDDING_MODEL

if TYPE_CHECKING:
    from llama_index.core import VectorStoreIndex

    from backend.agents.rag_agent import AgentChatWorkflow
    from backend.persistence.repository import DocumentRepository
    from backend.vector_store.chroma_store import ChromaDocumentStore, CollectionIdentity
    from backend.workflows.rag_answer import LlamaIndexAnswerWorkflow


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
class AppSettings:
    """Validated settings passed from composition into infrastructure factories."""

    embedding: EmbeddingSettings
    storage: StorageSettings
    llm: LlmSettings
    rerank: RerankSettings
    invocation_log: InvocationLogSettings


@dataclass(frozen=True)
class IndexingDependencies:
    """Concrete infrastructure assembled once at the composition boundary."""

    settings: AppSettings
    identity: "CollectionIdentity"
    repository: "DocumentRepository"
    vector_store: "ChromaDocumentStore"
    index: "VectorStoreIndex"


@dataclass(frozen=True)
class ChatDependencies:
    """Complete stateless RAG and Agent workflow graph for API construction."""

    indexing: IndexingDependencies
    answer_rag: "LlamaIndexAnswerWorkflow"
    chat_agent: "AgentChatWorkflow"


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
        base_url=_validate_base_url(_required(environment, "EMBEDDING_BASE_URL"), name="EMBEDDING_BASE_URL"),
        model=model,
        batch_size=batch_size,
    )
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
    return AppSettings(
        embedding=embedding,
        storage=StorageSettings(chroma_path, sqlite_database_url),
        llm=llm,
        rerank=rerank,
        invocation_log=InvocationLogSettings(Path(invocation_log_value)),
    )


def load_embedding_settings() -> EmbeddingSettings:
    """Compatibility helper for consumers that only need embedding settings."""
    return load_settings().embedding


def load_storage_settings() -> StorageSettings:
    """Load local Chroma and SQLite locations; request paths cannot override either."""
    return load_settings().storage


def build_indexing_dependencies() -> IndexingDependencies:
    """Construct the explicit persistent-indexing graph without global LlamaIndex state."""
    from backend.embeddings.openai_compatible import build_llamaindex_embedding
    from backend.persistence.repository import DocumentRepository
    from backend.vector_store.chroma_store import CollectionIdentity, build_chroma_store
    from backend.workflows.llamaindex_index import create_storage_context, create_vector_index

    settings = load_settings()
    identity = CollectionIdentity(embedding_model=settings.embedding.model)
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
        repository=DocumentRepository(settings.storage.sqlite_database_url),
        vector_store=vector_store,
        index=index,
    )


def build_chat_dependencies() -> ChatDependencies:
    """Assemble LlamaIndex answer synthesis and the single-tool LangChain Agent."""
    from langchain_openai import ChatOpenAI
    from llama_index.llms.openai import OpenAI
    from llama_index.postprocessor.cohere_rerank import CohereRerank
    from pydantic import SecretStr

    from backend.agents.rag_agent import AgentChatWorkflow, LangChainAgentRuntime
    from backend.logging import InvocationLogger, JsonInvocationLogSink
    from backend.workflows.rag_answer import LlamaIndexAnswerWorkflow

    indexing = build_indexing_dependencies()
    invocation_logger = InvocationLogger(
        JsonInvocationLogSink(indexing.settings.invocation_log.directory)
    )
    llm = OpenAI(
        model=indexing.settings.llm.model,
        api_key=indexing.settings.llm.api_key,
        api_base=indexing.settings.llm.base_url,
    )

    def create_reranker(top_n: int) -> CohereRerank:
        return CohereRerank(
            top_n=top_n,
            model=indexing.settings.rerank.model,
            api_key=indexing.settings.rerank.api_key,
            max_retries=1,
        )

    answer_rag = LlamaIndexAnswerWorkflow(
        index=indexing.index,
        llm=llm,
        reranker_factory=create_reranker,
        rerank_candidate_top_k=indexing.settings.rerank.candidate_top_k,
        invocation_logger=invocation_logger,
        provider="openai_compatible",
        model=indexing.settings.llm.model,
    )
    chat_model = ChatOpenAI(
        model=indexing.settings.llm.model,
        api_key=SecretStr(indexing.settings.llm.api_key),
        base_url=indexing.settings.llm.base_url,
        temperature=0,
    )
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
    )
