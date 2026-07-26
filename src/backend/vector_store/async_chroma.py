"""Asynchronous Chroma adapter for chunk, entity, and relation collections."""

import asyncio
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence, cast

from backend.vector_store.contracts import (
    AsyncVectorStoreError,
    MetadataValue,
    VectorCollectionCompatibilityError,
    VectorCollectionIdentity,
    VectorRecord,
    VectorSearchResult,
    validate_vector,
)

SourceMetadataPolicy = Literal["KEEP", "FIFO"]
_RESERVED_METADATA = {"logical_id", "workspace_id", "source_count", "sources_truncated"}


def _safe_metadata(
    metadata: Mapping[str, object], *, source_limit: int, source_policy: SourceMetadataPolicy
) -> dict[str, MetadataValue]:
    safe: dict[str, MetadataValue] = {}
    source_ids_value = metadata.get("source_ids", ())
    source_ids = [str(value) for value in source_ids_value] if isinstance(source_ids_value, (list, tuple)) else []
    selected = source_ids[:source_limit] if source_policy == "KEEP" else source_ids[-source_limit:]
    if source_ids:
        safe["source_ids"] = json.dumps(selected, ensure_ascii=True, separators=(",", ":"))
        safe["source_count"] = len(source_ids)
        safe["sources_truncated"] = len(selected) < len(source_ids)
    for key, value in metadata.items():
        if key == "source_ids" or key in _RESERVED_METADATA:
            continue
        if isinstance(value, (str, int, float, bool)):
            safe[key] = value
    return safe


def physical_record_id(*, workspace_id: str, record_id: str, revision: str | int) -> str:
    return f"{workspace_id}:{record_id}:{revision}"


