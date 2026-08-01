"""Mixed retrieval tests prove one keyword call and one embedding batch."""

import asyncio
from typing import Any, Sequence

from backend.persistence.graph_repository import (
    ActiveGraphEntity,
    ActiveGraphRelation,
    AuthoritativeChunk,
    GraphNeighborhood,
)
import pytest

from backend.embeddings.contracts import HybridEmbedding, SparseEmbedding
from backend.retrievers.mixed_retriever import (
    MixedRetriever,
    RetrievalRouteUnavailableError,
    RetrievalSettings,
)
from backend.retrievers.bm25_scorer import AsyncBm25Scorer
from backend.vector_store.contracts import (
    AsyncVectorStoreError,
    VectorCollectionIdentity,
    VectorSearchResult,
)


class FakeRepository:
    workspace_id = "default"

    def __init__(self) -> None:
        self.index_version = 0
        self.active_chunks: tuple[tuple[str, str], ...] = ()

    async def retrieval_cache_version(self) -> int:
        return self.index_version

    async def list_active_chunks(self) -> tuple[tuple[str, str], ...]:
        return self.active_chunks

    async def active_physical_ids(self, **kwargs: Any) -> set[str]:
        return set(kwargs["physical_ids"])

    async def source_chunk_ids(
        self, *, kind: str, logical_ids: Sequence[str]
    ) -> dict[str, tuple[str, ...]]:
        prefix = "entity" if kind == "entity" else "relation"
        return {logical_id: (f"chunk-{prefix}",) for logical_id in logical_ids}

    async def get_active_chunks(self, chunk_ids: Sequence[str]) -> tuple[AuthoritativeChunk, ...]:
        return tuple(
            AuthoritativeChunk("doc", chunk_id, index, chunk_id, "guide.md")
            for index, chunk_id in enumerate(chunk_ids)
        )

    async def graph_neighborhood(
        self,
        *,
        entity_ids: Sequence[str] = (),
        relation_ids: Sequence[str] = (),
    ) -> GraphNeighborhood:
        entities = tuple(
            ActiveGraphEntity(entity_id, entity_id, entity_id, "concept", "entity", 0)
            for entity_id in entity_ids
        )
        relations = tuple(
            ActiveGraphRelation(relation_id, "source", "target", (), "relation", 1, 0)
            for relation_id in relation_ids
        )
        return GraphNeighborhood(
            seed_entities=entities,
            seed_relations=relations,
            incident_relations={entity.entity_id: () for entity in entities},
            endpoint_entities={relation.relation_id: () for relation in relations},
            missing_entity_ids=(),
            missing_relation_ids=(),
        )


class FakeStore:
    def __init__(self, kind: str, record_id: str) -> None:
        self.identity = VectorCollectionIdentity(f"{kind}-v1", kind)  # type: ignore[arg-type]
        self.record_id = record_id
        self.embeddings: list[Sequence[float]] = []

    async def search(
        self, *, query_embedding: Sequence[float], **_: Any
    ) -> Sequence[VectorSearchResult]:
        self.embeddings.append(query_embedding)
        return [VectorSearchResult(self.record_id, f"physical-{self.record_id}", 0.8, {})]

    async def search_subset(
        self,
        *,
        query_embedding: Sequence[float],
        record_ids: Sequence[str],
        **_: Any,
    ) -> Sequence[VectorSearchResult]:
        self.embeddings.append(query_embedding)
        return [
            VectorSearchResult(record_id, f"physical-{record_id}", 0.7, {})
            for record_id in record_ids
        ]


class MissingCollectionStore(FakeStore):
    async def search(self, **_: Any) -> Sequence[VectorSearchResult]:
        raise AsyncVectorStoreError("private collection path")


class FakeEmbedding:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    async def embed_texts(self, *, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        self.calls.append(tuple(texts))
        return tuple([float(index)] * 1024 for index, _ in enumerate(texts))


class FakeHybridRuntime:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple[str, ...], bool]] = []

    async def encode(
        self, *, texts: Sequence[str], include_sparse: bool
    ) -> tuple[HybridEmbedding, ...]:
        self.calls.append((tuple(texts), include_sparse))
        return tuple(
            HybridEmbedding(
                dense=tuple([float(index)] * 1024),
                sparse=SparseEmbedding((1,), (1.0,)) if include_sparse else None,
            )
            for index, _ in enumerate(texts)
        )


