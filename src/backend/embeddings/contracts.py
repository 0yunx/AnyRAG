"""Project-owned dense and learned-sparse embedding contracts."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


class EmbeddingRuntimeError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class SparseEmbedding:
    indices: tuple[int, ...]
    values: tuple[float, ...]


@dataclass(frozen=True)
class HybridEmbedding:
    dense: tuple[float, ...]
    sparse: SparseEmbedding | None = None


@dataclass(frozen=True)
class EmbeddingRuntimeIdentity:
    backend: str
    protocol: str
    repository: str
    revision: str
    dense_dimension: int
    dense_normalized: bool
    sparse_protocol: str
    precision: str

    @property
    def cache_key(self) -> str:
        return ":".join(
            (
                self.backend,
                self.protocol,
                self.repository,
                self.revision,
                str(self.dense_dimension),
                "normalized" if self.dense_normalized else "unnormalized",
                self.sparse_protocol,
                self.precision,
            )
        )


class AsyncEmbeddingRuntime(Protocol):
    identity: EmbeddingRuntimeIdentity

    async def start(self) -> None: ...

    async def encode(
        self, *, texts: Sequence[str], include_sparse: bool
    ) -> tuple[HybridEmbedding, ...]: ...

    async def ping(self) -> None: ...

    async def aclose(self) -> None: ...


class AsyncDenseEmbeddingClient(Protocol):
    async def embed_texts(self, *, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...

    async def ping(self) -> None: ...
