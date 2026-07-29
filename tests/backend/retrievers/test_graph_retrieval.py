"""Keyword parsing and route fusion tests have no provider dependency."""

import asyncio
from collections.abc import Sequence

from backend.embeddings.contracts import SparseEmbedding
from backend.retrievers.graph_retrieval import (
    RouteCandidate,
    parse_keyword_groups,
    round_robin_fuse,
    search_active_sparse_vectors,
    search_active_vectors,
    weighted_rrf,
)
from backend.vector_store.contracts import VectorCollectionIdentity, VectorSearchResult


def test_keyword_parser_strips_think_fence_normalizes_and_deduplicates() -> None:
    groups = parse_keyword_groups(
        '<think>hidden</think>```json\n{"low_level_keywords":"Azure, OAuth; azure",'
        '"high_level_keywords":["Cloud security", 4, "Authentication"]}\n```'
    )
    assert groups.low_level == ("Azure", "OAuth")
    assert groups.high_level == ("Cloud security", "Authentication")


def test_unknown_or_empty_keyword_payload_is_unusable() -> None:
    assert not parse_keyword_groups('{"unexpected": ["value"]}').usable
    assert not parse_keyword_groups("not-json").usable


def test_round_robin_fusion_preserves_all_paths_without_adding_scores() -> None:
    fused = round_robin_fuse(
        {
            "direct": [
                RouteCandidate("chunk-a", "direct", 0.8),
                RouteCandidate("chunk-b", "direct", 0.7),
            ],
            "entity": [RouteCandidate("chunk-a", "entity", 0.9, "ent-1")],
            "relation": [RouteCandidate("chunk-b", "relation", 0.6, "rel-1")],
        },
        limit=2,
    )
    assert [candidate.chunk_id for candidate in fused] == ["chunk-a", "chunk-b"]
    assert fused[0].retrieval_paths == ["direct", "entity"]
    assert fused[0].route_scores == {"direct": 0.8, "entity": 0.9}
    assert fused[1].matched_logical_ids == ["rel-1"]


def test_stale_physical_pointer_is_filtered_and_candidate_window_refills() -> None:
    class Store:
        identity = VectorCollectionIdentity("chunks-v1", "chunk")

        def __init__(self) -> None:
            self.windows: list[int] = []

        async def search(self, *, top_k: int, **_: object) -> Sequence[VectorSearchResult]:
            self.windows.append(top_k)
            values = (
                VectorSearchResult("stale", "physical-stale", 0.95, {}),
                VectorSearchResult("active", "physical-active", 0.8, {}),
            )
            return values[:top_k]

    class Repository:
        async def active_physical_ids(self, **_: object) -> set[str]:
            return {"physical-active"}

    async def scenario() -> None:
        store = Store()
        results = await search_active_vectors(
            store=store,  # type: ignore[arg-type]
            repository=Repository(),  # type: ignore[arg-type]
            kind="chunk",
            query_embedding=[0.0] * 1024,
            workspace_id="default",
            top_k=1,
            initial_candidates=1,
            candidate_cap=4,
        )
        assert [result.physical_id for result in results] == ["physical-active"]
        assert store.windows == [1, 2]

    asyncio.run(scenario())


def test_source_vector_schema_uses_source_pointer_validation_only() -> None:
    class Store:
        identity = VectorCollectionIdentity("chunks-v1", "chunk", schema_version="source-vector-v1")

        async def search(self, **_: object) -> Sequence[VectorSearchResult]:
            return (VectorSearchResult("active", "physical-active", 0.8, {}),)

    class Repository:
        def __init__(self) -> None:
            self.pointer_domains: list[str] = []

        async def active_physical_ids(self, **kwargs: object) -> set[str]:
            self.pointer_domains.append(str(kwargs["pointer_domain"]))
            return set(kwargs["physical_ids"])  # type: ignore[arg-type]

    async def scenario() -> None:
        repository = Repository()
        results = await search_active_vectors(
            store=Store(),  # type: ignore[arg-type]
            repository=repository,  # type: ignore[arg-type]
            kind="chunk",
            query_embedding=[0.0] * 1024,
            workspace_id="default",
            top_k=1,
        )

        assert [result.physical_id for result in results] == ["physical-active"]
        assert repository.pointer_domains == ["source"]

    asyncio.run(scenario())


