"""Deterministic restart matrix for SQL-authoritative graph publication."""

import asyncio
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NoReturn

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import select, update

from backend.core.contracts import CHUNKING_POLICY_VERSION, MarkdownChunk
from backend.loaders.markdown_source import MarkdownDocument
from backend.persistence.graph_repository import AsyncGraphRepository
from backend.persistence.models import (
    DocumentGeneration,
    DocumentLease,
    DocumentState,
    VectorPointer,
)
from backend.vector_store.contracts import (
    VectorCollectionIdentity,
    VectorRecord,
    VectorSearchResult,
)
from backend.workflows.graph_extraction import ChunkGraphExtraction
from backend.workflows.graph_indexing import index_graph_document


class SimulatedCrash(BaseException):
    """Models process loss: workflow Exception handlers do not run."""


class FailureController:
    def __init__(self, point: str | None = None, *, crash: bool = False) -> None:
        self.point = point
        self.crash = crash
        self.crashed = False

    def hit(self, point: str) -> None:
        if point != self.point:
            return
        if self.crash:
            self.crashed = True
            raise SimulatedCrash(point)
        raise RuntimeError(f"injected:{point}")


class FaultRepository(AsyncGraphRepository):
    def __init__(self, database_url: str, controller: FailureController) -> None:
        super().__init__(database_url)
        self.controller = controller

    async def begin_generation(self, **kwargs: object):  # type: ignore[no-untyped-def]
        result = await super().begin_generation(**kwargs)  # type: ignore[arg-type]
        self.controller.hit("sql.begin.after")
        return result

    async def store_chunks(self, **kwargs: object) -> None:
        await super().store_chunks(**kwargs)  # type: ignore[arg-type]
        self.controller.hit("sql.chunks.after")

    async def stage_graph_data(self, **kwargs: object) -> None:
        await super().stage_graph_data(**kwargs)  # type: ignore[arg-type]
        self.controller.hit("sql.graph.after")

    async def transition_generation(self, **kwargs: object):  # type: ignore[no-untyped-def]
        result = await super().transition_generation(**kwargs)  # type: ignore[arg-type]
        self.controller.hit("sql.vector_written.after")
        return result

    async def publish_generation(self, **kwargs: object):  # type: ignore[no-untyped-def]
        if self.controller.point == "lease.loss":
            grant = kwargs["grant"]
            async with self._sessions.begin() as session:
                await session.execute(
                    update(DocumentLease)
                    .where(DocumentLease.document_id == grant.document_id)  # type: ignore[attr-defined]
                    .values(owner_id="replacement-worker")
                )
        self.controller.hit("sql.publish.before")
        result = await super().publish_generation(**kwargs)  # type: ignore[arg-type]
        self.controller.hit("sql.publish.after")
        return result

    async def release_document_lease(self, grant):  # type: ignore[no-untyped-def]
        if self.controller.crashed:
            return False
        return await super().release_document_lease(grant)


class SharedVectorStore:
    def __init__(
        self,
        kind: str,
        records: dict[str, VectorRecord],
        controller: FailureController,
    ) -> None:
        self.identity = VectorCollectionIdentity(f"{kind}-recovery-v1", kind)  # type: ignore[arg-type]
        self.kind = kind
        self.records = records
        self.controller = controller

    async def upsert(self, records: Sequence[VectorRecord]) -> None:
        self.records.update((record.physical_id, record) for record in records)
        self.controller.hit(f"{self.kind}.upsert")

    async def flush(self) -> None:
        self.controller.hit(f"{self.kind}.flush")

    async def get_by_ids(
        self, *, record_ids: Sequence[str], workspace_id: str
    ) -> Sequence[VectorSearchResult]:
        self.controller.hit(f"{self.kind}.readback")
        requested = set(record_ids)
        return tuple(
            VectorSearchResult(record.record_id, record.physical_id, 1.0, {})
            for record in self.records.values()
            if record.workspace_id == workspace_id and record.record_id in requested
        )


