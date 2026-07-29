"""One-process local BGE-M3 runtime with bounded serialized inference."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
import importlib
import math
from pathlib import Path

from backend.composition import LocalEmbeddingSettings
from backend.core.contracts import (
    BGE_M3_MODEL_REVISION,
    EMBEDDING_DIMENSION,
    MVP_EMBEDDING_MODEL,
)
from backend.embeddings.contracts import (
    AsyncDenseEmbeddingClient,
    AsyncEmbeddingRuntime,
    EmbeddingRuntimeError,
    EmbeddingRuntimeIdentity,
    HybridEmbedding,
    SparseEmbedding,
)
from backend.embeddings.local_bge_m3.installer import (
    LocalBgeM3InstallError,
    require_published_model_path,
)

ModelLoader = Callable[[Path, LocalEmbeddingSettings], object]
CudaAvailable = Callable[[], bool]
ModelPathResolver = Callable[[Path], Path]


def _cuda_available() -> bool:
    try:
        torch = importlib.import_module("torch")
        return bool(torch.cuda.is_available())
    except ImportError:
        return False


def _load_flag_model(path: Path, settings: LocalEmbeddingSettings) -> object:
    try:
        flag_embedding = importlib.import_module("FlagEmbedding")
        model_type = flag_embedding.BGEM3FlagModel
    except ImportError as error:
        raise EmbeddingRuntimeError(
            "local_embedding_dependency_missing",
            "Local BGE-M3 dependencies are not installed.",
        ) from error
    try:
        return model_type(
            str(path),
            devices=settings.device,
            use_fp16=settings.use_fp16,
            pooling_method="cls",
            normalize_embeddings=True,
            batch_size=settings.batch_size,
            return_dense=True,
            return_sparse=False,
            return_colbert_vecs=False,
        )
    except Exception as error:
        raise EmbeddingRuntimeError(
            "local_embedding_model_load_failed", "The local BGE-M3 model could not be loaded."
        ) from error


class LocalBgeM3Runtime:
    def __init__(
        self,
        settings: LocalEmbeddingSettings,
        *,
        model_loader: ModelLoader | None = None,
        cuda_available: CudaAvailable | None = None,
        model_path_resolver: ModelPathResolver | None = None,
    ) -> None:
        self.settings = settings
        self.identity = EmbeddingRuntimeIdentity(
            backend="local_bge_m3",
            protocol=settings.runtime_protocol,
            repository=MVP_EMBEDDING_MODEL,
            revision=BGE_M3_MODEL_REVISION,
            dense_dimension=EMBEDDING_DIMENSION,
            dense_normalized=True,
            sparse_protocol="bge-m3-lexical-weights-v1",
            precision="fp16" if settings.use_fp16 else "fp32",
        )
        self._model_loader = model_loader or _load_flag_model
        self._cuda_available = cuda_available or _cuda_available
        self._model_path_resolver = model_path_resolver or require_published_model_path
        self._inference = asyncio.Semaphore(settings.max_concurrency)
        self._start_lock = asyncio.Lock()
        self._model: object | None = None
        self._pending = 0
        self._closed = False

    async def start(self) -> None:
        async with self._start_lock:
            if self._closed:
                raise EmbeddingRuntimeError(
                    "local_embedding_closed", "The local embedding runtime is closed."
                )
            if self._model is not None:
                return
            if self.settings.device == "cuda" and not self._cuda_available():
                raise EmbeddingRuntimeError(
                    "local_embedding_cuda_unavailable",
                    "CUDA is required by the configured local embedding profile.",
                )
            try:
                model_path = self._model_path_resolver(self.settings.model_path)
            except LocalBgeM3InstallError as error:
                raise EmbeddingRuntimeError(error.code, str(error)) from error
            self._model = await asyncio.to_thread(self._model_loader, model_path, self.settings)

    async def encode(
        self, *, texts: Sequence[str], include_sparse: bool
    ) -> tuple[HybridEmbedding, ...]:
        ordered = tuple(texts)
        if not ordered or any(not text.strip() for text in ordered):
            raise EmbeddingRuntimeError(
                "local_embedding_invalid_input", "Embedding input must be ordered non-blank text."
            )
        if self._closed:
            raise EmbeddingRuntimeError(
                "local_embedding_closed", "The local embedding runtime is closed."
            )
        if self._model is None:
            raise EmbeddingRuntimeError(
                "local_embedding_not_ready", "The local embedding runtime has not started."
            )
        if self._pending >= self.settings.queue_capacity:
            raise EmbeddingRuntimeError(
                "local_embedding_queue_full", "The local embedding inference queue is full."
            )
        self._pending += 1
        try:
            async with self._inference:
                results: list[HybridEmbedding] = []
                for offset in range(0, len(ordered), self.settings.batch_size):
                    batch = ordered[offset : offset + self.settings.batch_size]
                    raw = await asyncio.to_thread(self._encode_batch, batch, include_sparse)
                    results.extend(self._validate_batch(batch, raw, include_sparse))
                return tuple(results)
        finally:
            self._pending -= 1

    def _encode_batch(self, texts: Sequence[str], include_sparse: bool) -> object:
        model = self._model
        if model is None:
            raise EmbeddingRuntimeError(
                "local_embedding_not_ready", "The local embedding runtime has not started."
            )
        encode = getattr(model, "encode", None)
        if not callable(encode):
            raise EmbeddingRuntimeError(
                "local_embedding_model_invalid", "The local embedding model is invalid."
            )
        try:
            return encode(
                list(texts),
                batch_size=self.settings.batch_size,
                return_dense=True,
                return_sparse=include_sparse,
                return_colbert_vecs=False,
            )
        except EmbeddingRuntimeError:
            raise
        except Exception as error:
            raise EmbeddingRuntimeError(
                "local_embedding_inference_failed", "Local BGE-M3 inference failed."
            ) from error

    @staticmethod
    def _validate_batch(
        texts: Sequence[str], raw: object, include_sparse: bool
    ) -> tuple[HybridEmbedding, ...]:
        if not isinstance(raw, Mapping):
            raise EmbeddingRuntimeError(
                "local_embedding_invalid_output", "Local BGE-M3 returned an invalid result."
            )
        dense_value = raw.get("dense_vecs")
        to_list = getattr(dense_value, "tolist", None)
        dense_rows = to_list() if callable(to_list) else dense_value
        if not isinstance(dense_rows, Sequence) or isinstance(dense_rows, (str, bytes)):
            raise EmbeddingRuntimeError(
                "local_embedding_invalid_output", "Local BGE-M3 returned invalid dense vectors."
            )
        sparse_rows = raw.get("lexical_weights")
        if len(dense_rows) != len(texts):
            raise EmbeddingRuntimeError(
                "local_embedding_invalid_output", "Local BGE-M3 output count is misaligned."
            )
        if include_sparse and (
            not isinstance(sparse_rows, Sequence)
            or isinstance(sparse_rows, (str, bytes))
            or len(sparse_rows) != len(texts)
        ):
            raise EmbeddingRuntimeError(
                "local_embedding_invalid_output", "Local BGE-M3 sparse output is misaligned."
            )
        results: list[HybridEmbedding] = []
        for index, dense_row in enumerate(dense_rows):
            if not isinstance(dense_row, Sequence) or isinstance(dense_row, (str, bytes)):
                raise EmbeddingRuntimeError(
                    "local_embedding_invalid_output", "Local BGE-M3 dense output is malformed."
                )
            dense = tuple(float(value) for value in dense_row)
            if len(dense) != EMBEDDING_DIMENSION or any(
                not math.isfinite(value) for value in dense
            ):
                raise EmbeddingRuntimeError(
                    "local_embedding_invalid_output", "Local BGE-M3 dense output is invalid."
                )
            sparse = None
            if include_sparse:
                sparse = LocalBgeM3Runtime._sparse_embedding(sparse_rows[index])  # type: ignore[index]
            results.append(HybridEmbedding(dense=dense, sparse=sparse))
        return tuple(results)

    @staticmethod
    def _sparse_embedding(value: object) -> SparseEmbedding:
        if not isinstance(value, Mapping):
            raise EmbeddingRuntimeError(
                "local_embedding_invalid_output", "Local BGE-M3 sparse output is malformed."
            )
        weights: dict[int, float] = {}
        for raw_index, raw_weight in value.items():
            try:
                index = int(raw_index)
                weight = float(raw_weight)
            except (TypeError, ValueError) as error:
                raise EmbeddingRuntimeError(
                    "local_embedding_invalid_output", "Local BGE-M3 sparse output is malformed."
                ) from error
            if index < 0 or index in weights or not math.isfinite(weight) or weight < 0:
                raise EmbeddingRuntimeError(
                    "local_embedding_invalid_output", "Local BGE-M3 sparse output is invalid."
                )
            weights[index] = weight
        ordered = sorted(weights.items())
        return SparseEmbedding(
            indices=tuple(index for index, _ in ordered),
            values=tuple(weight for _, weight in ordered),
        )

    async def ping(self) -> None:
        if self._closed or self._model is None:
            raise EmbeddingRuntimeError(
                "local_embedding_not_ready", "The local embedding runtime is not ready."
            )

    async def aclose(self) -> None:
        self._closed = True
        async with self._inference:
            self._model = None


class DenseEmbeddingClient(AsyncDenseEmbeddingClient):
    def __init__(self, runtime: AsyncEmbeddingRuntime) -> None:
        self.runtime = runtime

    async def embed_texts(self, *, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        return tuple(
            embedding.dense
            for embedding in await self.runtime.encode(texts=texts, include_sparse=False)
        )

    async def ping(self) -> None:
        await self.runtime.ping()
