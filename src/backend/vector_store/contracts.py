"""Project-owned async vector-store contracts shared by graph workflows and fakes."""

from dataclasses import dataclass, field
from hashlib import sha256
import math
from typing import Literal, Mapping, Protocol, Sequence, TypeAlias

from backend.core.contracts import EMBEDDING_DIMENSION, MVP_EMBEDDING_MODEL

VectorKind = Literal["chunk", "entity", "relation"]
MetadataValue: TypeAlias = str | int | float | bool


class AsyncVectorStoreError(RuntimeError):
    """Base error for project-owned asynchronous vector stores."""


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

    @property
    def physical_name(self) -> str:
        """Isolate source-generation vectors without renaming legacy collections."""
        if self.schema_version != "source-vector-v1":
            return self.name
        compatibility = "\0".join(
            (
                self.name,
                self.kind,
                self.schema_version,
                self.embedding_protocol,
                self.embedding_model,
                str(self.embedding_dimension),
                self.metric,
            )
        )
        digest = sha256(compatibility.encode("utf-8")).hexdigest()[:16]
        return f"{self.name}_{self.kind}_{digest}"

    def metadata(self) -> dict[str, MetadataValue]:
        return {
            "schema_version": self.schema_version,
            "vector_kind": self.kind,
            "embedding_protocol": self.embedding_protocol,
            "embedding_model": self.embedding_model,
            "embedding_dimension": self.embedding_dimension,
            "hnsw:space": self.metric,
        }


@dataclass(frozen=True)
class VectorRecord:
    record_id: str
    physical_id: str
    workspace_id: str
    content: str
    embedding: Sequence[float]
    metadata: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class VectorSearchResult:
    record_id: str
    physical_id: str
    score: float
    metadata: Mapping[str, MetadataValue]


def validate_vector(vector: Sequence[float]) -> None:
    if len(vector) != EMBEDDING_DIMENSION:
        raise VectorDimensionError(
            f"Expected {EMBEDDING_DIMENSION} embedding dimensions, received {len(vector)}."
        )
    if any(not math.isfinite(value) for value in vector):
        raise VectorDimensionError("Embedding vectors must contain only finite values.")


class AsyncVectorStore(Protocol):
    identity: VectorCollectionIdentity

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

