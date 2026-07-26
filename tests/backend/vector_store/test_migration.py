"""Chroma to Qdrant migration remains bounded, dry-run safe, and restart-safe."""

import argparse
import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Sequence

import pytest

from backend.vector_store.contracts import (
    AsyncVectorStoreError,
    VectorCollectionCompatibilityError,
    VectorCollectionIdentity,
    VectorRecord,
)
from backend.vector_store.migration import _run, migrate_chroma_collection


@dataclass
class FakeChromaCollection:
    identity: VectorCollectionIdentity
    rows: list[tuple[str, list[float], str, dict[str, object]]]
    offsets: list[int] = field(default_factory=list)

    @property
    def metadata(self) -> dict[str, object]:
        return self.identity.metadata()

    def get(self, *, limit: int, offset: int, include: Sequence[str]) -> dict[str, object]:
        assert include == ["embeddings", "documents", "metadatas"]
        self.offsets.append(offset)
        batch = self.rows[offset : offset + limit]
        return {
            "ids": [row[0] for row in batch],
            "embeddings": [row[1] for row in batch],
            "documents": [row[2] for row in batch],
            "metadatas": [row[3] for row in batch],
        }


@dataclass
class RecordingTarget:
    batches: list[tuple[VectorRecord, ...]] = field(default_factory=list)

    async def upsert(self, records: Sequence[VectorRecord]) -> None:
        self.batches.append(tuple(records))


def _identity() -> VectorCollectionIdentity:
    return VectorCollectionIdentity(
        "chunks",
        "chunk",
        schema_version="source-vector-v1",
        embedding_dimension=4,
    )


def _rows() -> list[tuple[str, list[float], str, dict[str, object]]]:
    return [
        (
            f"physical-{index}",
            [1.0, 0.0, 0.0, 0.0],
            f"content-{index}",
            {"logical_id": f"chunk-{index}", "workspace_id": "workspace-a"},
        )
        for index in range(3)
    ]


def test_migration_dry_run_validates_every_bounded_batch_without_writing() -> None:
    async def scenario() -> None:
        source = FakeChromaCollection(_identity(), _rows())
        report = await migrate_chroma_collection(
            collection=source,
            identity=_identity(),
            target=None,
            batch_size=2,
            dry_run=True,
        )
        assert report.point_count == 3
        assert report.dry_run
        assert source.offsets == [0, 2]

    asyncio.run(scenario())


def test_migration_upserts_stable_physical_ids_in_restart_safe_batches() -> None:
    async def scenario() -> None:
        source = FakeChromaCollection(_identity(), _rows())
        target = RecordingTarget()
        first = await migrate_chroma_collection(
            collection=source,
            identity=_identity(),
            target=target,  # type: ignore[arg-type]
            batch_size=2,
            dry_run=False,
        )
        second = await migrate_chroma_collection(
            collection=source,
            identity=_identity(),
            target=target,  # type: ignore[arg-type]
            batch_size=2,
            dry_run=False,
        )
        assert first.point_count == second.point_count == 3
        assert [[record.physical_id for record in batch] for batch in target.batches] == [
            ["physical-0", "physical-1"],
            ["physical-2"],
            ["physical-0", "physical-1"],
            ["physical-2"],
        ]

    asyncio.run(scenario())


def test_migration_refuses_metadata_less_source_before_target_writes() -> None:
    class LegacyCollection(FakeChromaCollection):
        @property
        def metadata(self) -> dict[str, object]:
            return {}

    async def scenario() -> None:
        target = RecordingTarget()
        with pytest.raises(VectorCollectionCompatibilityError, match="reindex"):
            await migrate_chroma_collection(
                collection=LegacyCollection(_identity(), _rows()),
                identity=_identity(),
                target=target,  # type: ignore[arg-type]
                batch_size=2,
                dry_run=False,
            )
        assert target.batches == []

    asyncio.run(scenario())


def test_migration_normalizes_qdrant_preflight_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class ChromaClient:
        def get_collection(self, name: str) -> FakeChromaCollection:
            del name
            identity = VectorCollectionIdentity(
                "chunks",
                "chunk",
                schema_version="source-vector-v1",
            )
            return FakeChromaCollection(identity, [])

    class OfflineQdrantClient:
        def collection_exists(self, name: str) -> bool:
            del name
            raise RuntimeError("private transport details")

        def close(self) -> None:
            return None

    settings = SimpleNamespace(
        storage=SimpleNamespace(
            chroma_persist_directory=Path("unused"),
            qdrant_url="http://localhost:6333",
            qdrant_api_key=None,
            qdrant_timeout_seconds=10,
        ),
        graph=SimpleNamespace(
            chunk_collection="chunks",
            entity_collection="entities",
            relation_collection="relations",
            source_metadata_limit=200,
            source_metadata_policy="KEEP",
        ),
    )
    monkeypatch.setattr("backend.vector_store.migration.load_settings", lambda: settings)
    monkeypatch.setattr(
        "backend.vector_store.migration.chromadb.PersistentClient",
        lambda **_kwargs: ChromaClient(),
    )
    monkeypatch.setattr(
        "backend.vector_store.migration.QdrantClient",
        lambda **_kwargs: OfflineQdrantClient(),
    )

    with pytest.raises(AsyncVectorStoreError, match="Qdrant target validation failed") as caught:
        asyncio.run(
            _run(argparse.Namespace(batch_size=2, kind="chunk", dry_run=True))
        )

    assert "private transport details" not in str(caught.value)
