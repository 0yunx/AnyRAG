"""Reranker fallback reports degradation without hiding the usable result."""

import asyncio
import json
from pathlib import Path
from typing import Sequence

import pytest

from backend.persistence.graph_repository import AuthoritativeChunk
from backend.rerankers.fallback import FallbackReranker, LocalBgeReranker
from backend.rerankers.local_installer import ALLOWED_MODEL_REPOSITORY, PINNED_MODEL_REVISION
from backend.retrievers.mixed_retriever import RetrievedContext


def _contexts() -> tuple[RetrievedContext, ...]:
    return tuple(
        RetrievedContext(
            AuthoritativeChunk("doc", f"chunk-{index}", index, f"text {index}", "guide.md"),
            ("direct",),
            (),
            {"direct": 0.5},
        )
        for index in range(3)
    )


class Failing:
    async def rerank(self, **_: object) -> Sequence[int]:
        raise RuntimeError("provider detail")


class Local:
    async def rerank(self, **_: object) -> Sequence[int]:
        return [2, 1, 0]


def test_local_fallback_is_used_after_remote_failure() -> None:
    outcome = asyncio.run(
        FallbackReranker(remote=Failing(), local=Local()).rerank(
            question="q", contexts=_contexts(), top_n=2
        )
    )
    assert [context.chunk.chunk_id for context in outcome.contexts] == ["chunk-2", "chunk-1"]
    assert outcome.report.status == "local"
    assert outcome.report.degraded


def test_unavailable_rerank_keeps_round_robin_order() -> None:
    outcome = asyncio.run(
        FallbackReranker(remote=Failing(), local=Failing()).rerank(
            question="q", contexts=_contexts(), top_n=2
        )
    )
    assert [context.chunk.chunk_id for context in outcome.contexts] == ["chunk-0", "chunk-1"]
    assert outcome.report.status == "unavailable"
    assert outcome.report.degraded


def test_local_reranker_loads_only_from_the_installed_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_path = tmp_path / "model"
    version = f"{PINNED_MODEL_REVISION}-{'0' * 32}"
    published = model_path / "versions" / version
    published.mkdir(parents=True)
    for name in ("config.json", "tokenizer_config.json", "model.safetensors"):
        (published / name).write_text("installed", encoding="utf-8")
    (published / "install-manifest.json").write_text(
        json.dumps(
            {
                "repository": ALLOWED_MODEL_REPOSITORY,
                "revision": PINNED_MODEL_REVISION,
            }
        ),
        encoding="utf-8",
    )
    (model_path / "current.json").write_text(
        json.dumps({"version": version}), encoding="utf-8"
    )
    calls: list[tuple[str, str | None, bool]] = []

    class CrossEncoder:
        def __init__(
            self, path: str, *, device: str | None, local_files_only: bool
        ) -> None:
            calls.append((path, device, local_files_only))

    monkeypatch.setattr(
        "backend.rerankers.fallback.import_module",
        lambda _: type("Module", (), {"CrossEncoder": CrossEncoder}),
    )
    reranker = LocalBgeReranker(model_path=model_path, device="cpu")

    reranker._load()

    assert calls == [(str(published), "cpu", True)]

