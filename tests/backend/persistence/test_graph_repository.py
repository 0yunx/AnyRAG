"""Migration-backed async graph repository tests run entirely offline."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest

from backend.core.contracts import CHUNKING_POLICY_VERSION, MarkdownChunk
from backend.persistence.graph_repository import (
    AsyncGraphRepository,
    DocumentLeaseConflictError,
    GcLeaseConflictError,
    StaleFencingTokenError,
    VectorPointerUpdate,
)
from backend.persistence.models import GcJob
from backend.persistence.extraction_cache import SqlLlmCache


def _upgrade(database_url: str) -> None:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


def test_fenced_generation_publish_and_authoritative_chunk_read(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'graph.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_document_lease(document_id="doc", owner_id="worker-a")
            generation = await repository.begin_generation(
                grant=grant,
                source_path="guide.md",
                content_hash="content-hash",
                chunking_policy_version=CHUNKING_POLICY_VERSION,
                generation_id="generation-1",
            )
            await repository.store_chunks(
                generation=generation,
                chunks=[
                    MarkdownChunk(
                        "doc",
                        "doc:hash:0",
                        0,
                        "# Guide",
                        "guide.md",
                        "content-hash",
                        CHUNKING_POLICY_VERSION,
                    )
                ],
            )
            vector_written = await repository.transition_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            committed = await repository.publish_generation(
                grant=grant,
                generation=vector_written,
                pointers=[VectorPointerUpdate("chunk", "doc:hash:0", "physical-1", 1)],
            )
            assert committed.state == "COMMITTED"
            chunks = await repository.get_active_chunks(["doc:hash:0"])
            assert len(chunks) == 1 and chunks[0].text == "# Guide"
            assert await repository.active_physical_ids(
                kind="chunk", physical_ids=["stale", "physical-1"]
            ) == {"physical-1"}
            assert await repository.release_document_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_live_lease_and_stale_fencing_are_rejected(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'lease.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_document_lease(document_id="doc", owner_id="worker-a")
            with pytest.raises(DocumentLeaseConflictError):
                await repository.acquire_document_lease(document_id="doc", owner_id="worker-b")
            generation = await repository.begin_generation(
                grant=grant,
                source_path="guide.md",
                content_hash="hash",
                chunking_policy_version=CHUNKING_POLICY_VERSION,
            )
            with pytest.raises(StaleFencingTokenError):
                await repository.transition_generation(
                    generation=replace(generation, fencing_token=grant.fencing_token + 1),
                    expected_state="PREPARING",
                    next_state="VECTOR_WRITTEN",
                )
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_llm_cache_is_workspace_isolated(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'cache.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        first = AsyncGraphRepository(database_url, workspace_id="workspace-a")
        second = AsyncGraphRepository(database_url, workspace_id="workspace-b")
        try:
            await first.ensure_workspace()
            await second.ensure_workspace()
            first_cache = SqlLlmCache(first)
            second_cache = SqlLlmCache(second)
            await first_cache.put("same-key", '{"value":"a"}')
            assert await first_cache.get("same-key") == '{"value":"a"}'
            assert await second_cache.get("same-key") is None
            await second_cache.put("same-key", '{"value":"b"}')
            assert await first_cache.get("same-key") == '{"value":"a"}'
            assert await second_cache.get("same-key") == '{"value":"b"}'
        finally:
            await first.close()
            await second.close()

    asyncio.run(scenario())


def test_gc_lease_fences_jobs_and_retains_recent_versions(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'gc.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            now = datetime.now(timezone.utc)
            async with repository._sessions.begin() as session:
                for index in range(3):
                    session.add(
                        GcJob(
                            job_id=uuid4().hex,
                            workspace_id="default",
                            vector_kind="chunk",
                            logical_id="logical-1",
                            physical_id=f"physical-{index}",
                            state="GC_RUNNING" if index == 2 else "GC_PENDING",
                            retry_count=0,
                            next_retry_at=None,
                            error_code=None,
                            eligible_at=now - timedelta(hours=25),
                            rollback_protected=True,
                            created_at=now - timedelta(hours=index + 1),
                            updated_at=(
                                now - timedelta(minutes=3) if index == 2 else now
                            ),
                        )
                    )
            grant = await repository.acquire_gc_lease(owner_id="gc-a")
            with pytest.raises(GcLeaseConflictError):
                await repository.acquire_gc_lease(owner_id="gc-b")
            claims = await repository.claim_gc_jobs(grant=grant, retention_versions=2)
            assert len(claims) == 1
            assert claims[0].physical_id == "physical-2"
            assert await repository.gc_job_ready_for_delete(
                grant=grant, job_id=claims[0].job_id
            )
            await repository.mark_gc_job_succeeded(grant=grant, job_id=claims[0].job_id)
            assert await repository.release_gc_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())
