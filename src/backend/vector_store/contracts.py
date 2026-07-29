"""Project-owned async vector-store contracts shared by graph workflows and fakes."""

from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
from typing import Any, Literal, Mapping, Protocol, Sequence, TypeAlias

from backend.core.contracts import EMBEDDING_DIMENSION, MVP_EMBEDDING_MODEL
from backend.embeddings.contracts import SparseEmbedding

VectorKind = Literal["chunk", "entity", "relation"]
MetadataValue: TypeAlias = str | int | float | bool
SourceMetadataPolicy = Literal["KEEP", "FIFO"]
VectorProfile = Literal["unnamed-dense-v1", "named-dense-v2", "named-dense-sparse-v2"]
RESERVED_VECTOR_METADATA = {
    "content",
    "logical_id",
    "physical_id",
    "workspace_id",
    "source_count",
    "sources_truncated",
}


class AsyncVectorStoreError(RuntimeError):
    """Base error for project-owned asynchronous vector stores."""


class VectorStoreError(RuntimeError):
    """Base error for the legacy synchronous vector-store port."""


class VectorDimensionError(AsyncVectorStoreError):
    """Raised before a malformed vector can reach a storage adapter."""


class VectorCollectionCompatibilityError(AsyncVectorStoreError):
    """Raised when immutable collection identity metadata differs."""


@dataclass(frozen=True)
class VectorCollectionIdentity:
    name: str
    kind: VectorKind
    schema_version: str = "graph-v1"
    embedding_protocol: str = "openai-compatible-v1"
    embedding_model: str = MVP_EMBEDDING_MODEL
    embedding_dimension: int = EMBEDDING_DIMENSION
    metric: str = "cosine"
    vector_profile: VectorProfile = "unnamed-dense-v1"
    embedding_revision: str | None = None
    sparse_protocol: str | None = None
    dense_normalized: bool = True

    @property
    def dense_vector_name(self) -> str | None:
        return None if self.vector_profile == "unnamed-dense-v1" else "dense"

    @property
    def sparse_vector_name(self) -> str | None:
        return "sparse" if self.vector_profile == "named-dense-sparse-v2" else None

    @property
    def physical_name(self) -> str:
        """Isolate source-generation vectors without renaming legacy collections."""
        if self.schema_version not in {"source-vector-v1", "source-vector-v2"}:
            return self.name
        parts = [
            self.name,
            self.kind,
            self.schema_version,
            self.embedding_protocol,
            self.embedding_model,
            str(self.embedding_dimension),
            self.metric,
        ]
        if self.schema_version == "source-vector-v2":
            parts.extend(
                (
                    self.vector_profile,
                    self.embedding_revision or "",
                    self.sparse_protocol or "",
                    "normalized" if self.dense_normalized else "unnormalized",
                )
            )
        compatibility = "\0".join(parts)
        digest = sha256(compatibility.encode("utf-8")).hexdigest()[:16]
        return f"{self.name}_{self.kind}_{digest}"

    def metadata(self) -> dict[str, MetadataValue]:
        metadata: dict[str, MetadataValue] = {
            "schema_version": self.schema_version,
            "vector_kind": self.kind,
            "embedding_protocol": self.embedding_protocol,
            "embedding_model": self.embedding_model,
            "embedding_dimension": self.embedding_dimension,
            "hnsw:space": self.metric,
        }
        if self.schema_version == "source-vector-v2":
            metadata.update(
                {
                    "vector_profile": self.vector_profile,
                    "dense_vector_name": self.dense_vector_name or "",
                    "sparse_vector_name": self.sparse_vector_name or "",
                    "embedding_revision": self.embedding_revision or "",
                    "sparse_protocol": self.sparse_protocol or "",
                    "dense_normalized": self.dense_normalized,
                }
            )
        return metadata


@dataclass(frozen=True)
class VectorRecord:
    record_id: str
    physical_id: str
    workspace_id: str
    content: str
    embedding: Sequence[float]
    sparse_embedding: SparseEmbedding | None = None
    metadata: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class VectorSearchResult:
    record_id: str
    physical_id: str
    score: float
    metadata: Mapping[str, MetadataValue]
    embedding: tuple[float, ...] | None = None
    sparse_embedding: SparseEmbedding | None = None


