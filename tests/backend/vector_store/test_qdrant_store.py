"""Qdrant adapter tests use the deterministic local client without network access."""

import asyncio
from typing import Any

import pytest
from qdrant_client import QdrantClient

from backend.core.contracts import BGE_M3_MODEL_REVISION
from backend.embeddings.contracts import SparseEmbedding
from backend.vector_store.contracts import (
    AsyncVectorStoreError,
    VectorCollectionCompatibilityError,
    VectorCollectionIdentity,
    VectorDimensionError,
    VectorKind,
    VectorRecord,
)
from backend.vector_store.qdrant_store import build_qdrant_store


def _record(
    physical_id: str,
    *,
    workspace_id: str = "workspace-a",
    logical_id: str = "entity-1",
    vector: tuple[float, ...] = (1.0, 0.0, 0.0, 0.0),
    sparse: SparseEmbedding | None = None,
) -> VectorRecord:
    return VectorRecord(
        record_id=logical_id,
        physical_id=physical_id,
        workspace_id=workspace_id,
        content=f"content:{physical_id}",
        embedding=vector,
        sparse_embedding=sparse,
        metadata={"source_ids": ["chunk-1", "chunk-2"]},
    )


def _identity() -> VectorCollectionIdentity:
    return VectorCollectionIdentity(
        "entities",
        "entity",
        schema_version="source-vector-v1",
        embedding_dimension=4,
    )


def _v2_identity(kind: VectorKind = "chunk") -> VectorCollectionIdentity:
    return VectorCollectionIdentity(
        f"{kind}s-v2",
        kind,
        schema_version="source-vector-v2",
        embedding_protocol="flagembedding-bge-m3-v1",
        embedding_dimension=4,
        vector_profile=("named-dense-sparse-v2" if kind == "chunk" else "named-dense-v2"),
        embedding_revision=BGE_M3_MODEL_REVISION,
        sparse_protocol="bge-m3-lexical-weights-v1" if kind == "chunk" else None,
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

            matches = await store.get_by_ids(record_ids=("entity-1",), workspace_id="workspace-a")
            assert [match.physical_id for match in matches] == [
                "physical-a1",
                "physical-a2",
            ]
            assert all(match.metadata["workspace_id"] == "workspace-a" for match in matches)
            assert await store.count_workspace("workspace-a") == 3
            assert await store.count_workspace("workspace-b") == 1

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
            assert (
                await store.get_by_ids(record_ids=("entity-1",), workspace_id="workspace-a") == ()
            )
            assert await store.get_by_ids(record_ids=("entity-1",), workspace_id="workspace-b")
            assert await store.count_workspace("workspace-a") == 1
            await store.delete_workspace("workspace-a")
            assert await store.count_workspace("workspace-a") == 0
            assert await store.count_workspace("workspace-b") == 1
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


def test_qdrant_v2_chunk_round_trip_searches_named_dense_and_sparse() -> None:
    async def scenario() -> None:
        client = QdrantClient(":memory:")
        store = build_qdrant_store(identity=_v2_identity(), client=client)
        try:
            await store.upsert(
                (
                    _record(
                        "physical-a",
                        logical_id="chunk-a",
                        vector=(1.0, 0.0, 0.0, 0.0),
                        sparse=SparseEmbedding((10,), (2.0,)),
                    ),
                    _record(
                        "physical-b",
                        logical_id="chunk-b",
                        vector=(0.0, 1.0, 0.0, 0.0),
                        sparse=SparseEmbedding((20,), (3.0,)),
                    ),
                    _record(
                        "physical-other-workspace",
                        workspace_id="workspace-b",
                        logical_id="chunk-c",
                        vector=(1.0, 0.0, 0.0, 0.0),
                        sparse=SparseEmbedding((10,), (9.0,)),
                    ),
                )
            )

            dense = await store.search(
                query_embedding=(1.0, 0.0, 0.0, 0.0),
                workspace_id="workspace-a",
                top_k=2,
            )
            sparse = await store.search_sparse(
                query_embedding=SparseEmbedding((20,), (1.0,)),
                workspace_id="workspace-a",
                top_k=2,
            )
            subset = await store.search_sparse_subset(
                query_embedding=SparseEmbedding((10,), (1.0,)),
                workspace_id="workspace-a",
                record_ids=("chunk-a",),
                top_k=2,
            )

            assert dense[0].record_id == "chunk-a"
            assert [item.record_id for item in sparse] == ["chunk-b"]
            assert sparse[0].score == 3.0
            assert [item.record_id for item in subset] == ["chunk-a"]
        finally:
            client.close()

    asyncio.run(scenario())


def test_qdrant_v2_builder_uses_exact_named_vector_schema_without_idf() -> None:
    client = RecordingClient()
    identity = _v2_identity()

    build_qdrant_store(identity=identity, client=client)  # type: ignore[arg-type]

    assert client.created is not None
    assert set(client.created["vectors_config"]) == {"dense"}
    assert set(client.created["sparse_vectors_config"]) == {"sparse"}
    sparse = client.created["sparse_vectors_config"]["sparse"]
    assert sparse.modifier is None
    assert sparse.index.on_disk is True
    assert client.created["metadata"]["embedding_revision"] == BGE_M3_MODEL_REVISION
    assert client.created["metadata"]["sparse_protocol"] == "bge-m3-lexical-weights-v1"


def test_qdrant_v2_rejects_missing_or_malformed_sparse_records() -> None:
    async def scenario() -> None:
        client = QdrantClient(":memory:")
        chunk_store = build_qdrant_store(identity=_v2_identity(), client=client)
        entity_store = build_qdrant_store(identity=_v2_identity("entity"), client=client)
        try:
            with pytest.raises(AsyncVectorStoreError, match="require sparse"):
                await chunk_store.upsert((_record("missing", logical_id="chunk"),))
            with pytest.raises(VectorDimensionError):
                await chunk_store.upsert(
                    (
                        _record(
                            "bad",
                            logical_id="chunk",
                            sparse=SparseEmbedding((2, 1), (1.0, 1.0)),
                        ),
                    )
                )
            with pytest.raises(AsyncVectorStoreError, match="dense-only"):
                await entity_store.upsert(
                    (_record("entity", sparse=SparseEmbedding((1,), (1.0,))),)
                )
        finally:
            client.close()

    asyncio.run(scenario())
