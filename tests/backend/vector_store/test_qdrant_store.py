"""Qdrant adapter tests use the deterministic local client without network access."""

import asyncio
from typing import Any

import pytest
from qdrant_client import QdrantClient

from backend.vector_store.contracts import (
    VectorCollectionCompatibilityError,
    VectorCollectionIdentity,
    VectorDimensionError,
    VectorRecord,
)
from backend.vector_store.qdrant_store import build_qdrant_store


def _record(
    physical_id: str,
    *,
    workspace_id: str = "workspace-a",
    logical_id: str = "entity-1",
    vector: tuple[float, ...] = (1.0, 0.0, 0.0, 0.0),
) -> VectorRecord:
    return VectorRecord(
        record_id=logical_id,
        physical_id=physical_id,
        workspace_id=workspace_id,
        content=f"content:{physical_id}",
        embedding=vector,
        metadata={"source_ids": ["chunk-1", "chunk-2"]},
    )


def _identity() -> VectorCollectionIdentity:
    return VectorCollectionIdentity(
        "entities",
        "entity",
        schema_version="source-vector-v1",
        embedding_dimension=4,
    )


def test_qdrant_round_trip_filters_workspaces_and_preserves_physical_versions() -> None:
    async def scenario() -> None:
        client = QdrantClient(":memory:")
        store = build_qdrant_store(identity=_identity(), client=client)
        try:
            await store.upsert(
                (
                    _record("physical-a1"),
                    _record("physical-a2"),
                    _record("physical-b1", workspace_id="workspace-b"),
                    _record("physical-other", logical_id="entity-2"),
                )
            )

            matches = await store.get_by_ids(
                record_ids=("entity-1",), workspace_id="workspace-a"
            )
            assert [match.physical_id for match in matches] == [
                "physical-a1",
                "physical-a2",
            ]
            assert all(match.metadata["workspace_id"] == "workspace-a" for match in matches)

            searched = await store.search(
                query_embedding=(1.0, 0.0, 0.0, 0.0),
                workspace_id="workspace-a",
                top_k=10,
            )
            assert {match.physical_id for match in searched} == {
                "physical-a1",
                "physical-a2",
                "physical-other",
            }
            subset = await store.search_subset(
                query_embedding=(1.0, 0.0, 0.0, 0.0),
                workspace_id="workspace-a",
                record_ids=("entity-2",),
                top_k=10,
            )
            assert [match.physical_id for match in subset] == ["physical-other"]

            await store.delete_physical_ids(("physical-a1",))
            assert [
                match.physical_id
                for match in await store.get_by_ids(
                    record_ids=("entity-1",), workspace_id="workspace-a"
                )
            ] == ["physical-a2"]
            await store.delete(record_ids=("entity-1",), workspace_id="workspace-a")
            assert await store.get_by_ids(
                record_ids=("entity-1",), workspace_id="workspace-a"
            ) == ()
            assert await store.get_by_ids(
                record_ids=("entity-1",), workspace_id="workspace-b"
            )
        finally:
            client.close()

    asyncio.run(scenario())


def test_qdrant_rejects_incompatible_collection_and_malformed_vector() -> None:
    client = QdrantClient(":memory:")
    identity = _identity()
    client.create_collection(
        identity.physical_name,
        vectors_config={"other": {"size": 4, "distance": "Cosine"}},
    )
    try:
        with pytest.raises(VectorCollectionCompatibilityError):
            build_qdrant_store(identity=identity, client=client)
    finally:
        client.close()

    async def malformed() -> None:
        local = QdrantClient(":memory:")
        store = build_qdrant_store(identity=identity, client=local)
        try:
            with pytest.raises(VectorDimensionError):
                await store.upsert((_record("bad", vector=(1.0,)),))
        finally:
            local.close()

    asyncio.run(malformed())


class RecordingClient:
    def __init__(self) -> None:
        self.created: dict[str, Any] | None = None
        self.indexes: list[tuple[str, object]] = []

    def collection_exists(self, name: str) -> bool:
        del name
        return False

    def create_collection(self, **kwargs: Any) -> bool:
        self.created = kwargs
        return True

    def create_payload_index(self, **kwargs: Any) -> None:
        self.indexes.append((kwargs["field_name"], kwargs["field_schema"]))


def test_qdrant_builder_creates_identity_metadata_and_keyword_indexes() -> None:
    client = RecordingClient()
    identity = _identity()

    build_qdrant_store(identity=identity, client=client)  # type: ignore[arg-type]

    assert client.created is not None
    assert client.created["collection_name"] == identity.physical_name
    assert client.created["metadata"] == {
        "schema_version": "source-vector-v1",
        "vector_kind": "entity",
        "embedding_protocol": "openai-compatible-v1",
        "embedding_model": "BAAI/bge-m3",
        "embedding_dimension": 4,
        "metric": "cosine",
    }
    assert [name for name, _schema in client.indexes] == ["workspace_id", "logical_id"]
