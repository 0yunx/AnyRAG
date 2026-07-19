"""Mixed retrieval tests prove one keyword call and one embedding batch."""

import asyncio
from typing import Any, Sequence

from backend.persistence.graph_repository import AuthoritativeChunk
import pytest

from backend.retrievers.mixed_retriever import (
    MixedRetriever,
    RetrievalRouteUnavailableError,
    RetrievalSettings,
)
from backend.vector_store.contracts import (
    AsyncVectorStoreError,
    VectorCollectionIdentity,
    VectorSearchResult,
)


class FakeRepository:
    workspace_id = "default"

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


class MissingCollectionStore(FakeStore):
    async def search(self, **_: Any) -> Sequence[VectorSearchResult]:
        raise AsyncVectorStoreError("private collection path")


class FakeEmbedding:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    async def embed_texts(self, *, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        self.calls.append(tuple(texts))
        return tuple([float(index)] * 1024 for index, _ in enumerate(texts))


class FakeKeywordModel:
    def __init__(self) -> None:
        self.calls = 0

    async def extract_keywords(self, question: str) -> str:
        self.calls += 1
        assert question == "How does Azure authentication work?"
        return '{"low_level_keywords":["Azure"],"high_level_keywords":["cloud authentication"]}'


class FailingKeywordModel:
    async def extract_keywords(self, question: str) -> str:
        del question
        raise RuntimeError("provider unavailable")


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
        retriever = MixedRetriever(
            repository=FakeRepository(),  # type: ignore[arg-type]
            chunk_store=FakeStore("chunk", "chunk-direct"),  # type: ignore[arg-type]
            entity_store=FakeStore("entity", "ent-1"),  # type: ignore[arg-type]
            relation_store=FakeStore("relation", "rel-1"),  # type: ignore[arg-type]
            embedding=embedding,
            keyword_model=FailingKeywordModel(),
            settings=RetrievalSettings(candidate_top_k=1, oversample_factor=1, candidate_cap=1),
        )
        result = await retriever.retrieve(question="question", mode="mix")
        assert result.diagnostics.degraded
        assert result.diagnostics.effective_routes == ("direct",)
        assert result.diagnostics.reasons == ("keyword_model:RuntimeError",)
        assert embedding.calls == [("question",)]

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
