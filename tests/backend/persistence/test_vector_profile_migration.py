"""Vector-profile maintenance captures and restores authoritative SQL baselines."""

import asyncio
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
import pytest

from backend.persistence.graph_repository import (
    ReindexJobItemSnapshot,
    ReindexJobSnapshot,
    build_async_engine,
)
from backend.persistence.models import DocumentState, SourceState, VectorPointer, Workspace
from backend.persistence.vector_profile_migration import VectorProfileMigrationRepository
from backend.workflows.vector_profile_migration import (
    VectorProfileMigrationCoordinator,
    VectorProfileMigrationError,
)


def _upgrade(database_url: str) -> None:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


def test_rollback_restores_sources_documents_pointers_and_cache_version(
    tmp_path: Path,
) -> None:
    database_url = f"sqlite:///{(tmp_path / 'migration.sqlite3').as_posix()}"
    _upgrade(database_url)

    async def scenario() -> None:
        now = datetime.now(timezone.utc)
        engine = build_async_engine(database_url)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions.begin() as session:
            session.add(Workspace(workspace_id="ws", index_version=7, created_at=now))
            session.add(
                SourceState(
                    workspace_id="ws",
                    source_id="source",
                    relative_path="guide.md",
                    file_name="guide.md",
                    media_type="text/markdown",
                    active_source_generation_id="source-v1",
                    current_source_version="v1",
                    current_content_hash="hash-v1",
                    parser_id="markdown",
                    parser_version="1",
                    chunking_policy_identity="policy-v1",
                    collection_identity="source-vector-v1",
                    status="indexed",
                    last_error_code=None,
                    updated_at=now,
                )
            )
            session.add(
                DocumentState(
                    document_id="doc",
                    workspace_id="ws",
                    source_path="guide.md",
                    active_generation_id="doc-v1",
                    current_content_hash="hash-v1",
                    chunking_policy_version="policy-v1",
                    collection_name="chunks-v1",
                    embedding_model="BAAI/bge-m3",
                    embedding_dimension=1024,
                    chunk_count=1,
                    status="indexed",
                    last_error_code=None,
                    updated_at=now,
                )
            )
            session.add(
                VectorPointer(
                    pointer_id="pointer-v1",
                    workspace_id="ws",
                    vector_kind="chunk",
                    logical_id="chunk",
                    physical_id="physical-v1",
                    aggregate_revision=1,
                    generation_id=None,
                    source_generation_id="source-v1",
                    updated_at=now,
                )
            )
        repository = VectorProfileMigrationRepository(database_url, workspace_id="ws")
        migration = await repository.begin(
            from_profile="openai-compatible:source-vector-v1",
            to_profile="local-bge-m3:source-vector-v2",
            expected_counts=(1, 0, 0),
        )
        assert migration.state == "MAINTENANCE"
        assert migration.baseline_index_version == 7

        async with sessions.begin() as session:
            source = await session.get(SourceState, ("ws", "source"))
            document = await session.get(DocumentState, ("doc", "ws"))
            workspace = await session.get(Workspace, "ws")
            assert source is not None and document is not None and workspace is not None
            source.active_source_generation_id = "source-v2"
            source.collection_identity = "source-vector-v2"
            document.active_generation_id = "doc-v2"
            document.collection_name = "chunks-v2"
            workspace.index_version = 8
            pointer = await session.scalar(
                select(VectorPointer).where(VectorPointer.workspace_id == "ws")
            )
            assert pointer is not None
            pointer.pointer_id = "pointer-v2"
            pointer.physical_id = "physical-v2"
            pointer.aggregate_revision = 2
            pointer.source_generation_id = "source-v2"

        await repository.set_state(
            migration.migration_id,
            "READY",
            actual_counts=(1, 0, 0),
        )
        committed = await repository.commit(
            migration.migration_id,
            actual_counts=(1, 0, 0),
            evaluation_acknowledged=True,
        )
        assert committed.state == "COMMITTED"
        assert committed.evaluation_acknowledged is True
        async with sessions() as session:
            workspace = await session.get(Workspace, "ws")
            assert workspace is not None and workspace.index_version == 9

        rolled_back = await repository.rollback(migration.migration_id)
        assert rolled_back.state == "ROLLED_BACK"
        async with sessions() as session:
            source = await session.get(SourceState, ("ws", "source"))
            document = await session.get(DocumentState, ("doc", "ws"))
            workspace = await session.get(Workspace, "ws")
            pointer = await session.scalar(
                select(VectorPointer).where(VectorPointer.workspace_id == "ws")
            )
            assert source is not None and source.active_source_generation_id == "source-v1"
            assert source.collection_identity == "source-vector-v1"
            assert document is not None and document.active_generation_id == "doc-v1"
            assert document.collection_name == "chunks-v1"
            assert workspace is not None and workspace.index_version == 7
            assert pointer is not None and pointer.physical_id == "physical-v1"
        await repository.close()
        await engine.dispose()

    asyncio.run(scenario())