class FakeKeywordModel:
    def __init__(self) -> None:
        self.calls = 0

    async def extract_keywords(self, question: str) -> str:
        self.calls += 1
        assert question == "How does Azure authentication work?"
        return '{"low_level_keywords":["Azure"],"high_level_keywords":["cloud authentication"]}'


class FailingKeywordModel:
    def __init__(self) -> None:
        self.calls = 0

    async def extract_keywords(self, question: str) -> str:
        del question
        self.calls += 1
        raise RuntimeError("provider unavailable")


class FakeRetrievalCache:
    def __init__(self) -> None:
        self.value = None
        self.keys: list[dict[str, object]] = []

    async def get(self, **key: object):
        self.keys.append(dict(key))
        return self.value

    async def put(self, result, **key: object) -> None:  # type: ignore[no-untyped-def]
        self.keys.append(dict(key))
        self.value = result


def test_retrieval_cache_hit_bypasses_models_and_index_version_invalidates() -> None:
    async def scenario() -> None:
        repository = FakeRepository()
        embedding = FakeEmbedding()
        keyword_model = FakeKeywordModel()
        cache = FakeRetrievalCache()
        retriever = MixedRetriever(
            repository=repository,  # type: ignore[arg-type]
            chunk_store=FakeStore("chunk", "chunk-direct"),  # type: ignore[arg-type]
            entity_store=FakeStore("entity", "ent-1"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "rel-1"),  # type: ignore[arg-type]
            embedding=embedding,
            keyword_model=keyword_model,
            settings=RetrievalSettings(candidate_top_k=3, oversample_factor=1, candidate_cap=3),
            cache=cache,  # type: ignore[arg-type]
            embedding_model="embedding-v1",
            keyword_model_name="keyword-v1",
        )

        first = await retriever.retrieve(question="How does Azure authentication work?", mode="mix")
        second = await retriever.retrieve(
            question="How does Azure authentication work?", mode="mix"
        )
        assert second == first
        assert keyword_model.calls == 1 and len(embedding.calls) == 1

        repository.index_version = 1
        cache.value = None
        await retriever.retrieve(question="How does Azure authentication work?", mode="mix")
        assert keyword_model.calls == 2 and len(embedding.calls) == 2
        assert cache.keys[-1]["index_version"] == 1

    asyncio.run(scenario())


def test_mix_uses_one_keyword_call_one_ordered_embedding_batch_and_all_routes() -> None:
    async def scenario() -> None:
        embedding, keyword_model = FakeEmbedding(), FakeKeywordModel()
        retriever = MixedRetriever(
            repository=FakeRepository(),  # type: ignore[arg-type]
            chunk_store=FakeStore("chunk", "chunk-direct"),  # type: ignore[arg-type]
            entity_store=FakeStore("entity", "ent-1"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "rel-1"),  # type: ignore[arg-type]
            embedding=embedding,
            keyword_model=keyword_model,
            settings=RetrievalSettings(candidate_top_k=3, oversample_factor=1, candidate_cap=3),
        )
        result = await retriever.retrieve(
            question="How does Azure authentication work?", mode="mix"
        )
        assert keyword_model.calls == 1
        assert embedding.calls == [
            ("Azure", "cloud authentication", "How does Azure authentication work?")
        ]
        assert result.diagnostics.effective_routes == ("direct", "entity", "relation")
        assert [context.chunk.chunk_id for context in result.contexts] == [
            "chunk-direct",
            "chunk-entity",
            "chunk-relation",
        ]

    asyncio.run(scenario())


