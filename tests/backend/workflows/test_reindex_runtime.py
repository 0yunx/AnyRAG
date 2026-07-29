"""Resumable reindex coordination stays offline and reports only safe failures."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import insert, select

from backend.loaders.source_file import derive_source_id
from backend.persistence.graph_repository import AsyncGraphRepository
from backend.persistence.models import (
    ChunkRecord,
    DocumentState,
    ReindexJobItem,
    SourceGeneration,
    SourceDocumentRecord,
    SourceState,
)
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

    async def source_id_for_document(self, document_id: str) -> str:
        return f"source-{document_id}"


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
            async with repository._sessions() as session:
                item = await session.scalar(
                    select(ReindexJobItem).where(ReindexJobItem.job_id == job.job_id)
                )
            assert item is not None
            assert item.source_id == "source-doc-ok"
            await coordinator.run_once()
            assert documents.calls == ["doc-ok"]
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_cancel_job_fences_claim_and_waits_for_active_indexing(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'cancel-runtime.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        started = asyncio.Event()
        cancelled = asyncio.Event()

        class BlockingDocuments(FakeDocuments):
            async def index_document_async(self, document_id: str) -> object:
                started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    raise
                return object()

        repository = AsyncGraphRepository(database_url)
        coordinator = ReindexCoordinator(repository=repository, documents=BlockingDocuments())
        try:
            job = await coordinator.create_job(["doc-ok"])
            run_task = asyncio.create_task(coordinator.run_once())
            await asyncio.wait_for(started.wait(), timeout=1)

            cancelled_job = await coordinator.cancel_job(job.job_id)
            await asyncio.wait_for(run_task, timeout=1)

            assert cancelled.is_set()
            assert cancelled_job is not None and cancelled_job.state == "CANCELLED"
            assert [item.state for item in cancelled_job.items] == ["CANCELLED"]
            assert await coordinator.run_once() == 0
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_unified_reconciliation_queues_only_sources_missing_compatible_generation(
    tmp_path: Path,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'unified-runtime.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        documents = FakeDocuments()
        coordinator = ReindexCoordinator(repository=repository, documents=documents)
        now = datetime.now(timezone.utc)
        current_source_id = derive_source_id(
            workspace_id=repository.workspace_id,
            relative_path="current.md",
        )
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
                            "active_generation_id": "legacy-old",
                            "current_content_hash": "hash-old",
                            "chunking_policy_version": "policy-v2",
                            "collection_name": "legacy-chunks",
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
                            "active_generation_id": "legacy-current",
                            "current_content_hash": "hash-current",
                            "chunking_policy_version": "policy-v2",
                            "collection_name": "legacy-chunks",
                            "embedding_model": "BAAI/bge-m3",
                            "embedding_dimension": 1024,
                            "chunk_count": 1,
                            "status": "indexed",
                            "last_error_code": None,
                            "updated_at": now,
                        },
                    ],
                )
                session.add(
                    SourceState(
                        workspace_id=repository.workspace_id,
                        source_id=current_source_id,
                        relative_path="current.md",
                        file_name="current.md",
                        media_type="text/markdown",
                        active_source_generation_id="source-current",
                        current_source_version="version-current",
                        current_content_hash="hash-current",
                        parser_id="markdown",
                        parser_version="v1",
                        chunking_policy_identity="policy-v2",
                        collection_identity="chunk:source-vector-v1",
                        status="indexed",
                        last_error_code=None,
                        updated_at=now,
                    )
                )
                session.add(
                    SourceGeneration(
                        source_generation_id="source-current",
                        workspace_id=repository.workspace_id,
                        source_id=current_source_id,
                        fencing_token=1,
                        state="COMMITTED",
                        parser_id="markdown",
                        parser_version="v1",
                        chunking_policy_identity="policy-v2",
                        collection_identity="chunk:source-vector-v1",
                        content_hash="hash-current",
                        source_version="version-current",
                        expected_document_count=1,
                        expected_chunk_count=1,
                        expected_entity_count=0,
                        expected_relation_count=0,
                        tombstone=False,
                        attempt_id=None,
                        error_code=None,
                        created_at=now,
                        updated_at=now,
                        committed_at=now,
                    )
                )
                session.add(
                    SourceDocumentRecord(
                        source_document_pk="source-current-document",
                        workspace_id=repository.workspace_id,
                        source_generation_id="source-current",
                        source_id=current_source_id,
                        document_id="doc-current",
                        document_index=0,
                        logical_key="markdown",
                        title=None,
                        parser_id="markdown",
                        parser_version="v1",
                        content_hash="hash-current",
                        created_at=now,
                    )
                )
                session.add(
                    ChunkRecord(
                        chunk_pk="source-current-chunk",
                        workspace_id=repository.workspace_id,
                        generation_id=None,
                        document_id=current_source_id,
                        chunk_id="chunk-current",
                        chunk_index=0,
                        token_count=1,
                        heading_path="[]",
                        start_offset=0,
                        end_offset=1,
                        text="x",
                        source_path="current.md",
                        content_hash="hash-current",
                        source_generation_id="source-current",
                        logical_document_id="doc-current",
                        contributing_block_ids="[]",
                        source_spans="[]",
                        created_at=now,
                    )
                )

            first = await coordinator.reconcile_unified_sources("policy-v2")
            repeated = await coordinator.reconcile_unified_sources("policy-v2")
            assert first is not None and repeated is not None
            assert repeated.job_id == first.job_id
            assert first.requested_by == "migration:unified-parser-v1"
            assert [item.document_id for item in first.items] == ["doc-old"]
            async with repository._sessions() as session:
                item = await session.scalar(
                    select(ReindexJobItem).where(ReindexJobItem.job_id == first.job_id)
                )
            assert item is not None
            assert item.source_id == derive_source_id(
                workspace_id=repository.workspace_id,
                relative_path="old.md",
            )

            before = await coordinator.cutover_status(
                first.job_id,
                golden_parity_passed=False,
            )
            assert before is not None
            assert before.total_sources == 1
            assert before.committed_sources == 0
            assert not before.counts_match
            assert not before.ready

            old_source_id = derive_source_id(
                workspace_id=repository.workspace_id,
                relative_path="old.md",
            )
            async with repository._sessions.begin() as session:
                session.add(
                    SourceState(
                        workspace_id=repository.workspace_id,
                        source_id=old_source_id,
                        relative_path="old.md",
                        file_name="old.md",
                        media_type="text/markdown",
                        active_source_generation_id="source-old",
                        current_source_version="version-old",
                        current_content_hash="hash-old",
                        parser_id="markdown",
                        parser_version="v1",
                        chunking_policy_identity="policy-v2",
                        collection_identity="chunk:source-vector-v1",
                        status="indexed",
                        last_error_code=None,
                        updated_at=now,
                    )
                )
                session.add(
                    SourceGeneration(
                        source_generation_id="source-old-failed-attempt",
                        workspace_id=repository.workspace_id,
                        source_id=old_source_id,
                        fencing_token=0,
                        state="FAILED",
                        parser_id="markdown",
                        parser_version="v1",
                        chunking_policy_identity="policy-v2",
                        collection_identity="chunk:source-vector-v1",
                        content_hash="hash-old",
                        source_version="version-old",
                        expected_document_count=1,
                        expected_chunk_count=1,
                        expected_entity_count=0,
                        expected_relation_count=0,
                        tombstone=False,
                        attempt_id=None,
                        error_code="transient_failure",
                        created_at=now - timedelta(minutes=1),
                        updated_at=now - timedelta(minutes=1),
                        committed_at=None,
                    )
                )
                session.add(
                    SourceGeneration(
                        source_generation_id="source-old",
                        workspace_id=repository.workspace_id,
                        source_id=old_source_id,
                        fencing_token=1,
                        state="COMMITTED",
                        parser_id="markdown",
                        parser_version="v1",
                        chunking_policy_identity="policy-v2",
                        collection_identity="chunk:source-vector-v1",
                        content_hash="hash-old",
                        source_version="version-old",
                        expected_document_count=1,
                        expected_chunk_count=1,
                        expected_entity_count=0,
                        expected_relation_count=0,
                        tombstone=False,
                        attempt_id=None,
                        error_code=None,
                        created_at=now,
                        updated_at=now,
                        committed_at=now,
                    )
                )
                session.add(
                    SourceDocumentRecord(
                        source_document_pk="source-old-document",
                        workspace_id=repository.workspace_id,
                        source_generation_id="source-old",
                        source_id=old_source_id,
                        document_id="doc-old",
                        document_index=0,
                        logical_key="markdown",
                        title=None,
                        parser_id="markdown",
                        parser_version="v1",
                        content_hash="hash-old",
                        created_at=now,
                    )
                )
                session.add(
                    ChunkRecord(
                        chunk_pk="source-old-chunk",
                        workspace_id=repository.workspace_id,
                        generation_id=None,
                        document_id=old_source_id,
                        chunk_id="chunk-old",
                        chunk_index=0,
                        token_count=1,
                        heading_path="[]",
                        start_offset=0,
                        end_offset=1,
                        text="x",
                        source_path="old.md",
                        content_hash="hash-old",
                        source_generation_id="source-old",
                        logical_document_id="doc-old",
                        contributing_block_ids="[]",
                        source_spans="[]",
                        created_at=now,
                    )
                )
            claims = await repository.claim_reindex_items(
                worker_id="migration-worker",
                limit=1,
            )
            assert len(claims) == 1
            await repository.mark_reindex_item_succeeded(claims[0])

            ready = await coordinator.cutover_status(
                first.job_id,
                golden_parity_passed=True,
            )
            assert ready is not None
            assert ready.committed_sources == 1
            assert ready.failed_sources == ()
            assert ready.counts_match
            assert ready.all_items_committed
            assert ready.no_failed_generations
            assert ready.ready
            restarted = await coordinator.reconcile_unified_sources("policy-v2")
            assert restarted is not None
            assert restarted.job_id == first.job_id
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_unified_reconciliation_uses_parser_specific_policy_identity(
    tmp_path: Path,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'format-policy-runtime.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        coordinator = ReindexCoordinator(repository=repository, documents=FakeDocuments())
        now = datetime.now(timezone.utc)
        expected_policies = {
            "markdown": "markdown-policy",
            "pymupdf": "pdf-policy",
            "csv": "csv-policy",
        }
        try:
            await repository.ensure_workspace()
            async with repository._sessions.begin() as session:
                for file_name, media_type, parser_id, policy in (
                    ("report.pdf", "application/pdf", "pymupdf", "pdf-policy"),
                    ("rows.csv", "text/csv", "csv", "csv-policy"),
                ):
                    session.add(
                        SourceState(
                            workspace_id=repository.workspace_id,
                            source_id=derive_source_id(
                                workspace_id=repository.workspace_id,
                                relative_path=file_name,
                            ),
                            relative_path=file_name,
                            file_name=file_name,
                            media_type=media_type,
                            active_source_generation_id=None,
                            current_source_version="version",
                            current_content_hash="hash",
                            parser_id=parser_id,
                            parser_version="v1",
                            chunking_policy_identity=policy,
                            collection_identity="chunk:source-vector-v1",
                            status="indexed",
                            last_error_code=None,
                            updated_at=now,
                        )
                    )

            job = await coordinator.reconcile_unified_sources(
                "markdown-policy",
                policy_identity_for=expected_policies.__getitem__,
            )

            assert job is None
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
