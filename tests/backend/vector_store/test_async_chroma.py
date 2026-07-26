"""Async vector adapter tests use a deterministic in-memory collection fake."""

import asyncio
from typing import Any

import pytest

from backend.vector_store.async_chroma import AsyncChromaVectorStore
from backend.vector_store.contracts import (
    VectorCollectionIdentity,
    VectorDimensionError,
    VectorRecord,
)


class FakeCollection:
    def __init__(self) -> None:
        self.upserted: dict[str, Any] | None = None
        self.query_args: dict[str, Any] | None = None
        self.deleted: dict[str, Any] | None = None

    def upsert(self, **kwargs: Any) -> None:
        self.upserted = kwargs

    def query(self, **kwargs: Any) -> dict[str, Any]:
        self.query_args = kwargs
        return {
            "ids": [["default:ent-1:1"]],
            "metadatas": [[{"logical_id": "ent-1", "workspace_id": "default"}]],
            "distances": [[0.25]],
        }

    def get(self, **_: Any) -> dict[str, Any]:
        return {
            "ids": ["default:ent-1:1"],
            "metadatas": [{"logical_id": "ent-1", "workspace_id": "default"}],
        }

    def delete(self, **kwargs: Any) -> None:
        self.deleted = kwargs


def test_source_vector_schema_uses_an_isolated_deterministic_collection_name() -> None:
    legacy = VectorCollectionIdentity("chunks", "chunk")
    source = VectorCollectionIdentity(
        "chunks", "chunk", schema_version="source-vector-v1"
    )
    same = VectorCollectionIdentity(
        "chunks", "chunk", schema_version="source-vector-v1"
    )
    entity = VectorCollectionIdentity(
        "chunks", "entity", schema_version="source-vector-v1"
    )

    assert legacy.physical_name == "chunks"
    assert source.physical_name == same.physical_name
    assert source.physical_name.startswith("chunks_chunk_")
    assert source.physical_name != entity.physical_name


def test_precomputed_vector_is_written_and_searched_without_embedding_callback() -> None:
    async def scenario() -> None:
        collection = FakeCollection()
        store = AsyncChromaVectorStore(
            collection=collection,
            identity=VectorCollectionIdentity("entities-v1", "entity"),
            source_metadata_limit=2,
        )
        vector = [0.0] * 1024
        await store.upsert(
            [
                VectorRecord(
                    record_id="ent-1",
                    physical_id="default:ent-1:1",
                    workspace_id="default",
                    content="Azure\nCloud platform",
                    embedding=vector,
                    metadata={"source_ids": ["c1", "c2", "c3"]},
                )
            ]
        )
        assert collection.upserted is not None
        metadata = collection.upserted["metadatas"][0]
        assert metadata["source_count"] == 3
        assert metadata["sources_truncated"] is True
        assert metadata["source_ids"] == '["c1","c2"]'

        results = await store.search(
            query_embedding=vector, workspace_id="default", top_k=3
        )
        assert len(results) == 1 and results[0].score == 0.75
        assert collection.query_args is not None
        assert collection.query_args["query_embeddings"] == [vector]
        await store.delete(record_ids=["ent-1"], workspace_id="default")
        assert collection.deleted == {
            "where": {
                "$and": [
                    {"workspace_id": "default"},
                    {"logical_id": {"$in": ["ent-1"]}},
                ]
            }
        }

    asyncio.run(scenario())


def test_subset_search_uses_workspace_and_logical_id_filter() -> None:
    async def scenario() -> None:
        collection = FakeCollection()
        store = AsyncChromaVectorStore(
            collection=collection,
            identity=VectorCollectionIdentity("chunks-v1", "chunk"),
        )
        vector = [0.0] * 1024

        assert await store.search_subset(
            query_embedding=vector,
            workspace_id="workspace-a",
            record_ids=[],
            top_k=2,
        ) == ()
        assert collection.query_args is None

        results = await store.search_subset(
            query_embedding=vector,
            workspace_id="workspace-a",
            record_ids=["chunk-2", "chunk-1", "chunk-2"],
            top_k=2,
        )

        assert [result.record_id for result in results] == ["ent-1"]
        assert collection.query_args == {
            "query_embeddings": [vector],
            "n_results": 2,
            "where": {
                "$and": [
                    {"workspace_id": "workspace-a"},
                    {"logical_id": {"$in": ["chunk-2", "chunk-1"]}},
                ]
            },
            "include": ["metadatas", "distances"],
        }

        with pytest.raises(VectorDimensionError):
            await store.search_subset(
                query_embedding=[0.0],
                workspace_id="workspace-a",
                record_ids=["chunk-1"],
                top_k=1,
            )

    asyncio.run(scenario())