def test_mix_keyword_failure_degrades_to_direct_with_diagnostics() -> None:
    async def scenario() -> None:
        embedding = FakeEmbedding()
        keyword_model = FailingKeywordModel()
        cache = FakeRetrievalCache()
        retriever = MixedRetriever(
            repository=FakeRepository(),  # type: ignore[arg-type]
            chunk_store=FakeStore("chunk", "chunk-direct"),  # type: ignore[arg-type]
            entity_store=FakeStore("entity", "ent-1"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "rel-1"),  # type: ignore[arg-type]
            embedding=embedding,
            keyword_model=keyword_model,
            settings=RetrievalSettings(candidate_top_k=1, oversample_factor=1, candidate_cap=1),
            cache=cache,  # type: ignore[arg-type]
        )
        result = await retriever.retrieve(question="question", mode="mix")
        assert result.diagnostics.degraded
        assert result.diagnostics.effective_routes == ("direct",)
        assert result.diagnostics.reasons == ("keyword_model:RuntimeError",)
        assert embedding.calls == [("question",)]
        assert cache.value is None

        await retriever.retrieve(question="question", mode="mix")
        assert keyword_model.calls == 2
        assert embedding.calls == [("question",), ("question",)]

    asyncio.run(scenario())


def test_optional_collection_loss_degrades_mix_but_direct_loss_fails_closed() -> None:
    async def scenario() -> None:
        optional_loss = MixedRetriever(
            repository=FakeRepository(),  # type: ignore[arg-type]
            chunk_store=FakeStore("chunk", "chunk-direct"),  # type: ignore[arg-type]
            entity_store=MissingCollectionStore("entity", "ent-1"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "rel-1"),  # type: ignore[arg-type]
            embedding=FakeEmbedding(),
            keyword_model=FakeKeywordModel(),
            settings=RetrievalSettings(candidate_top_k=3, oversample_factor=1, candidate_cap=3),
        )
        result = await optional_loss.retrieve(
            question="How does Azure authentication work?", mode="mix"
        )
        assert result.diagnostics.degraded
        assert result.diagnostics.effective_routes == ("direct", "relation")
        assert result.diagnostics.reasons == ("entity:AsyncVectorStoreError",)

        direct_loss = MixedRetriever(
            repository=FakeRepository(),  # type: ignore[arg-type]
            chunk_store=MissingCollectionStore("chunk", "chunk-direct"),  # type: ignore[arg-type]
            entity_store=FakeStore("entity", "ent-1"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "rel-1"),  # type: ignore[arg-type]
            embedding=FakeEmbedding(),
            keyword_model=FakeKeywordModel(),
            settings=RetrievalSettings(candidate_top_k=3, oversample_factor=1, candidate_cap=3),
        )
        with pytest.raises(RetrievalRouteUnavailableError) as caught:
            await direct_loss.retrieve(question="How does Azure authentication work?", mode="mix")
        assert "private" not in str(caught.value)

    asyncio.run(scenario())


