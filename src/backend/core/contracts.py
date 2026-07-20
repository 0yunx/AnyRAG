"""Small, framework-neutral values crossing the chunker → RAG boundary."""

from dataclasses import dataclass
from hashlib import sha256
from typing import Literal, Mapping, Sequence

MVP_EMBEDDING_MODEL = "BAAI/bge-m3"
EMBEDDING_DIMENSION = 1024
CHUNKING_POLICY_VERSION = "markdown-clean-bge-v2"


@dataclass(frozen=True)
class CollectionIdentity:
    """Compatibility identity for the existing direct-chunk collection."""

    embedding_protocol: str = "openai-compatible-v1"
    embedding_model: str = MVP_EMBEDDING_MODEL
    embedding_dimension: int = EMBEDDING_DIMENSION
    chunking_policy_version: str = CHUNKING_POLICY_VERSION

    @property
    def name(self) -> str:
        """Use a fresh physical collection whenever compatibility changes."""
        compatibility_key = "\0".join(
            (
                self.embedding_protocol,
                self.embedding_model,
                str(self.embedding_dimension),
                self.chunking_policy_version,
            )
        )
        identity_digest = sha256(compatibility_key.encode("utf-8")).hexdigest()[:16]
        return f"anyrag_markdown_bge_m3_{identity_digest}"

    def metadata(self) -> dict[str, str | int]:
        return {
            "embedding_protocol": self.embedding_protocol,
            "embedding_model": self.embedding_model,
            "embedding_dimension": self.embedding_dimension,
            "chunking_policy_version": self.chunking_policy_version,
        }


class RagIngestionError(ValueError):
    """Raised when a project chunk cannot safely become a LlamaIndex node."""


@dataclass(frozen=True)
class MarkdownChunk:
    """One cleaned, model-tokenized Markdown slice with raw-source provenance."""

    document_id: str
    chunk_id: str
    chunk_index: int
    text: str
    source_path: str
    content_hash: str
    chunking_policy_version: str
    token_count: int
    heading_path: tuple[str, ...]
    start_offset: int
    end_offset: int


@dataclass(frozen=True)
class QueryOptions:
    """Explicit retrieval limits shared by direct RAG and Agent callers."""

    similarity_top_k: int = 5
    retrieval_mode: Literal["direct", "entity", "relation", "mix"] = "mix"


@dataclass(frozen=True)
class GraphMatchReport:
    route: Literal["entity", "relation"]
    kind: Literal["entity", "relation"]
    logical_id: str
    origin: Literal["vector", "expanded"]
    expanded_from: str | None = None
    vector_score: float | None = None


@dataclass(frozen=True)
class GraphEntityContext:
    entity_id: str
    display_name: str
    entity_type: str | None
    description: str
    degree: int
    origin: Literal["vector", "expanded"]
    expanded_from: tuple[str, ...] = ()
    vector_score: float | None = None


@dataclass(frozen=True)
class GraphRelationContext:
    relation_id: str
    canonical_source: str
    canonical_target: str
    keywords: tuple[str, ...]
    description: str
    weight: int
    endpoint_degree: int
    origin: Literal["vector", "expanded"]
    expanded_from: tuple[str, ...] = ()
    vector_score: float | None = None


@dataclass(frozen=True)
class GraphContextReport:
    entities: Sequence[GraphEntityContext]
    relations: Sequence[GraphRelationContext]


@dataclass(frozen=True)
class RagSource:
    """Safe provenance returned outside the LlamaIndex workflow boundary."""

    document_id: str
    chunk_id: str
    source_path: str
    score: float | None
    text: str
    retrieval_paths: tuple[str, ...] = ()
    matched_logical_ids: tuple[str, ...] = ()
    route_scores: Mapping[str, float] | None = None
    graph_matches: tuple[GraphMatchReport, ...] = ()


@dataclass(frozen=True)
class RetrievalReport:
    requested_mode: Literal["direct", "entity", "relation", "mix"]
    effective_routes: tuple[str, ...]
    degraded: bool = False
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class RerankerReport:
    status: Literal["remote", "local", "unavailable", "not_requested"]
    degraded: bool = False
    reason: str | None = None


@dataclass(frozen=True)
class RagAnswer:
    """Grounded answer or explicit no-match outcome."""

    status: Literal["answered", "no_match"]
    answer: str
    sources: Sequence[RagSource]
    degraded: bool = False
    retrieval: RetrievalReport | None = None
    reranker: RerankerReport | None = None
    graph_context: GraphContextReport | None = None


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