def test_subset_search_refills_after_stale_pointer_without_reembedding() -> None:
    class Store:
        identity = VectorCollectionIdentity("chunks-v1", "chunk")

        def __init__(self) -> None:
            self.calls: list[tuple[Sequence[float], tuple[str, ...], int]] = []

        async def search_subset(
            self,
            *,
            query_embedding: Sequence[float],
            record_ids: Sequence[str],
            top_k: int,
            **_: object,
        ) -> Sequence[VectorSearchResult]:
            self.calls.append((query_embedding, tuple(record_ids), top_k))
            values = (
                VectorSearchResult("chunk-1", "physical-stale", 0.95, {}),
                VectorSearchResult("chunk-2", "physical-active", 0.8, {}),
            )
            return values[:top_k]

    class Repository:
        async def active_physical_ids(self, **_: object) -> set[str]:
            return {"physical-active"}

    async def scenario() -> None:
        vector = [0.25] * 1024
        store = Store()
        results = await search_active_vectors(
            store=store,  # type: ignore[arg-type]
            repository=Repository(),  # type: ignore[arg-type]
            kind="chunk",
            query_embedding=vector,
            workspace_id="default",
            record_ids=("chunk-1", "chunk-2"),
            top_k=1,
            initial_candidates=1,
            candidate_cap=4,
        )

        assert [result.record_id for result in results] == ["chunk-2"]
        assert store.calls == [
            (vector, ("chunk-1", "chunk-2"), 1),
            (vector, ("chunk-1", "chunk-2"), 2),
        ]

        empty = await search_active_vectors(
            store=store,  # type: ignore[arg-type]
            repository=Repository(),  # type: ignore[arg-type]
            kind="chunk",
            query_embedding=vector,
            workspace_id="default",
            record_ids=(),
            top_k=1,
        )
        assert empty == ()
        assert len(store.calls) == 2

    asyncio.run(scenario())


def test_weighted_rrf_deduplicates_and_orders_ties_deterministically() -> None:
    dense = (
        VectorSearchResult("chunk-a", "dense-a", 0.91, {}),
        VectorSearchResult("chunk-b", "dense-b", 0.80, {}),
    )
    sparse = (
        VectorSearchResult("chunk-c", "sparse-c", 8.0, {}),
        VectorSearchResult("chunk-b", "sparse-b", 3.0, {}),
    )

    fused = weighted_rrf(dense, sparse, k=60, dense_weight=1.0, sparse_weight=1.0, limit=3)

    assert [item.record_id for item in fused] == ["chunk-b", "chunk-a", "chunk-c"]
    assert fused[0].dense_rank == 2 and fused[0].sparse_rank == 2
    assert fused[0].score == 2 / 62
    assert fused[0].dense_score == 0.8
    assert fused[0].sparse_score == 3.0
    assert fused[0].occurrence_count == 2


def test_sparse_refill_validates_source_pointers_before_rrf() -> None:
    class Store:
        identity = VectorCollectionIdentity(
            "chunks-v2",
            "chunk",
            schema_version="source-vector-v2",
            vector_profile="named-dense-sparse-v2",
            embedding_revision="revision",
            sparse_protocol="bge-m3-lexical-weights-v1",
        )

        def __init__(self) -> None:
            self.windows: list[int] = []

        async def search_sparse(self, *, top_k: int, **_: object) -> Sequence[VectorSearchResult]:
            self.windows.append(top_k)
            return (
                VectorSearchResult("stale", "physical-stale", 9.0, {}),
                VectorSearchResult("active", "physical-active", 2.0, {}),
            )[:top_k]

    class Repository:
        def __init__(self) -> None:
            self.domains: list[str] = []

        async def active_physical_ids(self, **kwargs: object) -> set[str]:
            self.domains.append(str(kwargs["pointer_domain"]))
            return {"physical-active"}

    async def scenario() -> None:
        store = Store()
        repository = Repository()
        result = await search_active_sparse_vectors(
            store=store,  # type: ignore[arg-type]
            repository=repository,  # type: ignore[arg-type]
            query_embedding=SparseEmbedding((1,), (1.0,)),
            workspace_id="default",
            top_k=1,
            initial_candidates=1,
            candidate_cap=4,
        )

        assert [item.record_id for item in result] == ["active"]
        assert store.windows == [1, 2]
        assert repository.domains == ["source", "source"]

    asyncio.run(scenario())