def test_graph_aware_expansion_merges_overlap_and_preserves_provenance() -> None:
    class Repository(FakeRepository):
        async def source_chunk_ids(
            self, *, kind: str, logical_ids: Sequence[str]
        ) -> dict[str, tuple[str, ...]]:
            values = {
                ("entity", "ent-a"): ("chunk-shared",),
                ("entity", "ent-b"): ("chunk-relation",),
                ("relation", "rel-neighbor"): ("chunk-shared", "chunk-neighbor"),
                ("relation", "rel-seed"): ("chunk-shared",),
            }
            return {
                logical_id: values[(kind, logical_id)]
                for logical_id in logical_ids
                if (kind, logical_id) in values
            }

        async def graph_neighborhood(
            self,
            *,
            entity_ids: Sequence[str] = (),
            relation_ids: Sequence[str] = (),
        ) -> GraphNeighborhood:
            ent_a = ActiveGraphEntity("ent-a", "a", "A", "service", "A entity", 2)
            ent_b = ActiveGraphEntity("ent-b", "b", "B", "service", "B entity", 1)
            neighbor = ActiveGraphRelation("rel-neighbor", "a", "c", ("uses",), "A uses C", 3, 3)
            seed = ActiveGraphRelation("rel-seed", "a", "b", ("owns",), "A owns B", 2, 3)
            return GraphNeighborhood(
                seed_entities=(ent_a,) if entity_ids else (),
                seed_relations=(seed,) if relation_ids else (),
                incident_relations={"ent-a": (neighbor,)} if entity_ids else {},
                endpoint_entities={"rel-seed": (ent_a, ent_b)} if relation_ids else {},
                missing_entity_ids=(),
                missing_relation_ids=(),
            )

    class Store(FakeStore):
        def __init__(self, kind: str, record_id: str) -> None:
            super().__init__(kind, record_id)
            self.subsets: list[tuple[tuple[str, ...], Sequence[float]]] = []

        async def search_subset(
            self,
            *,
            query_embedding: Sequence[float],
            record_ids: Sequence[str],
            **_: Any,
        ) -> Sequence[VectorSearchResult]:
            self.subsets.append((tuple(record_ids), query_embedding))
            return tuple(
                VectorSearchResult(record_id, f"physical-{record_id}", 0.7, {})
                for record_id in record_ids
            )

    async def scenario() -> None:
        chunk_store = Store("chunk", "chunk-shared")
        keyword_model = FakeKeywordModel()
        retriever = MixedRetriever(
            repository=Repository(),  # type: ignore[arg-type]
            chunk_store=chunk_store,  # type: ignore[arg-type]
            entity_store=Store("entity", "ent-a"),  # type: ignore[arg-type]
            relation_store=Store("relation", "rel-seed"),  # type: ignore[arg-type]
            embedding=FakeEmbedding(),
            keyword_model=keyword_model,
            settings=RetrievalSettings(candidate_top_k=5, oversample_factor=1, candidate_cap=5),
        )

        result = await retriever.retrieve(
            question="How does Azure authentication work?", mode="mix"
        )

        shared = next(
            context for context in result.contexts if context.chunk.chunk_id == "chunk-shared"
        )
        assert shared.retrieval_paths == ("direct", "entity", "relation")
        assert shared.duplicate_occurrences == 5
        assert {
            (match.route, match.kind, match.logical_id, match.origin, match.expanded_from)
            for match in shared.graph_matches
        } == {
            ("entity", "entity", "ent-a", "vector", None),
            ("entity", "relation", "rel-neighbor", "expanded", "ent-a"),
            ("relation", "relation", "rel-seed", "vector", None),
            ("relation", "entity", "ent-a", "expanded", "rel-seed"),
        }
        assert [
            (entity.entity_id, entity.origin, entity.expanded_from) for entity in result.entities
        ] == [
            ("ent-a", "vector", ("rel-seed",)),
            ("ent-b", "expanded", ("rel-seed",)),
        ]
        assert [(relation.relation_id, relation.origin) for relation in result.relations] == [
            ("rel-neighbor", "expanded"),
            ("rel-seed", "vector"),
        ]
        assert {call[0] for call in chunk_store.subsets} == {
            ("chunk-shared", "chunk-neighbor"),
            ("chunk-shared", "chunk-relation"),
        }
        assert all(call[1] == [2.0] * 1024 for call in chunk_store.subsets)
        assert [
            (item.route, item.record_id, item.rank, item.source_chunk_ids)
            for item in result.vector_recall
        ] == [
            ("direct", "chunk-shared", 1, ("chunk-shared",)),
            ("entity", "ent-a", 1, ("chunk-shared",)),
            ("relation", "rel-seed", 1, ("chunk-shared",)),
        ]

        chunk_store.subsets.clear()
        relation_only = await retriever.retrieve(
            question="How does Azure authentication work?", mode="relation"
        )
        assert relation_only.diagnostics.effective_routes == ("relation",)
        assert all(context.retrieval_paths == ("relation",) for context in relation_only.contexts)
        assert [entity.entity_id for entity in relation_only.entities] == ["ent-a", "ent-b"]
        assert all(call[1] == [1.0] * 1024 for call in chunk_store.subsets)

        chunk_store.subsets.clear()
        direct_only = await retriever.retrieve(
            question="How does Azure authentication work?", mode="direct"
        )
        assert direct_only.diagnostics.effective_routes == ("direct",)
        assert [context.chunk.chunk_id for context in direct_only.contexts] == ["chunk-shared"]
        assert direct_only.entities == () and direct_only.relations == ()
        assert not chunk_store.subsets

    asyncio.run(scenario())