class FakeEmbedding:
    def __init__(self, controller: FailureController) -> None:
        self.controller = controller

    async def embed_texts(self, *, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        self.controller.hit("embedding")
        return tuple([float(index % 3)] * 1024 for index, _ in enumerate(texts))


class FakeExtractor:
    async def extract(self, **_: object) -> ChunkGraphExtraction:
        return ChunkGraphExtraction.model_validate(
            {
                "entities": [
                    {
                        "name": "Azure",
                        "entity_type": "platform",
                        "description": "Cloud platform",
                        "evidence": "Azure",
                    },
                    {
                        "name": "OAuth",
                        "entity_type": "protocol",
                        "description": "Authorization protocol",
                        "evidence": "OAuth",
                    },
                ],
                "relations": [
                    {
                        "source": "Azure",
                        "target": "OAuth",
                        "description": "Supports authorization",
                        "keywords": ["authentication"],
                        "evidence": "Azure supports OAuth",
                    }
                ],
            }
        )


class CancelledExtractor:
    async def extract(self, **_: object) -> NoReturn:
        raise asyncio.CancelledError


def _upgrade(database_url: str) -> None:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


def _source(version: str) -> tuple[MarkdownDocument, tuple[MarkdownChunk, ...]]:
    content_hash = f"hash-{version}"
    text = f"# Guide {version}\n\nAzure supports OAuth."
    document = MarkdownDocument("doc", "guide.md", "guide.md", content_hash, text)
    return document, (
        MarkdownChunk(
            "doc",
            f"doc:{content_hash}:0",
            0,
            text,
            "guide.md",
            content_hash,
            CHUNKING_POLICY_VERSION,
            max(1, len(text.split())),
            ("Guide",),
            0,
            len(text),
        ),
    )


async def _summarize(_: str, __: str, values: Sequence[str]) -> str:
    return "\n".join(values)


async def _index(
    *,
    repository: AsyncGraphRepository,
    stores: dict[str, SharedVectorStore],
    controller: FailureController,
    version: str,
    extractor: FakeExtractor | CancelledExtractor | None = None,
) -> None:
    document, chunks = _source(version)
    await index_graph_document(
        document=document,
        chunks=chunks,
        chunking_policy_version=CHUNKING_POLICY_VERSION,
        repository=repository,
        chunk_store=stores["chunk"],  # type: ignore[arg-type]
        entity_store=stores["entity"],  # type: ignore[arg-type]
        relation_store=stores["relation"],  # type: ignore[arg-type]
        embedding=FakeEmbedding(controller),
        extractor=extractor or FakeExtractor(),
        summarize=_summarize,
        owner_id="index-worker",
    )


async def _pointers(repository: AsyncGraphRepository) -> dict[tuple[str, str], str]:
    async with repository._sessions() as session:
        rows = (
            await session.execute(
                select(VectorPointer).where(VectorPointer.workspace_id == "default")
            )
        ).scalars()
        return {(row.vector_kind, row.logical_id): row.physical_id for row in rows}


async def _latest_generation_state(repository: AsyncGraphRepository) -> str:
    async with repository._sessions() as session:
        row = await session.scalar(
            select(DocumentGeneration)
            .where(DocumentGeneration.workspace_id == "default")
            .order_by(DocumentGeneration.created_at.desc())
            .limit(1)
        )
        assert row is not None
        return row.state


async def _active_generation_id(repository: AsyncGraphRepository) -> str | None:
    async with repository._sessions() as session:
        return await session.scalar(
            select(DocumentState.active_generation_id).where(
                DocumentState.workspace_id == "default",
                DocumentState.document_id == "doc",
            )
        )


async def _expire_document_lease(repository: AsyncGraphRepository) -> None:
    async with repository._sessions.begin() as session:
        await session.execute(
            update(DocumentLease)
            .where(DocumentLease.workspace_id == "default")
            .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
        )


async def _baseline(
    database_url: str,
) -> tuple[
    dict[str, dict[str, VectorRecord]],
    dict[tuple[str, str], str],
    str,
]:
    vector_data: dict[str, dict[str, VectorRecord]] = {
        "chunk": {},
        "entity": {},
        "relation": {},
    }
    controller = FailureController()
    stores = {kind: SharedVectorStore(kind, vector_data[kind], controller) for kind in vector_data}
    repository = FaultRepository(database_url, controller)
    try:
        await _index(
            repository=repository,
            stores=stores,
            controller=controller,
            version="baseline",
        )
        pointers = await _pointers(repository)
        state = await repository.get_document_record("doc")
        assert state is not None and state.status == "indexed"
        active_generation_id = await _active_generation_id(repository)
        assert active_generation_id is not None
        return vector_data, pointers, active_generation_id
    finally:
        await repository.close()


@pytest.mark.parametrize(
    "failure_point",
    [
        "sql.begin.after",
        "sql.chunks.after",
        "sql.graph.after",
        "embedding",
        "chunk.upsert",
        "entity.upsert",
        "relation.upsert",
        "chunk.flush",
        "entity.flush",
        "relation.flush",
        "chunk.readback",
        "entity.readback",
        "relation.readback",
        "sql.vector_written.after",
        "sql.publish.before",
        "lease.loss",
    ],
)
def test_boundary_failure_preserves_active_generation(tmp_path: Path, failure_point: str) -> None:
    database_url = f"sqlite:///{tmp_path / f'{failure_point}.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        vector_data, baseline_pointers, baseline_generation = await _baseline(database_url)
        controller = FailureController(failure_point)
        stores = {
            kind: SharedVectorStore(kind, vector_data[kind], controller) for kind in vector_data
        }
        repository = FaultRepository(database_url, controller)
        try:
            with pytest.raises(RuntimeError):
                await _index(
                    repository=repository,
                    stores=stores,
                    controller=controller,
                    version="replacement",
                )
        finally:
            await repository.close()

        restarted = AsyncGraphRepository(database_url)
        try:
            recovered = await restarted.recover_abandoned_generations()
            assert recovered == (1 if failure_point == "sql.begin.after" else 0)
            record = await restarted.get_document_record("doc")
            assert record is not None and record.status == "indexed"
            assert await _active_generation_id(restarted) == baseline_generation
            assert await _pointers(restarted) == baseline_pointers
            assert await _latest_generation_state(restarted) == "FAILED"
            chunks = await restarted.get_active_chunks(
                ["doc:hash-baseline:0", "doc:hash-replacement:0"]
            )
            assert [chunk.chunk_id for chunk in chunks] == ["doc:hash-baseline:0"]
        finally:
            await restarted.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("crash_point", "expected_state", "replacement_active"),
    [
        ("chunk.upsert", "FAILED", False),
        ("sql.vector_written.after", "FAILED", False),
        ("sql.publish.before", "FAILED", False),
        ("sql.publish.after", "COMMITTED", True),
    ],
)
def test_process_crash_recovers_or_keeps_atomic_commit(
    tmp_path: Path,
    crash_point: str,
    expected_state: str,
    replacement_active: bool,
) -> None:
    database_url = f"sqlite:///{tmp_path / f'crash-{crash_point}.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        vector_data, baseline_pointers, baseline_generation = await _baseline(database_url)
        controller = FailureController(crash_point, crash=True)
        stores = {
            kind: SharedVectorStore(kind, vector_data[kind], controller) for kind in vector_data
        }
        crashed = FaultRepository(database_url, controller)
        try:
            with pytest.raises(SimulatedCrash):
                await _index(
                    repository=crashed,
                    stores=stores,
                    controller=controller,
                    version="replacement",
                )
        finally:
            await crashed.close()

        lease_admin = AsyncGraphRepository(database_url)
        try:
            await _expire_document_lease(lease_admin)
        finally:
            await lease_admin.close()

        restarted = AsyncGraphRepository(database_url)
        try:
            recovered = await restarted.recover_abandoned_generations()
            assert recovered == (0 if replacement_active else 1)
            record = await restarted.get_document_record("doc")
            assert record is not None and record.status == "indexed"
            active_generation_id = await _active_generation_id(restarted)
            assert (active_generation_id != baseline_generation) is replacement_active
            assert await _latest_generation_state(restarted) == expected_state
            if replacement_active:
                assert await _pointers(restarted) != baseline_pointers
            else:
                assert await _pointers(restarted) == baseline_pointers
            if crash_point == "chunk.upsert":
                replacement_chunks = [
                    record
                    for record in vector_data["chunk"].values()
                    if record.record_id == "doc:hash-replacement:0"
                ]
                assert len(replacement_chunks) == 1
                assert (
                    await restarted.active_physical_ids(
                        kind="chunk",
                        physical_ids=[replacement_chunks[0].physical_id],
                    )
                    == set()
                )
        finally:
            await restarted.close()

    asyncio.run(scenario())


def test_cancellation_is_recovered_without_replacing_active_version(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'cancelled.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        vector_data, baseline_pointers, baseline_generation = await _baseline(database_url)
        controller = FailureController()
        stores = {
            kind: SharedVectorStore(kind, vector_data[kind], controller) for kind in vector_data
        }
        repository = FaultRepository(database_url, controller)
        try:
            with pytest.raises(asyncio.CancelledError):
                await _index(
                    repository=repository,
                    stores=stores,
                    controller=controller,
                    version="replacement",
                    extractor=CancelledExtractor(),
                )
        finally:
            await repository.close()

        restarted = AsyncGraphRepository(database_url)
        try:
            assert await restarted.recover_abandoned_generations() == 1
            record = await restarted.get_document_record("doc")
            assert record is not None and record.status == "indexed"
            assert await _active_generation_id(restarted) == baseline_generation
            assert await _pointers(restarted) == baseline_pointers
            assert await _latest_generation_state(restarted) == "FAILED"
        finally:
            await restarted.close()

    asyncio.run(scenario())