def validate_vector(
    vector: Sequence[float], *, expected_dimension: int = EMBEDDING_DIMENSION
) -> None:
    if len(vector) != expected_dimension:
        raise VectorDimensionError(
            f"Expected {expected_dimension} embedding dimensions, received {len(vector)}."
        )
    if any(not math.isfinite(value) for value in vector):
        raise VectorDimensionError("Embedding vectors must contain only finite values.")


def validate_sparse_vector(vector: SparseEmbedding) -> None:
    if len(vector.indices) != len(vector.values):
        raise VectorDimensionError("Sparse vector indices and values must be aligned.")
    if any(index < 0 for index in vector.indices) or len(set(vector.indices)) != len(
        vector.indices
    ):
        raise VectorDimensionError("Sparse vector indices must be unique non-negative integers.")
    if tuple(sorted(vector.indices)) != vector.indices:
        raise VectorDimensionError("Sparse vector indices must be sorted.")
    if any(not math.isfinite(value) or value < 0 for value in vector.values):
        raise VectorDimensionError("Sparse vector weights must be finite and non-negative.")


def physical_record_id(*, workspace_id: str, record_id: str, revision: str | int) -> str:
    return f"{workspace_id}:{record_id}:{revision}"


def safe_vector_metadata(
    metadata: Mapping[str, object], *, source_limit: int, source_policy: SourceMetadataPolicy
) -> dict[str, MetadataValue]:
    """Normalize the shared payload subset supported by both vector backends."""
    safe: dict[str, MetadataValue] = {}
    source_ids_value = metadata.get("source_ids", ())
    source_ids = (
        [str(value) for value in source_ids_value]
        if isinstance(source_ids_value, (list, tuple))
        else []
    )
    selected = source_ids[:source_limit] if source_policy == "KEEP" else source_ids[-source_limit:]
    if source_ids:
        safe["source_ids"] = json.dumps(selected, ensure_ascii=True, separators=(",", ":"))
        safe["source_count"] = len(source_ids)
        safe["sources_truncated"] = len(selected) < len(source_ids)
    for key, value in metadata.items():
        if key == "source_ids" or key in RESERVED_VECTOR_METADATA:
            continue
        if isinstance(value, (str, int, float, bool)):
            safe[key] = value
    return safe


class AsyncVectorStore(Protocol):
    identity: VectorCollectionIdentity

    async def ping(self) -> None: ...

    async def upsert(self, records: Sequence[VectorRecord]) -> None: ...

    async def search(
        self,
        *,
        query_embedding: Sequence[float],
        workspace_id: str,
        top_k: int,
    ) -> Sequence[VectorSearchResult]: ...

    async def search_subset(
        self,
        *,
        query_embedding: Sequence[float],
        workspace_id: str,
        record_ids: Sequence[str],
        top_k: int,
    ) -> Sequence[VectorSearchResult]: ...

    async def get_by_id(
        self, *, record_id: str, workspace_id: str
    ) -> VectorSearchResult | None: ...

    async def get_by_ids(
        self, *, record_ids: Sequence[str], workspace_id: str
    ) -> Sequence[VectorSearchResult]: ...

    async def delete(self, *, record_ids: Sequence[str], workspace_id: str) -> None: ...

    async def delete_physical_ids(self, physical_ids: Sequence[str]) -> None: ...

    async def flush(self) -> None: ...


class AsyncHybridVectorStore(AsyncVectorStore, Protocol):
    async def search_sparse(
        self,
        *,
        query_embedding: SparseEmbedding,
        workspace_id: str,
        top_k: int,
    ) -> Sequence[VectorSearchResult]: ...

    async def search_sparse_subset(
        self,
        *,
        query_embedding: SparseEmbedding,
        workspace_id: str,
        record_ids: Sequence[str],
        top_k: int,
    ) -> Sequence[VectorSearchResult]: ...


class DocumentVectorStore(Protocol):
    """Legacy synchronous indexing port retained for rollback compatibility."""

    def delete_document(self, *, document_id: str) -> None: ...

    def as_llamaindex_store(self) -> Any: ...