def test_subset_failure_uses_deterministic_weighted_fallback() -> None:
    class Repository(FakeRepository):
        async def source_chunk_ids(
            self, *, kind: str, logical_ids: Sequence[str]
        ) -> dict[str, tuple[str, ...]]:
            values = {
                ("entity", "ent-a"): ("chunk-shared", "chunk-entity"),
                ("relation", "rel-neighbor"): ("chunk-shared", "chunk-neighbor"),
            }
            return {
                logical_id: values[(kind, logical_id)]
                for logical_id in logical_ids
                if (kind, logical_id) in values
            }

        async def graph_neighborhood(
            self,
            *,
            entity_ids: Sequence[str] = (),
            relation_ids: Sequence[str] = (),
        ) -> GraphNeighborhood:
            del relation_ids
            entity = ActiveGraphEntity("ent-a", "a", "A", None, "A", 1)
            relation = ActiveGraphRelation("rel-neighbor", "a", "b", (), "A-B", 1, 1)
            return GraphNeighborhood(
                seed_entities=(entity,) if entity_ids else (),
                seed_relations=(),
                incident_relations={"ent-a": (relation,)},
                endpoint_entities={},
                missing_entity_ids=(),
                missing_relation_ids=(),
            )

    class FailingSubsetStore(FakeStore):
        async def search_subset(self, **_: Any) -> Sequence[VectorSearchResult]:
            raise AsyncVectorStoreError("private collection details")

    async def scenario() -> None:
        retriever = MixedRetriever(
            repository=Repository(),  # type: ignore[arg-type]
            chunk_store=FailingSubsetStore("chunk", "unused"),  # type: ignore[arg-type]
            entity_store=FakeStore("entity", "ent-a"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "unused"),  # type: ignore[arg-type]
            embedding=FakeEmbedding(),
            keyword_model=FakeKeywordModel(),
            settings=RetrievalSettings(candidate_top_k=3, oversample_factor=1, candidate_cap=3),
        )

        result = await retriever.retrieve(
            question="How does Azure authentication work?", mode="entity"
        )

        assert [context.chunk.chunk_id for context in result.contexts] == [
            "chunk-shared",
            "chunk-entity",
            "chunk-neighbor",
        ]
        assert result.diagnostics.reasons == ("entity:chunk_selection:AsyncVectorStoreError",)
        assert result.diagnostics.degraded

    asyncio.run(scenario())


def test_graph_kill_switch_uses_legacy_mapping_without_neighborhood_or_subset() -> None:
    class Repository(FakeRepository):
        async def graph_neighborhood(self, **_: Any) -> GraphNeighborhood:
            raise AssertionError("kill switch must bypass graph expansion")

    class Store(FakeStore):
        async def search_subset(self, **_: Any) -> Sequence[VectorSearchResult]:
            raise AssertionError("kill switch must bypass subset search")

    async def scenario() -> None:
        result = await MixedRetriever(
            repository=Repository(),  # type: ignore[arg-type]
            chunk_store=Store("chunk", "unused"),  # type: ignore[arg-type]
            entity_store=Store("entity", "ent-1"),  # type: ignore[arg-type]
            relation_store=Store("relation", "unused"),  # type: ignore[arg-type]
            embedding=FakeEmbedding(),
            keyword_model=FakeKeywordModel(),
            settings=RetrievalSettings(
                candidate_top_k=1,
                oversample_factor=1,
                candidate_cap=1,
                graph_aware_enabled=False,
            ),
        ).retrieve(question="How does Azure authentication work?", mode="entity")

        assert [context.chunk.chunk_id for context in result.contexts] == ["chunk-entity"]
        assert result.entities == ()
        assert result.relations == ()
        assert result.contexts[0].graph_matches == ()

    asyncio.run(scenario())