@dataclass
class AsyncChromaVectorStore:
    collection: Any
    identity: VectorCollectionIdentity
    source_metadata_limit: int = 200
    source_metadata_policy: SourceMetadataPolicy = "KEEP"

    async def upsert(self, records: Sequence[VectorRecord]) -> None:
        if not records:
            return
        ids: list[str] = []
        embeddings: list[list[float]] = []
        documents: list[str] = []
        metadatas: list[dict[str, MetadataValue]] = []
        for record in records:
            validate_vector(record.embedding)
            if not record.record_id or not record.physical_id or not record.workspace_id:
                raise AsyncVectorStoreError("Vector identity fields must not be blank.")
            metadata = _safe_metadata(
                record.metadata,
                source_limit=self.source_metadata_limit,
                source_policy=self.source_metadata_policy,
            )
            metadata.update(
                {"logical_id": record.record_id, "workspace_id": record.workspace_id}
            )
            ids.append(record.physical_id)
            embeddings.append(list(record.embedding))
            documents.append(record.content)
            metadatas.append(metadata)
        try:
            await asyncio.to_thread(
                self.collection.upsert,
                ids=ids,
                embeddings=embeddings,
                documents=documents,
                metadatas=metadatas,
            )
        except Exception as error:
            raise AsyncVectorStoreError("Chroma could not upsert vector records.") from error

    async def ping(self) -> None:
        try:
            await asyncio.to_thread(self.collection.count)
        except Exception as error:
            raise AsyncVectorStoreError("Chroma collection health check failed.") from error

    @staticmethod
    def _result(
        physical_id: str, metadata: Mapping[str, object] | None, distance: object
    ) -> VectorSearchResult:
        if not metadata or not isinstance(metadata.get("logical_id"), str):
            raise AsyncVectorStoreError("Chroma returned vector metadata without a logical ID.")
        safe_metadata = {
            key: value
            for key, value in metadata.items()
            if isinstance(value, (str, int, float, bool))
        }
        numeric_distance = float(distance) if isinstance(distance, (float, int)) else 0.0
        return VectorSearchResult(
            record_id=cast(str, metadata["logical_id"]),
            physical_id=physical_id,
            score=max(-1.0, min(1.0, 1.0 - numeric_distance)),
            metadata=safe_metadata,
        )

    async def search(
        self,
        *,
        query_embedding: Sequence[float],
        workspace_id: str,
        top_k: int,
    ) -> Sequence[VectorSearchResult]:
        validate_vector(query_embedding)
        if top_k < 1:
            raise AsyncVectorStoreError("Vector search top_k must be positive.")
        try:
            raw = await asyncio.to_thread(
                self.collection.query,
                query_embeddings=[list(query_embedding)],
                n_results=top_k,
                where={"workspace_id": workspace_id},
                include=["metadatas", "distances"],
            )
            ids = (raw.get("ids") or [[]])[0]
            metadatas = (raw.get("metadatas") or [[]])[0]
            distances = (raw.get("distances") or [[]])[0]
            return tuple(
                self._result(physical_id, metadata, distance)
                for physical_id, metadata, distance in zip(ids, metadatas, distances, strict=True)
            )
        except AsyncVectorStoreError:
            raise
        except Exception as error:
            raise AsyncVectorStoreError("Chroma vector search failed.") from error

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
        validate_vector(query_embedding)
        if top_k < 1:
            raise AsyncVectorStoreError("Vector search top_k must be positive.")
        logical_ids = list(dict.fromkeys(record_ids))
        try:
            raw = await asyncio.to_thread(
                self.collection.query,
                query_embeddings=[list(query_embedding)],
                n_results=top_k,
                where={
                    "$and": [
                        {"workspace_id": workspace_id},
                        {"logical_id": {"$in": logical_ids}},
                    ]
                },
                include=["metadatas", "distances"],
            )
            ids = (raw.get("ids") or [[]])[0]
            metadatas = (raw.get("metadatas") or [[]])[0]
            distances = (raw.get("distances") or [[]])[0]
            return tuple(
                self._result(physical_id, metadata, distance)
                for physical_id, metadata, distance in zip(ids, metadatas, distances, strict=True)
            )
        except AsyncVectorStoreError:
            raise
        except Exception as error:
            raise AsyncVectorStoreError("Chroma vector subset search failed.") from error

    async def _get(self, *, record_ids: Sequence[str], workspace_id: str) -> Sequence[VectorSearchResult]:
        if not record_ids:
            return ()
        where: dict[str, object] = {
            "$and": [
                {"workspace_id": workspace_id},
                {"logical_id": {"$in": list(record_ids)}},
            ]
        }
        try:
            raw = await asyncio.to_thread(
                self.collection.get, where=where, include=["metadatas"]
            )
            return tuple(
                self._result(physical_id, metadata, 0.0)
                for physical_id, metadata in zip(
                    raw.get("ids") or [], raw.get("metadatas") or [], strict=True
                )
            )
        except AsyncVectorStoreError:
            raise
        except Exception as error:
            raise AsyncVectorStoreError("Chroma vector lookup failed.") from error

    async def get_by_id(
        self, *, record_id: str, workspace_id: str
    ) -> VectorSearchResult | None:
        records = await self._get(record_ids=[record_id], workspace_id=workspace_id)
        return records[0] if records else None

    async def get_by_ids(
        self, *, record_ids: Sequence[str], workspace_id: str
    ) -> Sequence[VectorSearchResult]:
        return await self._get(record_ids=record_ids, workspace_id=workspace_id)

    async def delete(self, *, record_ids: Sequence[str], workspace_id: str) -> None:
        if not record_ids:
            return
        try:
            await asyncio.to_thread(
                self.collection.delete,
                where={
                    "$and": [
                        {"workspace_id": workspace_id},
                        {"logical_id": {"$in": list(record_ids)}},
                    ]
                },
            )
        except Exception as error:
            raise AsyncVectorStoreError("Chroma could not delete logical vector records.") from error

    async def delete_physical_ids(self, physical_ids: Sequence[str]) -> None:
        if not physical_ids:
            return
        try:
            await asyncio.to_thread(self.collection.delete, ids=list(physical_ids))
        except Exception as error:
            raise AsyncVectorStoreError("Chroma could not delete physical vector records.") from error

    async def flush(self) -> None:
        # Persistent Chroma commits each mutation; the method preserves a portable protocol.
        await asyncio.sleep(0)


def build_async_chroma_store(
    *,
    persist_directory: Path,
    identity: VectorCollectionIdentity,
    source_metadata_limit: int = 200,
    source_metadata_policy: SourceMetadataPolicy = "KEEP",
) -> AsyncChromaVectorStore:
    if source_metadata_limit < 1:
        raise AsyncVectorStoreError("Source metadata limit must be positive.")
    required_metadata = identity.metadata()
    try:
        import chromadb

        client = chromadb.PersistentClient(path=str(persist_directory))
        collection = client.get_or_create_collection(
            name=identity.physical_name, metadata=required_metadata
        )
    except Exception as error:
        raise AsyncVectorStoreError("Chroma persistence is unavailable.") from error
    actual_metadata = collection.metadata or {}
    if any(actual_metadata.get(key) != value for key, value in required_metadata.items()):
        raise VectorCollectionCompatibilityError(
            f"Collection {identity.physical_name!r} has incompatible immutable metadata."
        )
    return AsyncChromaVectorStore(
        collection=collection,
        identity=identity,
        source_metadata_limit=source_metadata_limit,
        source_metadata_policy=source_metadata_policy,
    )
