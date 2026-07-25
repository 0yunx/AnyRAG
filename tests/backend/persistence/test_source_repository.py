"""Migration-backed source-level publication repository tests run entirely offline."""

import asyncio
from dataclasses import replace
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest

from backend.persistence.graph_repository import (
    AsyncGraphRepository,
    GenerationStateConflictError,
    SourceLeaseConflictError,
    StaleFencingTokenError,
)


def _upgrade(database_url: str) -> None:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


def _begin(grant, *, source_generation_id, content_hash="hash-1", source_id=None):
    """Helper kwargs for begin_source_generation; kept inline for readability."""
    return dict(
        grant=grant,
        relative_path="docs/guide.md",
        file_name="guide.md",
        media_type="text/markdown",
        content_hash=content_hash,
        source_version=content_hash,
        parser_id="markdown",
        parser_version="1.0",
        chunking_policy_identity="cp-v1",
        collection_identity="graph-v1",
        source_generation_id=source_generation_id,
        expected_document_count=1,
        expected_chunk_count=3,
    )


def test_source_lease_lifecycle_and_conflict(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'source_lease.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(
                source_id="src-1", owner_id="worker-a"
            )
            assert grant.source_id == "src-1"
            assert grant.fencing_token == 1

            with pytest.raises(SourceLeaseConflictError):
                await repository.acquire_source_lease(
                    source_id="src-1", owner_id="worker-b"
                )

            # Same owner re-acquires, incrementing the fencing token.
            grant2 = await repository.acquire_source_lease(
                source_id="src-1", owner_id="worker-a"
            )
            assert grant2.fencing_token == 2

            assert await repository.release_source_lease(grant2)
            assert not await repository.release_source_lease(grant2)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_source_generation_publish_round_trip(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'source_publish.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            assert (await repository.current_source_state("src-1")).status is None

            grant = await repository.acquire_source_lease(
                source_id="src-1", owner_id="worker-a"
            )
            generation = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-1")
            )
            assert generation.state == "PREPARING"
            assert generation.source_generation_id == "sgen-1"

            preparing = await repository.current_source_state("src-1")
            assert preparing.status == "indexing"

            with pytest.raises(StaleFencingTokenError):
                await repository.transition_source_generation(
                    generation=replace(
                        generation, fencing_token=generation.fencing_token + 1
                    ),
                    expected_state="PREPARING",
                    next_state="VECTOR_WRITTEN",
                )

            # Publish requires VECTOR_WRITTEN; a PREPARING generation is rejected.
            with pytest.raises(GenerationStateConflictError):
                await repository.publish_source_generation(
                    grant=grant, generation=generation
                )

            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            assert vector_written.state == "VECTOR_WRITTEN"

            committed = await repository.publish_source_generation(
                grant=grant, generation=vector_written
            )
            assert committed.state == "COMMITTED"

            indexed = await repository.current_source_state("src-1")
            assert indexed.status == "indexed"
            assert indexed.content_hash == "hash-1"
            assert indexed.parser_id == "markdown"
            assert indexed.chunking_policy_identity == "cp-v1"
            assert indexed.collection_identity == "graph-v1"

            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_source_generation_failure_and_recovery(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'source_recover.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            # Explicit failure path.
            grant = await repository.acquire_source_lease(
                source_id="src-2", owner_id="worker-a"
            )
            generation = await repository.begin_source_generation(
                **_begin(
                    grant,
                    source_generation_id="sgen-2",
                    content_hash="hash-2",
                )
            )
            await repository.mark_source_generation_failed(
                generation=generation, error_code="embed_failed"
            )
            assert (await repository.current_source_state("src-2")).status == "failed"

            # Abandoned generation: lease released before publish.
            grant2 = await repository.acquire_source_lease(
                source_id="src-3", owner_id="worker-a"
            )
            await repository.begin_source_generation(
                **_begin(
                    grant2,
                    source_generation_id="sgen-3",
                    content_hash="hash-3",
                )
            )
            await repository.release_source_lease(grant2)

            recovered = await repository.recover_abandoned_source_generations()
            assert recovered == 1
            assert (await repository.current_source_state("src-3")).status == "failed"
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_source_state_workspace_isolation(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'source_ws.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        workspace_a = AsyncGraphRepository(database_url, workspace_id="ws-a")
        workspace_b = AsyncGraphRepository(database_url, workspace_id="ws-b")
        try:
            await workspace_a.ensure_workspace()
            await workspace_b.ensure_workspace()

            grant_a = await workspace_a.acquire_source_lease(
                source_id="src-1", owner_id="w"
            )
            await workspace_a.begin_source_generation(
                **_begin(grant_a, source_generation_id="sgen-a")
            )

            # Workspace b cannot see workspace a's source state.
            assert (await workspace_b.current_source_state("src-1")).status is None

            # b can lease the same source_id independently.
            grant_b = await workspace_b.acquire_source_lease(
                source_id="src-1", owner_id="w"
            )
            assert grant_b.fencing_token == 1

            await workspace_a.release_source_lease(grant_a)
            await workspace_b.release_source_lease(grant_b)
        finally:
            await workspace_a.close()
            await workspace_b.close()

    asyncio.run(scenario())