def test_graph_expansion_failure_degrades_mix_without_mutating_active_state() -> None:
    class Repository(FakeRepository):
        def __init__(self) -> None:
            self.active_generation = "baseline"

        async def graph_neighborhood(self, **_: Any) -> GraphNeighborhood:
            raise RuntimeError("private SQL details")

    async def scenario() -> None:
        repository = Repository()
        result = await MixedRetriever(
            repository=repository,  # type: ignore[arg-type]
            chunk_store=FakeStore("chunk", "chunk-direct"),  # type: ignore[arg-type]
            entity_store=FakeStore("entity", "ent-1"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "rel-1"),  # type: ignore[arg-type]
            embedding=FakeEmbedding(),
            keyword_model=FakeKeywordModel(),
            settings=RetrievalSettings(candidate_top_k=1, oversample_factor=1, candidate_cap=1),
        ).retrieve(question="How does Azure authentication work?", mode="mix")

        assert [context.chunk.chunk_id for context in result.contexts] == ["chunk-direct"]
        assert result.diagnostics.effective_routes == ("direct",)
        assert result.diagnostics.reasons == (
            "entity:RuntimeError",
            "relation:RuntimeError",
        )
        assert repository.active_generation == "baseline"

    asyncio.run(scenario())


def test_direct_hybrid_rrf_combines_dense_sparse_and_preserves_method_diagnostics() -> None:
    class HybridStore(FakeStore):
        def __init__(self) -> None:
            super().__init__("chunk", "unused")

        async def search(self, **_: Any) -> Sequence[VectorSearchResult]:
            return (
                VectorSearchResult("chunk-a", "dense-a", 0.91, {}),
                VectorSearchResult("chunk-b", "dense-b", 0.80, {}),
            )

        async def search_sparse(self, **_: Any) -> Sequence[VectorSearchResult]:
            return (
                VectorSearchResult("chunk-c", "sparse-c", 8.0, {}),
                VectorSearchResult("chunk-b", "sparse-b", 3.0, {}),
            )

    async def scenario() -> None:
        runtime = FakeHybridRuntime()
        result = await MixedRetriever(
            repository=FakeRepository(),  # type: ignore[arg-type]
            chunk_store=HybridStore(),  # type: ignore[arg-type]
            entity_store=FakeStore("entity", "unused"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "unused"),  # type: ignore[arg-type]
            embedding=FakeEmbedding(),
            embedding_runtime=runtime,  # type: ignore[arg-type]
            keyword_model=FakeKeywordModel(),
            settings=RetrievalSettings(
                candidate_top_k=3,
                oversample_factor=1,
                candidate_cap=3,
                sparse_enabled=True,
                sparse_candidate_top_k=3,
            ),
        ).retrieve(question="How does Azure authentication work?", mode="direct")

        assert runtime.calls == [(("How does Azure authentication work?",), True)]
        assert [context.chunk.chunk_id for context in result.contexts] == [
            "chunk-b",
            "chunk-a",
            "chunk-c",
        ]
        assert result.contexts[0].duplicate_occurrences == 2
        assert [(item.method, item.record_id, item.rank) for item in result.vector_recall] == [
            ("dense", "chunk-a", 1),
            ("dense", "chunk-b", 2),
            ("sparse", "chunk-c", 1),
            ("sparse", "chunk-b", 2),
        ]
        assert all(item.rrf_contribution is not None for item in result.vector_recall)

    asyncio.run(scenario())


def test_direct_dense_profile_is_not_truncated_by_hybrid_rrf() -> None:
    class DisjointStore(FakeStore):
        async def search(self, **_: Any) -> Sequence[VectorSearchResult]:
            return (
                VectorSearchResult("chunk-dense-a", "dense-a", 0.91, {}),
                VectorSearchResult("chunk-dense-b", "dense-b", 0.80, {}),
            )

        async def search_sparse(self, **_: Any) -> Sequence[VectorSearchResult]:
            return (
                VectorSearchResult("chunk-sparse-a", "sparse-a", 8.0, {}),
                VectorSearchResult("chunk-sparse-b", "sparse-b", 7.0, {}),
            )

    async def retrieve(method: str):
        runtime = FakeHybridRuntime()
        result = await MixedRetriever(
            repository=FakeRepository(),  # type: ignore[arg-type]
            chunk_store=DisjointStore("chunk", "unused"),  # type: ignore[arg-type]
            entity_store=FakeStore("entity", "unused"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "unused"),  # type: ignore[arg-type]
            embedding=FakeEmbedding(),
            embedding_runtime=runtime,  # type: ignore[arg-type]
            keyword_model=FakeKeywordModel(),
            settings=RetrievalSettings(
                candidate_top_k=2,
                oversample_factor=1,
                candidate_cap=2,
                sparse_enabled=True,
                sparse_candidate_top_k=2,
            ),
        ).retrieve(
            question="How does Azure authentication work?",
            mode="direct",
            direct_method=method,  # type: ignore[arg-type]
        )
        return result, runtime

    async def scenario() -> None:
        hybrid, _ = await retrieve("hybrid")
        dense, runtime = await retrieve("dense")

        hybrid_ids = {context.chunk.chunk_id for context in hybrid.contexts}
        assert "chunk-dense-b" not in hybrid_ids
        assert [context.chunk.chunk_id for context in dense.contexts] == [
            "chunk-dense-a",
            "chunk-dense-b",
        ]
        assert runtime.calls == [(("How does Azure authentication work?",), False)]
        assert {item.method for item in dense.vector_recall} == {"dense"}

    asyncio.run(scenario())