def test_coordinator_requires_successful_job_counts_and_evaluation_before_commit(
    tmp_path: Path,
) -> None:
    database_url = f"sqlite:///{(tmp_path / 'coordinator.sqlite3').as_posix()}"
    _upgrade(database_url)

    async def scenario() -> None:
        now = datetime.now(timezone.utc)
        engine = build_async_engine(database_url)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions.begin() as session:
            session.add(Workspace(workspace_id="ws", index_version=0, created_at=now))
            session.add(
                VectorPointer(
                    pointer_id="pointer-v1",
                    workspace_id="ws",
                    vector_kind="chunk",
                    logical_id="chunk",
                    physical_id="physical-v1",
                    aggregate_revision=1,
                    generation_id=None,
                    source_generation_id="source-v1",
                    updated_at=now,
                )
            )

        class Reindex:
            def __init__(self) -> None:
                self.created = 0
                self.cancelled: list[str] = []
                self.job = ReindexJobSnapshot(
                    job_id="job-v2",
                    state="COMPLETED",
                    requested_by="admin",
                    created_at=now,
                    updated_at=now,
                    finished_at=now,
                    items=(
                        ReindexJobItemSnapshot(
                            item_id="item-v2",
                            document_id="doc",
                            state="SUCCEEDED",
                            retry_count=0,
                            error_code=None,
                            updated_at=now,
                        ),
                    ),
                )

            async def create_job(
                self, document_ids: Sequence[str] | None = None
            ) -> ReindexJobSnapshot:
                assert document_ids is None
                self.created += 1
                return self.job

            async def status(self, job_id: str) -> ReindexJobSnapshot | None:
                return self.job if job_id == self.job.job_id else None

            async def cancel_job(self, job_id: str) -> ReindexJobSnapshot | None:
                self.cancelled.append(job_id)
                return self.job if job_id == self.job.job_id else None

        repository = VectorProfileMigrationRepository(database_url, workspace_id="ws")
        reindex = Reindex()

        count_value = (0, 0, 0)

        async def counts() -> tuple[int, int, int]:
            return count_value

        cleanup_calls = 0

        async def cleanup() -> None:
            nonlocal cleanup_calls
            cleanup_calls += 1

        coordinator = VectorProfileMigrationCoordinator(
            repository=repository,
            reindex=reindex,
            from_profile="remote-v1",
            to_profile="local-v2",
            count_vectors=counts,
            cleanup_vectors=cleanup,
        )
        with pytest.raises(VectorProfileMigrationError) as unconfirmed:
            await coordinator.start(confirmed=False)
        assert unconfirmed.value.code == "confirmation_required"

        started = await coordinator.start(confirmed=True)
        assert started.migration is not None
        assert started.migration.state == "REBUILDING"
        assert reindex.created == 1

        await repository.set_state(
            started.migration.migration_id,
            "FAILED",
            failure_code="test_failure",
        )
        with pytest.raises(VectorProfileMigrationError) as failed_restart:
            await coordinator.start(confirmed=True)
        assert failed_restart.value.code == "vector_profile_migration_conflict"
        await coordinator.rollback(confirmed=True)
        assert reindex.cancelled == ["job-v2"]
        assert cleanup_calls == 1
        started = await coordinator.start(confirmed=True)
        assert started.migration is not None and started.migration.state == "REBUILDING"
        assert reindex.created == 2

        validating = await coordinator.status()
        assert validating.migration is not None
        assert validating.migration.state == "VALIDATING"
        count_value = (1, 0, 0)
        ready = await coordinator.status()
        assert ready.ready_to_commit is True
        assert ready.migration is not None and ready.migration.actual_counts == (1, 0, 0)
        with pytest.raises(VectorProfileMigrationError) as missing_evaluation:
            await coordinator.commit(confirmed=True, evaluation_acknowledged=False)
        assert missing_evaluation.value.code == "evaluation_required"

        committed = await coordinator.commit(
            confirmed=True,
            evaluation_acknowledged=True,
        )
        assert committed.migration is not None
        assert committed.migration.state == "COMMITTED"
        async with sessions() as session:
            workspace = await session.get(Workspace, "ws")
            assert workspace is not None and workspace.index_version == 1

        rolled_back = await coordinator.rollback(confirmed=True)
        assert rolled_back.migration is not None
        assert rolled_back.migration.state == "ROLLED_BACK"
        assert reindex.cancelled == ["job-v2", "job-v2"]
        assert cleanup_calls == 2
        async with sessions() as session:
            workspace = await session.get(Workspace, "ws")
            assert workspace is not None and workspace.index_version == 0
        await repository.close()
        await engine.dispose()

    asyncio.run(scenario())
