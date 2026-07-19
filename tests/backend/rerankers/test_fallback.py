"""Reranker fallback reports degradation without hiding the usable result."""

import asyncio
from typing import Sequence

from backend.persistence.graph_repository import AuthoritativeChunk
from backend.rerankers.fallback import FallbackReranker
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

