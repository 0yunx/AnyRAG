"""Shared BGE-M3 runtime tests stay offline and use a tiny fake encoder."""

import asyncio
from pathlib import Path
from typing import Any

import pytest

from backend.composition import LocalEmbeddingSettings
from backend.core.contracts import BGE_M3_MODEL_REVISION, EMBEDDING_DIMENSION, MVP_EMBEDDING_MODEL
from backend.embeddings.contracts import EmbeddingRuntimeError
from backend.embeddings.local_bge_m3.runtime import DenseEmbeddingClient, LocalBgeM3Runtime


class FakeModel:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple[str, ...], bool]] = []

    def encode(self, texts: list[str], **kwargs: Any) -> dict[str, object]:
        sparse = bool(kwargs["return_sparse"])
        self.calls.append((tuple(texts), sparse))
        return {
            "dense_vecs": [[float(index)] * EMBEDDING_DIMENSION for index, _ in enumerate(texts)],
            "lexical_weights": [{"20": 0.2, "3": 0.7} for _ in texts] if sparse else None,
        }


def _publication(root: Path) -> Path:
    version = root / "versions" / BGE_M3_MODEL_REVISION
    version.mkdir(parents=True)
    return version


def _settings(model_path: Path, **overrides: object) -> LocalEmbeddingSettings:
    values: dict[str, object] = {
        "model_path": model_path,
        "model_repo": MVP_EMBEDDING_MODEL,
        "pinned_revision": BGE_M3_MODEL_REVISION,
        "device": "cpu",
        "use_fp16": False,
        "batch_size": 2,
        "max_concurrency": 1,
        "queue_capacity": 8,
    }
    values.update(overrides)
    return LocalEmbeddingSettings(**values)  # type: ignore[arg-type]


def test_runtime_emits_aligned_dense_and_sparse_in_one_call_per_batch(tmp_path: Path) -> None:
    async def scenario() -> None:
        root = tmp_path / "model"
        published = _publication(root)
        model = FakeModel()
        loaded: list[Path] = []
        runtime = LocalBgeM3Runtime(
            _settings(root),
            model_loader=lambda path, _settings: loaded.append(path) or model,
            cuda_available=lambda: False,
            model_path_resolver=lambda _root: published,
        )

        await runtime.start()
        result = await runtime.encode(texts=("一", "二", "三"), include_sparse=True)

        assert loaded == [published]
        assert model.calls == [(("一", "二"), True), (("三",), True)]
        assert len(result) == 3
        assert result[0].sparse is not None
        assert result[0].sparse.indices == (3, 20)
        assert result[0].sparse.values == (0.7, 0.2)
        assert runtime.identity.revision == BGE_M3_MODEL_REVISION

    asyncio.run(scenario())


def test_dense_adapter_uses_same_runtime_without_sparse_output(tmp_path: Path) -> None:
    async def scenario() -> None:
        root = tmp_path / "model"
        _publication(root)
        published = root / "versions" / BGE_M3_MODEL_REVISION
        model = FakeModel()
        runtime = LocalBgeM3Runtime(
            _settings(root),
            model_loader=lambda _path, _settings: model,
            cuda_available=lambda: False,
            model_path_resolver=lambda _root: published,
        )
        await runtime.start()

        vectors = await DenseEmbeddingClient(runtime).embed_texts(texts=("文本",))

        assert len(vectors[0]) == EMBEDDING_DIMENSION
        assert model.calls == [(("文本",), False)]

    asyncio.run(scenario())


def test_cuda_profile_fails_without_cuda_before_model_load(tmp_path: Path) -> None:
    async def scenario() -> None:
        called = False

        def load(_path: Path, _settings: LocalEmbeddingSettings) -> object:
            nonlocal called
            called = True
            return FakeModel()

        runtime = LocalBgeM3Runtime(
            _settings(tmp_path / "missing", device="cuda", use_fp16=True),
            model_loader=load,
            cuda_available=lambda: False,
        )
        with pytest.raises(EmbeddingRuntimeError) as caught:
            await runtime.start()
        assert caught.value.code == "local_embedding_cuda_unavailable"
        assert not called

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "raw",
    [
        {"dense_vecs": [], "lexical_weights": []},
        {"dense_vecs": [[float("nan")] * EMBEDDING_DIMENSION], "lexical_weights": [{}]},
        {"dense_vecs": [[0.0] * EMBEDDING_DIMENSION], "lexical_weights": [{"-1": 1.0}]},
        {"dense_vecs": [[0.0] * EMBEDDING_DIMENSION], "lexical_weights": [{"1": -1.0}]},
    ],
)
def test_runtime_rejects_invalid_model_output(raw: dict[str, object]) -> None:
    with pytest.raises(EmbeddingRuntimeError):
        LocalBgeM3Runtime._validate_batch(("text",), raw, True)
