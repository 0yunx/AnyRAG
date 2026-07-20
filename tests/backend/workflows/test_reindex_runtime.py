"""Resumable reindex coordination stays offline and reports only safe failures."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import insert

from backend.persistence.graph_repository import AsyncGraphRepository
from backend.persistence.models import DocumentState
from backend.workflows.reindex_runtime import ReindexCoordinator


def _upgrade(database_url: str) -> None:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


@dataclass(frozen=True)
class Summary:
    document_id: str


class FakeDocuments:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def list_async(self) -> list[Summary]:
        return [Summary("doc-ok"), Summary("doc-fail")]

    async def index_document_async(self, document_id: str) -> object:
        self.calls.append(document_id)
        if document_id == "doc-fail":
            raise RuntimeError("private provider payload and stack")
        return object()


def test_reindex_coordinator_records_per_document_partial_success(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'runtime.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        documents = FakeDocuments()
        coordinator = ReindexCoordinator(
            repository=repository,
            documents=documents,
            worker_id="worker",
            concurrency=2,
            max_retries=2,
        )
        try:
            job = await coordinator.create_job()
            assert await coordinator.run_once() == 2
            assert await coordinator.run_once() == 1
            finished = await coordinator.status(job.job_id)
            assert finished is not None and finished.state == "PARTIAL_FAILED"
            failed = next(item for item in finished.items if item.state == "FAILED")
            assert failed.retry_count == 2
            assert failed.error_code == "reindex_failed"
            assert "private" not in repr(finished)
            await coordinator.check_health()
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_reindex_create_with_explicit_documents_does_not_expand_scope(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'explicit.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        documents = FakeDocuments()
        coordinator = ReindexCoordinator(repository=repository, documents=documents)
        try:
            job = await coordinator.create_job(["doc-ok"])
            assert [item.document_id for item in job.items] == ["doc-ok"]
            await coordinator.run_once()
            assert documents.calls == ["doc-ok"]
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_startup_reconciliation_queues_only_indexed_policy_mismatches(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'policy-runtime.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        coordinator = ReindexCoordinator(repository=repository, documents=FakeDocuments())
        now = datetime.now(timezone.utc)
        try:
            await repository.ensure_workspace()
            async with repository._sessions.begin() as session:
                await session.execute(
                    insert(DocumentState),
                    [
                        {
                            "document_id": "doc-old",
                            "workspace_id": repository.workspace_id,
                            "source_path": "old.md",
                            "active_generation_id": "generation-old",
                            "current_content_hash": "hash-old",
                            "chunking_policy_version": "policy-v1",
                            "collection_name": "chunks-v1",
                            "embedding_model": "BAAI/bge-m3",
                            "embedding_dimension": 1024,
                            "chunk_count": 1,
                            "status": "indexed",
                            "last_error_code": None,
                            "updated_at": now,
                        },
                        {
                            "document_id": "doc-current",
                            "workspace_id": repository.workspace_id,
                            "source_path": "current.md",
                            "active_generation_id": "generation-current",
                            "current_content_hash": "hash-current",
                            "chunking_policy_version": "policy-v2",
                            "collection_name": "chunks-v1",
                            "embedding_model": "BAAI/bge-m3",
                            "embedding_dimension": 1024,
                            "chunk_count": 1,
                            "status": "indexed",
                            "last_error_code": None,
                            "updated_at": now,
                        },
                        {
                            "document_id": "doc-failed",
                            "workspace_id": repository.workspace_id,
                            "source_path": "failed.md",
                            "active_generation_id": None,
                            "current_content_hash": "hash-failed",
                            "chunking_policy_version": "policy-v1",
                            "collection_name": "chunks-v1",
                            "embedding_model": "BAAI/bge-m3",
                            "embedding_dimension": 1024,
                            "chunk_count": 0,
                            "status": "failed",
                            "last_error_code": "indexing_unavailable",
                            "updated_at": now,
                        },
                    ],
                )

            first = await coordinator.reconcile_policy("policy-v2")
            repeated = await coordinator.reconcile_policy("policy-v2")
            assert first is not None and repeated is not None
            assert repeated.job_id == first.job_id
            assert first.requested_by == "policy:policy-v2"
            assert [item.document_id for item in first.items] == ["doc-old"]
        finally:
            await repository.close()

    asyncio.run(scenario())
