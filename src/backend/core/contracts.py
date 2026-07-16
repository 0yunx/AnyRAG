"""Small, framework-neutral values crossing the chunker → RAG boundary."""

from dataclasses import dataclass
from typing import Literal, Sequence

MVP_EMBEDDING_MODEL = "BAAI/bge-m3"
EMBEDDING_DIMENSION = 1024
CHUNKING_POLICY_VERSION = "markdown-heading-character-v1"


class RagIngestionError(ValueError):
    """Raised when a project chunk cannot safely become a LlamaIndex node."""


@dataclass(frozen=True)
class MarkdownChunk:
    """Added MVP input: one exact, non-blank Markdown slice with provenance."""

    document_id: str
    chunk_id: str
    chunk_index: int
    text: str
    source_path: str
    content_hash: str
    chunking_policy_version: str


@dataclass(frozen=True)
class QueryOptions:
    """Explicit retrieval limits shared by direct RAG and Agent callers."""

    similarity_top_k: int = 5


@dataclass(frozen=True)
class RagSource:
    """Safe provenance returned outside the LlamaIndex workflow boundary."""

    document_id: str
    chunk_id: str
    source_path: str
    score: float | None
    text: str


@dataclass(frozen=True)
class RagAnswer:
    """Grounded answer or explicit no-match outcome."""

    status: Literal["answered", "no_match"]
    answer: str
    sources: Sequence[RagSource]


class RagRetrievalError(RuntimeError):
    """Raised when a vector query cannot safely complete."""


class RagSynthesisError(RuntimeError):
    """Raised when grounded answer synthesis cannot safely complete."""


class RerankerNetworkError(RuntimeError):
    """Raised when the Cohere reranker cannot be reached over the network."""


class RerankerServiceError(RuntimeError):
    """Raised when Cohere rejects or cannot serve a reranking request."""


class RerankCandidateLimitError(ValueError):
    """Raised when the requested final count exceeds the configured candidate pool."""
