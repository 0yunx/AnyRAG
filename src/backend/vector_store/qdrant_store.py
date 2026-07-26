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
    validate_vector,
)


def qdrant_point_id(physical_id: str) -> UUID:
    """Map an opaque project physical ID to a stable Qdrant-compatible UUID."""
    return uuid5(NAMESPACE_URL, f"anyrag-vector:{physical_id}")


def qdrant_collection_metadata(identity: VectorCollectionIdentity) -> dict[str, object]:
    return {
        "schema_version": identity.schema_version,
        "vector_kind": identity.kind,
        "embedding_protocol": identity.embedding_protocol,
        "embedding_model": identity.embedding_model,
        "embedding_dimension": identity.embedding_dimension,
        "metric": identity.metric,
    }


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
    def _result(point: object) -> VectorSearchResult:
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
        return VectorSearchResult(
            record_id=logical_id,
            physical_id=physical_id,
            score=max(-1.0, min(1.0, score)),
            metadata=metadata,
        )

    async def ping(self) -> None:
        try:
            await asyncio.to_thread(self.client.get_collection, self.identity.physical_name)
        except Exception as error:
            raise AsyncVectorStoreError("Qdrant collection health check failed.") from error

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
            points.append(
                models.PointStruct(
                    id=qdrant_point_id(record.physical_id),
                    vector=list(record.embedding),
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

    async def get_by_id(
        self, *, record_id: str, workspace_id: str
    ) -> VectorSearchResult | None:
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
                    with_vectors=False,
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