def test_direct_sparse_profile_does_not_execute_dense_recall() -> None:
    class SparseIsolatedStore(FakeStore):
        async def search(self, **_: Any) -> Sequence[VectorSearchResult]:
            raise AssertionError("dense recall must not run")

        async def search_sparse(self, **_: Any) -> Sequence[VectorSearchResult]:
            return (VectorSearchResult("chunk-sparse", "sparse", 8.0, {}),)

    async def scenario() -> None:
        result = await MixedRetriever(
            repository=FakeRepository(),  # type: ignore[arg-type]
            chunk_store=SparseIsolatedStore("chunk", "unused"),  # type: ignore[arg-type]
            entity_store=FakeStore("entity", "unused"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "unused"),  # type: ignore[arg-type]
            embedding=FakeEmbedding(),
            embedding_runtime=FakeHybridRuntime(),  # type: ignore[arg-type]
            keyword_model=FakeKeywordModel(),
            settings=RetrievalSettings(
                candidate_top_k=1,
                oversample_factor=1,
                candidate_cap=1,
                sparse_enabled=True,
                sparse_candidate_top_k=1,
            ),
        ).retrieve(
            question="How does Azure authentication work?",
            mode="direct",
            direct_method="sparse",
        )

        assert [context.chunk.chunk_id for context in result.contexts] == ["chunk-sparse"]
        assert not result.diagnostics.degraded
        assert {item.method for item in result.vector_recall} == {"sparse"}

    asyncio.run(scenario())


def test_direct_hybrid_fails_open_for_one_method_and_closed_for_both() -> None:
    class SparseOnlyStore(FakeStore):
        async def search(self, **_: Any) -> Sequence[VectorSearchResult]:
            raise AsyncVectorStoreError("dense private failure")

        async def search_sparse(self, **_: Any) -> Sequence[VectorSearchResult]:
            return (VectorSearchResult("chunk-sparse", "sparse", 4.0, {}),)

    class MissingBothStore(SparseOnlyStore):
        async def search_sparse(self, **_: Any) -> Sequence[VectorSearchResult]:
            raise AsyncVectorStoreError("sparse private failure")

    async def build(store: FakeStore):
        return await MixedRetriever(
            repository=FakeRepository(),  # type: ignore[arg-type]
            chunk_store=store,  # type: ignore[arg-type]
            entity_store=FakeStore("entity", "unused"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "unused"),  # type: ignore[arg-type]
            embedding=FakeEmbedding(),
            embedding_runtime=FakeHybridRuntime(),  # type: ignore[arg-type]
            keyword_model=FakeKeywordModel(),
            settings=RetrievalSettings(
                candidate_top_k=1,
                oversample_factor=1,
                candidate_cap=1,
                sparse_enabled=True,
                sparse_candidate_top_k=1,
            ),
        ).retrieve(question="How does Azure authentication work?", mode="direct")

    async def scenario() -> None:
        sparse_only = await build(SparseOnlyStore("chunk", "unused"))
        assert [context.chunk.chunk_id for context in sparse_only.contexts] == ["chunk-sparse"]
        assert sparse_only.diagnostics.degraded
        assert sparse_only.diagnostics.reasons == ("direct_dense_unavailable",)

        with pytest.raises(RetrievalRouteUnavailableError) as caught:
            await build(MissingBothStore("chunk", "unused"))
        assert "private" not in str(caught.value)

    asyncio.run(scenario())


