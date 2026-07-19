"""GC runner tests use a real temporary SQL repository and a deterministic vector fake."""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config

from sqlalchemy import select

from backend.persistence.graph_repository import AsyncGraphRepository
from backend.persistence.models import GcJob, VectorPointer
from backend.workflows.gc_runtime import GraphGcRunner


def _upgrade(database_url: str) -> None:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


class FakeStore:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.deleted: list[str] = []

    async def delete_physical_ids(self, physical_ids: list[str]) -> None:
        if self.fail:
            raise RuntimeError("vector unavailable")
        self.deleted.extend(physical_ids)


def test_gc_runner_deletes_due_physical_vectors(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'gc-runner.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        store = FakeStore()
        try:
            now = datetime.now(timezone.utc)
            async with repository._sessions.begin() as session:
                for offset, physical_id in ((26, "physical-oldest"), (25, "physical-old")):
                    session.add(
                        GcJob(
                            job_id=uuid4().hex,
                            workspace_id="default",
                            vector_kind="chunk",
                            logical_id="logical-1",
                            physical_id=physical_id,
                            state="GC_PENDING",
                            retry_count=0,
                            next_retry_at=None,
                            error_code=None,
                            eligible_at=now - timedelta(hours=offset),
                            rollback_protected=False,
                            created_at=now - timedelta(hours=offset),
                            updated_at=now,
                        )
                    )
                session.add(
                    VectorPointer(
                        pointer_id=uuid4().hex,
                        workspace_id="default",
                        vector_kind="chunk",
                        logical_id="logical-1",
                        physical_id="physical-current",
                        aggregate_revision=2,
                        generation_id=None,
                        updated_at=now,
                    )
                )
            result = await GraphGcRunner(
                repository=repository,
                stores={"chunk": store},
                owner_id="gc-worker",
            ).run_once()
            assert result.claimed == 1
            assert result.deleted == 1
            assert store.deleted == ["physical-oldest"]
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_gc_runner_records_retryable_vector_failure(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'gc-failure.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            now = datetime.now(timezone.utc)
            async with repository._sessions.begin() as session:
                for offset, physical_id in ((26, "physical-oldest"), (25, "physical-old")):
                    session.add(
                        GcJob(
                            job_id=uuid4().hex,
                            workspace_id="default",
                            vector_kind="chunk",
                            logical_id="logical-1",
                            physical_id=physical_id,
                            state="GC_PENDING",
                            retry_count=0,
                            next_retry_at=None,
                            error_code=None,
                            eligible_at=now - timedelta(hours=offset),
                            rollback_protected=False,
                            created_at=now - timedelta(hours=offset),
                            updated_at=now,
                        )
                    )
                session.add(
                    VectorPointer(
                        pointer_id=uuid4().hex,
                        workspace_id="default",
                        vector_kind="chunk",
                        logical_id="logical-1",
                        physical_id="physical-current",
                        aggregate_revision=2,
                        generation_id=None,
                        updated_at=now,
                    )
                )
            result = await GraphGcRunner(
                repository=repository,
                stores={"chunk": FakeStore(fail=True)},
                owner_id="gc-worker",
            ).run_once()
            assert result.failed == 1
            async with repository._sessions() as session:
                pointer = await session.scalar(
                    select(VectorPointer).where(
                        VectorPointer.workspace_id == "default",
                        VectorPointer.logical_id == "logical-1",
                    )
                )
                assert pointer is not None and pointer.physical_id == "physical-current"
                job = await session.scalar(select(GcJob).where(GcJob.workspace_id == "default"))
                assert job is not None
                assert job.state == "GC_FAILED"
                assert job.retry_count == 1
                assert job.next_retry_at is not None
        finally:
            await repository.close()

    asyncio.run(scenario())
