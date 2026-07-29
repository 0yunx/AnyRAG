"""Qdrant implementation of the project-owned asynchronous vector-store port."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Mapping, Sequence
from uuid import NAMESPACE_URL, UUID, uuid5

from qdrant_client import QdrantClient
from qdrant_client.http import models

from backend.vector_store.contracts import (
    AsyncVectorStoreError,
    MetadataValue,
    SourceMetadataPolicy,
    VectorCollectionCompatibilityError,
    VectorCollectionIdentity,
    VectorRecord,
    VectorSearchResult,
    safe_vector_metadata,
    validate_sparse_vector,
    validate_vector,
)
from backend.embeddings.contracts import SparseEmbedding


def qdrant_point_id(physical_id: str) -> UUID:
    """Map an opaque project physical ID to a stable Qdrant-compatible UUID."""
    return uuid5(NAMESPACE_URL, f"anyrag-vector:{physical_id}")


def qdrant_collection_metadata(identity: VectorCollectionIdentity) -> dict[str, object]:
    metadata: dict[str, object] = {
        "schema_version": identity.schema_version,
        "vector_kind": identity.kind,
        "embedding_protocol": identity.embedding_protocol,
        "embedding_model": identity.embedding_model,
        "embedding_dimension": identity.embedding_dimension,
        "metric": identity.metric,
    }
    if identity.schema_version == "source-vector-v2":
        metadata.update(
            {
                "vector_profile": identity.vector_profile,
                "dense_vector_name": identity.dense_vector_name,
                "sparse_vector_name": identity.sparse_vector_name or "",
                "embedding_revision": identity.embedding_revision,
                "sparse_protocol": identity.sparse_protocol or "",
                "dense_normalized": identity.dense_normalized,
            }
        )
    return metadata


def _distance(identity: VectorCollectionIdentity) -> models.Distance:
    if identity.metric != "cosine":
        raise VectorCollectionCompatibilityError(
            f"Qdrant does not support configured metric {identity.metric!r}."
        )
    return models.Distance.COSINE


def _validate_identity(identity: VectorCollectionIdentity) -> None:
    if not identity.name.strip() or not identity.schema_version.strip():
        raise VectorCollectionCompatibilityError("Qdrant collection identity must not be blank.")
    if identity.embedding_dimension < 1:
        raise VectorCollectionCompatibilityError(
            "Qdrant collection embedding dimension must be positive."
        )
    _distance(identity)
    if identity.schema_version == "source-vector-v2":
        if not identity.embedding_revision:
            raise VectorCollectionCompatibilityError(
                "Qdrant v2 collection identity requires an embedding revision."
            )
        expected_profile = "named-dense-sparse-v2" if identity.kind == "chunk" else "named-dense-v2"
        if identity.vector_profile != expected_profile:
            raise VectorCollectionCompatibilityError(
                "Qdrant v2 collection has an invalid vector profile for its kind."
            )
        if identity.kind == "chunk" and not identity.sparse_protocol:
            raise VectorCollectionCompatibilityError(
                "Qdrant v2 Chunk identity requires a learned sparse protocol."
            )
    elif identity.vector_profile != "unnamed-dense-v1":
        raise VectorCollectionCompatibilityError(
            "Named vector profiles require the Qdrant v2 schema."
        )


def _validate_v2_vectors(
    vectors: object, sparse_vectors: object, identity: VectorCollectionIdentity
) -> None:
    if not isinstance(vectors, Mapping) or set(vectors) != {"dense"}:
        raise VectorCollectionCompatibilityError(
            f"Collection {identity.physical_name!r} does not have the exact named dense vector."
        )
    dense = vectors["dense"]
    if (
        not isinstance(dense, models.VectorParams)
        or dense.size != identity.embedding_dimension
        or dense.distance != _distance(identity)
    ):
        raise VectorCollectionCompatibilityError(
            f"Collection {identity.physical_name!r} has incompatible dense vector configuration."
        )
    expected_sparse = {"sparse"} if identity.kind == "chunk" else set()
    if not isinstance(sparse_vectors, Mapping) or set(sparse_vectors) != expected_sparse:
        raise VectorCollectionCompatibilityError(
            f"Collection {identity.physical_name!r} has incompatible sparse vector names."
        )
    if identity.kind == "chunk":
        sparse = sparse_vectors["sparse"]
        if not isinstance(sparse, models.SparseVectorParams) or sparse.modifier is not None:
            raise VectorCollectionCompatibilityError(
                f"Collection {identity.physical_name!r} has incompatible learned sparse settings."
            )
        if sparse.index is None or sparse.index.on_disk is not True:
            raise VectorCollectionCompatibilityError(
                f"Collection {identity.physical_name!r} must keep its sparse index on disk."
            )


def validate_qdrant_collection(
    client: QdrantClient,
    identity: VectorCollectionIdentity,
) -> bool:
    """Validate an existing target without creating or mutating it."""
    _validate_identity(identity)
    if not client.collection_exists(identity.physical_name):
        return False
    info = client.get_collection(identity.physical_name)
    vectors = info.config.params.vectors
    if identity.schema_version == "source-vector-v2":
        _validate_v2_vectors(vectors, info.config.params.sparse_vectors, identity)
    else:
        if not isinstance(vectors, models.VectorParams):
            raise VectorCollectionCompatibilityError(
                f"Collection {identity.physical_name!r} does not use one unnamed dense vector."
            )
        if vectors.size != identity.embedding_dimension or vectors.distance != _distance(identity):
            raise VectorCollectionCompatibilityError(
                f"Collection {identity.physical_name!r} has incompatible vector configuration."
            )
    actual_metadata = info.config.metadata or {}
    expected_metadata = qdrant_collection_metadata(identity)
    if any(actual_metadata.get(key) != value for key, value in expected_metadata.items()):
        raise VectorCollectionCompatibilityError(
            f"Collection {identity.physical_name!r} has incompatible immutable metadata."
        )
    return True


def ensure_qdrant_collection(
    client: QdrantClient,
    identity: VectorCollectionIdentity,
) -> None:
    """Create or validate a collection, then ensure mandatory keyword indexes."""
    try:
        exists = validate_qdrant_collection(client, identity)
        if not exists:
            if identity.schema_version == "source-vector-v2":
                sparse_config = (
                    {
                        "sparse": models.SparseVectorParams(
                            index=models.SparseIndexParams(on_disk=True),
                            modifier=None,
                        )
                    }
                    if identity.kind == "chunk"
                    else {}
                )
                client.create_collection(
                    collection_name=identity.physical_name,
                    vectors_config={
                        "dense": models.VectorParams(
                            size=identity.embedding_dimension,
                            distance=_distance(identity),
                        )
                    },
                    sparse_vectors_config=sparse_config,
                    metadata=qdrant_collection_metadata(identity),
                )
            else:
                client.create_collection(
                    collection_name=identity.physical_name,
                    vectors_config=models.VectorParams(
                        size=identity.embedding_dimension,
                        distance=_distance(identity),
                    ),
                    metadata=qdrant_collection_metadata(identity),
                )
        for field_name in ("workspace_id", "logical_id"):
            client.create_payload_index(
                collection_name=identity.physical_name,
                field_name=field_name,
                field_schema=models.PayloadSchemaType.KEYWORD,
                wait=True,
            )
    except VectorCollectionCompatibilityError:
        raise
    except Exception as error:
        raise AsyncVectorStoreError("Qdrant collection initialization failed.") from error


def _logical_filter(*, workspace_id: str, record_ids: Sequence[str] = ()) -> models.Filter:
    if not workspace_id.strip():
        raise AsyncVectorStoreError("Vector workspace ID must not be blank.")
    must: list[models.Condition] = [
        models.FieldCondition(
            key="workspace_id",
            match=models.MatchValue(value=workspace_id),
        )
    ]
    if record_ids:
        must.append(
            models.FieldCondition(
                key="logical_id",
                match=models.MatchAny(any=list(dict.fromkeys(record_ids))),
            )
        )
    return models.Filter(must=must)


@dataclass
class QdrantVectorStore:
    client: QdrantClient
    identity: VectorCollectionIdentity
    source_metadata_limit: int = 200
    source_metadata_policy: SourceMetadataPolicy = "KEEP"

    def _payload(self, record: VectorRecord) -> dict[str, Any]:
        metadata = safe_vector_metadata(
            record.metadata,
            source_limit=self.source_metadata_limit,
            source_policy=self.source_metadata_policy,
        )
        return {
            **metadata,
            "content": record.content,
            "logical_id": record.record_id,
            "physical_id": record.physical_id,
            "workspace_id": record.workspace_id,
        }

    @staticmethod
    def _result(point: object, *, clamp_score: bool = True) -> VectorSearchResult:
        payload = getattr(point, "payload", None)
        if not isinstance(payload, Mapping):
            raise AsyncVectorStoreError("Qdrant returned a vector without payload metadata.")
        logical_id = payload.get("logical_id")
        physical_id = payload.get("physical_id")
        if not isinstance(logical_id, str) or not isinstance(physical_id, str):
            raise AsyncVectorStoreError("Qdrant returned malformed vector identity metadata.")
        metadata: dict[str, MetadataValue] = {
            key: value
            for key, value in payload.items()
            if key != "content" and isinstance(value, (str, int, float, bool))
        }
        raw_score = getattr(point, "score", 0.0)
        score = float(raw_score) if isinstance(raw_score, (float, int)) else 0.0
        if clamp_score:
            score = max(-1.0, min(1.0, score))
        dense_embedding: tuple[float, ...] | None = None
        sparse_embedding: SparseEmbedding | None = None
        raw_vector = getattr(point, "vector", None)
        if isinstance(raw_vector, Mapping):
            raw_dense = raw_vector.get("dense")
            if isinstance(raw_dense, Sequence):
                dense_embedding = tuple(float(value) for value in raw_dense)
            raw_sparse = raw_vector.get("sparse")
            if isinstance(raw_sparse, models.SparseVector):
                sparse_embedding = SparseEmbedding(
                    indices=tuple(raw_sparse.indices),
                    values=tuple(raw_sparse.values),
                )
        elif isinstance(raw_vector, Sequence):
            dense_embedding = tuple(float(value) for value in raw_vector)
        return VectorSearchResult(
            record_id=logical_id,
            physical_id=physical_id,
            score=score,
            metadata=metadata,
            embedding=dense_embedding,
            sparse_embedding=sparse_embedding,
        )

    async def ping(self) -> None:
        try:
            await asyncio.to_thread(self.client.get_collection, self.identity.physical_name)
        except Exception as error:
            raise AsyncVectorStoreError("Qdrant collection health check failed.") from error

    async def count_workspace(self, workspace_id: str) -> int:
        """Return the exact number of physical points owned by one workspace."""
        try:
            result = await asyncio.to_thread(
                self.client.count,
                collection_name=self.identity.physical_name,
                count_filter=_logical_filter(workspace_id=workspace_id),
                exact=True,
            )
            return int(result.count)
        except AsyncVectorStoreError:
            raise
        except Exception as error:
            raise AsyncVectorStoreError("Qdrant vector count failed.") from error

    async def upsert(self, records: Sequence[VectorRecord]) -> None:
        if not records:
            return
        points: list[models.PointStruct] = []
        for record in records:
            validate_vector(
                record.embedding,
                expected_dimension=self.identity.embedding_dimension,
            )
            if not record.record_id or not record.physical_id or not record.workspace_id:
                raise AsyncVectorStoreError("Vector identity fields must not be blank.")
            if self.identity.vector_profile == "named-dense-sparse-v2":
                if record.sparse_embedding is None:
                    raise AsyncVectorStoreError("Qdrant v2 Chunk records require sparse vectors.")
                validate_sparse_vector(record.sparse_embedding)
                vector: models.VectorStruct = {
                    "dense": list(record.embedding),
                    "sparse": models.SparseVector(
                        indices=list(record.sparse_embedding.indices),
                        values=list(record.sparse_embedding.values),
                    ),
                }
            elif self.identity.vector_profile == "named-dense-v2":
                if record.sparse_embedding is not None:
                    raise AsyncVectorStoreError("Qdrant v2 graph records must remain dense-only.")
                vector = {"dense": list(record.embedding)}
            else:
                if record.sparse_embedding is not None:
                    raise AsyncVectorStoreError("Qdrant v1 records cannot contain sparse vectors.")
                vector = list(record.embedding)
            points.append(
                models.PointStruct(
                    id=qdrant_point_id(record.physical_id),
                    vector=vector,
                    payload=self._payload(record),
                )
            )
        try:
            await asyncio.to_thread(
                self.client.upsert,
                collection_name=self.identity.physical_name,
                points=points,
                wait=True,
            )
        except Exception as error:
            raise AsyncVectorStoreError("Qdrant could not upsert vector records.") from error

    async def search(
        self,
        *,
        query_embedding: Sequence[float],
        workspace_id: str,
        top_k: int,
    ) -> Sequence[VectorSearchResult]:
        return await self._search(
            query_embedding=query_embedding,
            workspace_id=workspace_id,
            record_ids=(),
            top_k=top_k,
        )

    async def search_subset(
        self,
        *,
        query_embedding: Sequence[float],
        workspace_id: str,
        record_ids: Sequence[str],
        top_k: int,
    ) -> Sequence[VectorSearchResult]:
        if not record_ids:
            return ()
        return await self._search(
            query_embedding=query_embedding,
            workspace_id=workspace_id,
            record_ids=record_ids,
            top_k=top_k,
        )

    async def _search(
        self,
        *,
        query_embedding: Sequence[float],
        workspace_id: str,
        record_ids: Sequence[str],
        top_k: int,
    ) -> Sequence[VectorSearchResult]:
        validate_vector(
            query_embedding,
            expected_dimension=self.identity.embedding_dimension,
        )
        if top_k < 1:
            raise AsyncVectorStoreError("Vector search top_k must be positive.")
        query_filter = _logical_filter(workspace_id=workspace_id, record_ids=record_ids)
        try:
            response = await asyncio.to_thread(
                self.client.query_points,
                collection_name=self.identity.physical_name,
                query=list(query_embedding),
                using=self.identity.dense_vector_name,
                query_filter=query_filter,
                limit=top_k,
                with_payload=True,
                with_vectors=False,
            )
            return tuple(self._result(point) for point in response.points)
        except AsyncVectorStoreError:
            raise
        except Exception as error:
            raise AsyncVectorStoreError("Qdrant vector search failed.") from error

    async def search_sparse(
        self,
        *,
        query_embedding: SparseEmbedding,
        workspace_id: str,
        top_k: int,
    ) -> Sequence[VectorSearchResult]:
        return await self._search_sparse(
            query_embedding=query_embedding,
            workspace_id=workspace_id,
            record_ids=(),
            top_k=top_k,
        )

    async def search_sparse_subset(
        self,
        *,
        query_embedding: SparseEmbedding,
        workspace_id: str,
        record_ids: Sequence[str],
        top_k: int,
    ) -> Sequence[VectorSearchResult]:
        if not record_ids:
            return ()
        return await self._search_sparse(
            query_embedding=query_embedding,
            workspace_id=workspace_id,
            record_ids=record_ids,
            top_k=top_k,
        )

    async def _search_sparse(
        self,
        *,
        query_embedding: SparseEmbedding,
        workspace_id: str,
        record_ids: Sequence[str],
        top_k: int,
    ) -> Sequence[VectorSearchResult]:
        if self.identity.vector_profile != "named-dense-sparse-v2":
            raise AsyncVectorStoreError("This Qdrant collection has no learned sparse vector.")
        validate_sparse_vector(query_embedding)
        if top_k < 1:
            raise AsyncVectorStoreError("Vector search top_k must be positive.")
        query_filter = _logical_filter(workspace_id=workspace_id, record_ids=record_ids)
        try:
            response = await asyncio.to_thread(
                self.client.query_points,
                collection_name=self.identity.physical_name,
                query=models.SparseVector(
                    indices=list(query_embedding.indices),
                    values=list(query_embedding.values),
                ),
                using="sparse",
                query_filter=query_filter,
                limit=top_k,
                with_payload=True,
                with_vectors=False,
            )
            return tuple(self._result(point, clamp_score=False) for point in response.points)
        except AsyncVectorStoreError:
            raise
        except Exception as error:
            raise AsyncVectorStoreError("Qdrant learned sparse search failed.") from error

    async def get_by_id(self, *, record_id: str, workspace_id: str) -> VectorSearchResult | None:
        records = await self.get_by_ids(record_ids=(record_id,), workspace_id=workspace_id)
        return records[0] if records else None

    async def get_by_ids(
        self, *, record_ids: Sequence[str], workspace_id: str
    ) -> Sequence[VectorSearchResult]:
        if not record_ids:
            return ()
        query_filter = _logical_filter(workspace_id=workspace_id, record_ids=record_ids)
        offset: models.ExtendedPointId | None = None
        results: list[VectorSearchResult] = []
        try:
            while True:
                records, next_offset = await asyncio.to_thread(
                    self.client.scroll,
                    collection_name=self.identity.physical_name,
                    scroll_filter=query_filter,
                    limit=256,
                    offset=offset,
                    with_payload=True,
                    with_vectors=self.identity.schema_version == "source-vector-v2",
                )
                results.extend(self._result(record) for record in records)
                if next_offset is None:
                    break
                offset = next_offset
        except AsyncVectorStoreError:
            raise
        except Exception as error:
            raise AsyncVectorStoreError("Qdrant vector lookup failed.") from error
        return tuple(sorted(results, key=lambda result: result.physical_id))

    async def delete(self, *, record_ids: Sequence[str], workspace_id: str) -> None:
        if not record_ids:
            return
        try:
            await asyncio.to_thread(
                self.client.delete,
                collection_name=self.identity.physical_name,
                points_selector=models.FilterSelector(
                    filter=_logical_filter(
                        workspace_id=workspace_id,
                        record_ids=record_ids,
                    )
                ),
                wait=True,
            )
        except Exception as error:
            raise AsyncVectorStoreError(
                "Qdrant could not delete logical vector records."
            ) from error

    async def delete_physical_ids(self, physical_ids: Sequence[str]) -> None:
        if not physical_ids:
            return
        try:
            await asyncio.to_thread(
                self.client.delete,
                collection_name=self.identity.physical_name,
                points_selector=models.PointIdsList(
                    points=[qdrant_point_id(value) for value in physical_ids]
                ),
                wait=True,
            )
        except Exception as error:
            raise AsyncVectorStoreError(
                "Qdrant could not delete physical vector records."
            ) from error

    async def delete_workspace(self, workspace_id: str) -> None:
        """Delete one workspace from this physical collection during profile rollback."""
        if not workspace_id.strip():
            raise AsyncVectorStoreError("Workspace identity must not be blank.")
        try:
            await asyncio.to_thread(
                self.client.delete,
                collection_name=self.identity.physical_name,
                points_selector=models.FilterSelector(
                    filter=_logical_filter(workspace_id=workspace_id)
                ),
                wait=True,
            )
        except Exception as error:
            raise AsyncVectorStoreError(
                "Qdrant could not delete workspace vector records."
            ) from error

    async def flush(self) -> None:
        await asyncio.sleep(0)


def build_qdrant_store(
    *,
    identity: VectorCollectionIdentity,
    url: str | None = None,
    api_key: str | None = None,
    timeout_seconds: int = 10,
    source_metadata_limit: int = 200,
    source_metadata_policy: SourceMetadataPolicy = "KEEP",
    client: QdrantClient | None = None,
) -> QdrantVectorStore:
    if source_metadata_limit < 1:
        raise AsyncVectorStoreError("Source metadata limit must be positive.")
    if timeout_seconds < 1:
        raise AsyncVectorStoreError("Qdrant timeout must be positive.")
    if client is None:
        if not url:
            raise AsyncVectorStoreError("Qdrant URL is required.")
        client = QdrantClient(
            url=url,
            api_key=api_key,
            timeout=timeout_seconds,
            check_compatibility=True,
        )
    ensure_qdrant_collection(client, identity)
    return QdrantVectorStore(
        client=client,
        identity=identity,
        source_metadata_limit=source_metadata_limit,
        source_metadata_policy=source_metadata_policy,
    )
