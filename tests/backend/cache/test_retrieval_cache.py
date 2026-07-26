"""Retrieval cache keys and codecs preserve every invalidation dimension."""

import asyncio
from dataclasses import dataclass, field

from backend.cache.retrieval_cache import RetrievalResultCache
from backend.persistence.graph_repository import AuthoritativeChunk
from backend.retrievers.graph_retrieval import GraphMatch, KeywordGroups, RouteCandidate
from backend.retrievers.mixed_retriever import (
    MixedRetrievalResult,
    RawVectorRecall,
    RetrievedContext,
    RetrievalDiagnostics,
)


@dataclass
class ByteCache:
    values: dict[str, bytes] = field(default_factory=dict)
    puts: list[tuple[str, int]] = field(default_factory=list)

    async def get(self, key: str) -> bytes | None:
        return self.values.get(key)

    async def put(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        self.values[key] = value
        self.puts.append((key, ttl_seconds))

    async def close(self) -> None:
        return None


def _result() -> MixedRetrievalResult:
    return MixedRetrievalResult(
        contexts=(
            RetrievedContext(
                chunk=AuthoritativeChunk("doc-1", "chunk-1", 0, "text", "guide.md"),
                retrieval_paths=("direct", "entity"),
                matched_logical_ids=("entity-1",),
                route_scores={"direct": 0.9, "entity": 0.8},
                graph_matches=(GraphMatch("entity", "entity", "entity-1", "vector", None, 0.8),),
                pre_rerank_rank=1,
            ),
        ),
        diagnostics=RetrievalDiagnostics(
            requested_mode="direct",
            effective_routes=("direct",),
            keywords=KeywordGroups(),
            degraded=False,
            reasons=(),
        ),
        raw_candidates=(RouteCandidate("chunk-1", "direct", 0.9, rank=1),),
        vector_recall=(RawVectorRecall("direct", "chunk-1", 1, 0.9, ("chunk-1",)),),
    )


def _parts(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "workspace_id": "workspace-a",
        "question": "How   does caching work?",
        "mode": "direct",
        "parameters": {"candidate_top_k": 20},
        "embedding_model": "embedding-v1",
        "keyword_model": "keyword-v1",
        "index_version": 1,
    }
    values.update(overrides)
    return values


def test_retrieval_cache_round_trip_and_key_isolation() -> None:
    async def scenario() -> None:
        backend = ByteCache()
        cache = RetrievalResultCache(backend, "retrieval-cache-v1", 300, 1024 * 1024)
        expected = _result()
        await cache.put(expected, **_parts())

        assert await cache.get(**_parts(question="How does caching work?")) == expected
        for changed in (
            {"workspace_id": "workspace-b"},
            {"embedding_model": "embedding-v2"},
            {"keyword_model": "keyword-v2"},
            {"index_version": 2},
            {"parameters": {"candidate_top_k": 10}},
        ):
            assert await cache.get(**_parts(**changed)) is None
        assert backend.puts[0][1] == 300

    asyncio.run(scenario())


def test_retrieval_cache_corrupt_and_oversize_values_are_misses() -> None:
    async def scenario() -> None:
        backend = ByteCache()
        cache = RetrievalResultCache(backend, "retrieval-cache-v1", 300, 128)
        key = cache._key_parts(_parts())
        backend.values[key] = b"not-json"
        assert await cache.get(**_parts()) is None
        backend.values[key] = b"x" * 129
        assert await cache.get(**_parts()) is None
        await cache.put(_result(), **_parts())
        assert backend.puts == []

    asyncio.run(scenario())
