"""Migration-backed ingestion job queue and coordinator tests (fully offline)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import select

from backend.core.documents import DocumentParseError
from backend.persistence.graph_repository import (
    AsyncGraphRepository,
    StaleFencingTokenError,
)
from backend.persistence.models import IngestionJob
from backend.workflows.ingestion_runtime import IngestionCoordinator


def _upgrade(database_url: str) -> None:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


def _run(coro):
    return asyncio.run(coro)


def test_ingestion_job_queue_lifecycle(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'graph.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            job_id = uuid4().hex
            queued = await repository.enqueue_ingestion(file_name="a.txt", job_id=job_id)
            assert queued == job_id
            # Duplicate enqueue while open returns the existing open job.
            again = await repository.enqueue_ingestion(file_name="a.txt", job_id=uuid4().hex)
            assert again == job_id

            claims = await repository.claim_ingestion_jobs(limit=2, claim_token="worker-1")
            assert len(claims) == 1
            claim = claims[0]
            assert claim.file_name == "a.txt"
            assert claim.attempt_count == 1
            # No more pending jobs to claim.
            assert await repository.claim_ingestion_jobs(limit=2, claim_token="w") == ()

            with pytest.raises(StaleFencingTokenError):
                await repository.complete_ingestion(job_id=job_id, claim_token="wrong")
            await repository.complete_ingestion(job_id=job_id, claim_token="worker-1")

            # A completed job allows a fresh enqueue of the same file.
            second = await repository.enqueue_ingestion(file_name="a.txt", job_id=uuid4().hex)
            assert second != job_id
            claims2 = await repository.claim_ingestion_jobs(limit=1, claim_token="w2")
            assert len(claims2) == 1
            assert claims2[0].job_id == second
            await repository.fail_ingestion(
                job_id=second, claim_token="w2", error_code="CSV_INVALID"
            )
            assert await repository.latest_ingestion_error(file_name="a.txt") == "CSV_INVALID"
        finally:
            await repository.close()

    _run(scenario())


def test_requeue_stale_ingestions_recovers_processing(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'graph.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            job_id = uuid4().hex
            await repository.enqueue_ingestion(file_name="b.txt", job_id=job_id)
            claims = await repository.claim_ingestion_jobs(limit=1, claim_token="old-worker")
            assert len(claims) == 1
            # Simulate crash: processing job left behind, then startup recovery.
            assert await repository.requeue_stale_ingestions() == 1
            recovered = await repository.claim_ingestion_jobs(limit=1, claim_token="new-worker")
            assert len(recovered) == 1
            assert recovered[0].job_id == job_id
            assert recovered[0].attempt_count == 2
        finally:
            await repository.close()

    _run(scenario())


class _StubIngestion:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.prepared: list[str] = []

    def prepare(self, file_name: str):
        self.prepared.append(file_name)
        if self.error is not None:
            raise self.error
        return object()


class _StubIndexer:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[object] = []

    async def __call__(self, snapshot, *_args):
        self.calls.append(snapshot)
        if self.error is not None:
            raise self.error
        return ()


def _coordinator(repository, ingestion, indexer) -> IngestionCoordinator:
    return IngestionCoordinator(
        repository=repository,
        ingestion_service=ingestion,  # type: ignore[arg-type]
        source_indexer=indexer,
        worker_id="test-worker",
        concurrency=2,
        poll_interval_seconds=0.01,
    )


def test_coordinator_run_once_success_marks_done(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'graph.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            await repository.enqueue_ingestion(file_name="ok.txt", job_id=uuid4().hex)
            ingestion = _StubIngestion()
            indexer = _StubIndexer()
            coordinator = _coordinator(repository, ingestion, indexer)

            assert await coordinator.run_once() == 1
            assert ingestion.prepared == ["ok.txt"]
            assert len(indexer.calls) == 1

            async with repository._sessions() as session:  # noqa: SLF001
                row = await session.scalar(select(IngestionJob))
                assert row is not None
                assert row.status == "done"
                assert row.error_code is None
        finally:
            await repository.close()

    _run(scenario())


def test_coordinator_parse_failure_marks_failed_with_stable_code(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'graph.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            await repository.enqueue_ingestion(file_name="bad.csv", job_id=uuid4().hex)
            ingestion = _StubIngestion(error=DocumentParseError("CSV_INVALID", "bad"))
            coordinator = _coordinator(repository, ingestion, _StubIndexer())

            assert await coordinator.run_once() == 1
            assert await repository.latest_ingestion_error(file_name="bad.csv") == "CSV_INVALID"
        finally:
            await repository.close()

    _run(scenario())


def test_coordinator_publish_failure_marks_failed(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'graph.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            await repository.enqueue_ingestion(file_name="c.txt", job_id=uuid4().hex)
            coordinator = _coordinator(
                repository,
                _StubIngestion(),
                _StubIndexer(error=RuntimeError("vector store down")),
            )
            assert await coordinator.run_once() == 1
            assert (
                await repository.latest_ingestion_error(file_name="c.txt")
                == "ingestion_failed"
            )
        finally:
            await repository.close()

    _run(scenario())


def test_coordinator_start_requeues_and_loop_processes(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'graph.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        coordinator = _coordinator(repository, _StubIngestion(), _StubIndexer())
        try:
            await repository.enqueue_ingestion(file_name="d.txt", job_id=uuid4().hex)
            # Leave a stale processing job as if a previous process crashed.
            stale_claims = await repository.claim_ingestion_jobs(limit=1, claim_token="ghost")
            assert len(stale_claims) == 1
            await coordinator.start()
            try:
                for _ in range(200):
                    async with repository._sessions() as session:  # noqa: SLF001
                        row = await session.scalar(select(IngestionJob))
                    if row is not None and row.status == "done":
                        break
                    await asyncio.sleep(0.02)
                else:
                    raise AssertionError("stale job was not recovered to done")
            finally:
                await coordinator.aclose()
        finally:
            await repository.close()

    _run(scenario())