def test_bm25_sparse_backend_scores_chunks_without_bge_m3_sparse() -> None:
    class DenseStore(FakeStore):
        def __init__(self) -> None:
            super().__init__("chunk", "unused")

        async def search(self, **_: Any) -> Sequence[VectorSearchResult]:
            return (
                VectorSearchResult("chunk-a", "dense-a", 0.91, {}),
                VectorSearchResult("chunk-b", "dense-b", 0.80, {}),
            )

    async def scenario() -> None:
        repository = FakeRepository()
        repository.active_chunks = (
            ("chunk-b", "检索 模型 BGE-M3 稀疏"),
            ("chunk-c", "检索 召回 BM25"),
            ("chunk-d", "无关文本"),
        )
        runtime = FakeHybridRuntime()
        result = await MixedRetriever(
            repository=repository,  # type: ignore[arg-type]
            chunk_store=DenseStore(),  # type: ignore[arg-type]
            entity_store=FakeStore("entity", "unused"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "unused"),  # type: ignore[arg-type]
            embedding=FakeEmbedding(),
            embedding_runtime=runtime,  # type: ignore[arg-type]
            keyword_model=FakeKeywordModel(),
            bm25_scorer=AsyncBm25Scorer(repository),  # type: ignore[arg-type]
            settings=RetrievalSettings(
                candidate_top_k=3,
                oversample_factor=1,
                candidate_cap=3,
                sparse_enabled=True,
                sparse_backend="bm25",
                sparse_candidate_top_k=3,
            ),
        ).retrieve(question="检索 BM25", mode="direct")

        # BM25 backend must not request a BGE-M3 sparse query vector.
        assert runtime.calls == [(("检索 BM25",), False)]
        sparse_recall = [item for item in result.vector_recall if item.method == "sparse"]
        assert {item.record_id for item in sparse_recall} == {"chunk-c", "chunk-b"}
        # chunk-c contains both query terms and outranks chunk-b.
        assert sparse_recall[0].record_id == "chunk-c"
        assert sparse_recall[0].rank == 1
        assert all(item.rrf_contribution is not None for item in sparse_recall)

    asyncio.run(scenario())


def test_bm25_sparse_backend_without_scorer_degrades_to_dense_only() -> None:
    class DenseStore(FakeStore):
        def __init__(self) -> None:
            super().__init__("chunk", "chunk-a")

        async def search(self, **_: Any) -> Sequence[VectorSearchResult]:
            return (VectorSearchResult("chunk-a", "dense-a", 0.91, {}),)

    async def scenario() -> None:
        repository = FakeRepository()
        runtime = FakeHybridRuntime()
        result = await MixedRetriever(
            repository=repository,  # type: ignore[arg-type]
            chunk_store=DenseStore(),  # type: ignore[arg-type]
            entity_store=FakeStore("entity", "unused"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "unused"),  # type: ignore[arg-type]
            embedding=FakeEmbedding(),
            embedding_runtime=runtime,  # type: ignore[arg-type]
            keyword_model=FakeKeywordModel(),
            bm25_scorer=None,  # not wired: simulates missing jieba/scorer
            settings=RetrievalSettings(
                candidate_top_k=3,
                oversample_factor=1,
                candidate_cap=3,
                sparse_enabled=True,
                sparse_backend="bm25",
                sparse_candidate_top_k=3,
            ),
        ).retrieve(question="检索 BM25", mode="direct")

        assert result.diagnostics.degraded
        assert "direct_bm25_tokenizer_unavailable" in result.diagnostics.reasons
        sparse_recall = [item for item in result.vector_recall if item.method == "sparse"]
        assert sparse_recall == []
        assert [item.record_id for item in result.vector_recall if item.method == "dense"] == [
            "chunk-a"
        ]

    asyncio.run(scenario())
