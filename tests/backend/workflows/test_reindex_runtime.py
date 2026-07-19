"""Resumable reindex coordination stays offline and reports only safe failures."""

import asyncio
from dataclasses import dataclass
from pathlib import Path

from alembic import command
from alembic.config import Config

from backend.persistence.graph_repository import AsyncGraphRepository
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
