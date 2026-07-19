"""Migration-backed async graph repository tests run entirely offline."""

import asyncio
from dataclasses import replace
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest

from backend.core.contracts import CHUNKING_POLICY_VERSION, MarkdownChunk
from backend.persistence.graph_repository import (
    AsyncGraphRepository,
    DocumentLeaseConflictError,
    StaleFencingTokenError,
    VectorPointerUpdate,
)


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

