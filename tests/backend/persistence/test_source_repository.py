"""Migration-backed source-level publication repository tests run entirely offline."""

import asyncio
from dataclasses import replace
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import select, update

from backend.core.contracts import MarkdownChunk
from backend.core.documents import Chunk, SourceSpan
from backend.persistence.graph_repository import (
    AsyncGraphRepository,
    GenerationStateConflictError,
    GraphMetadataStoreError,
    SourceLeaseConflictError,
    StaleFencingTokenError,
    VectorPointerUpdate,
    VectorTombstone,
)
from backend.persistence.models import ChunkRecord, VectorPointer


def _upgrade(database_url: str) -> None:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


def _begin(
    grant,
    *,
    source_generation_id,
    content_hash="hash-1",
    expected_chunk_count=0,
):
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
        expected_chunk_count=expected_chunk_count,
    )


def _chunk(
    *,
    chunk_id: str,
    chunk_index: int,
    text: str,
    source_id: str = "src-1",
    source_version: str = "hash-1",
) -> Chunk:
    """Build a minimal valid Chunk for source-owned staging tests."""
    return Chunk(
        document_id=source_id,
        chunk_id=chunk_id,
        chunk_index=chunk_index,
        text=text,
        source_path="docs/guide.md",
        content_hash=source_version,
        chunking_policy_version="cp-v1",
        token_count=8,
        heading_path=("Intro",),
        start_offset=0,
        end_offset=len(text),
        source_id=source_id,
        source_version=source_version,
        contributing_block_ids=("b1",),
        spans=(
            SourceSpan(
                source_id=source_id,
                relative_locator="docs/guide.md",
                start_offset=0,
                end_offset=len(text),
            ),
        ),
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
                    grant=grant, generation=generation, pointers=()
                )

            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            assert vector_written.state == "VECTOR_WRITTEN"

            committed = await repository.publish_source_generation(
                grant=grant, generation=vector_written, pointers=()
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


def test_stage_source_chunks_and_publish_with_pointers(tmp_path: Path) -> None:
    """Slice 3c: stage_source_chunks + full publish_source_generation."""
    database_url = f"sqlite:///{tmp_path / "source_stage_publish.sqlite3"}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(
                source_id="src-stage", owner_id="worker-a"
            )
            generation = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-stage")
            )

            chunks = (
                _chunk(chunk_id="c0", chunk_index=0, text="First paragraph.", source_id="src-stage"),
                _chunk(chunk_id="c1", chunk_index=1, text="Second paragraph.", source_id="src-stage"),
                _chunk(chunk_id="c2", chunk_index=2, text="Third paragraph.", source_id="src-stage"),
            )
            await repository.stage_source_chunks(generation=generation, chunks=chunks)

            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )

            pointers = tuple(
                VectorPointerUpdate(
                    kind="chunk",
                    logical_id=chunk.chunk_id,
                    physical_id=f"vec-{chunk.chunk_id}",
                    aggregate_revision=chunk.chunk_index + 1,
                )
                for chunk in chunks
            )
            committed = await repository.publish_source_generation(
                grant=grant,
                generation=vector_written,
                pointers=pointers,
            )
            assert committed.state == "COMMITTED"

            indexed = await repository.current_source_state("src-stage")
            assert indexed.status == "indexed"
            assert indexed.content_hash == "hash-1"

            audit = await repository.validate_source_pointers(source_id="src-stage")
            assert audit.active_source_generation_id == "sgen-stage"
            assert audit.drift_count == 0
            assert audit.drifted_sample == ()

            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_stage_source_chunks_rejects_wrong_source(tmp_path: Path) -> None:
    """stage_source_chunks rejects a chunk whose source_id differs."""
    database_url = f"sqlite:///{tmp_path / "source_wrong_source.sqlite3"}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(
                source_id="src-a", owner_id="worker-a"
            )
            generation = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-a")
            )
            wrong = _chunk(
                chunk_id="c0",
                chunk_index=0,
                text="Foreign chunk.",
                source_id="src-b",
                source_version="hash-b",
            )
            with pytest.raises(GraphMetadataStoreError):
                await repository.stage_source_chunks(
                    generation=generation, chunks=(wrong,)
                )
            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_stage_source_chunks_requires_preparing_state(tmp_path: Path) -> None:
    """staging requires PREPARING; VECTOR_WRITTEN is rejected."""
    database_url = f"sqlite:///{tmp_path / "source_state.sqlite3"}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(
                source_id="src-s", owner_id="worker-a"
            )
            generation = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-s")
            )
            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            chunk = _chunk(chunk_id="c0", chunk_index=0, text="One chunk.", source_id="src-s")
            with pytest.raises(GenerationStateConflictError):
                await repository.stage_source_chunks(
                    generation=vector_written, chunks=(chunk,)
                )
            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_stage_source_chunks_idempotent_restage(tmp_path: Path) -> None:
    """Re-staging the same generation replaces prior staged rows."""
    database_url = f"sqlite:///{tmp_path / "source_restage.sqlite3"}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(
                source_id="src-r", owner_id="worker-a"
            )
            generation = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-r")
            )
            first = (
                _chunk(chunk_id="c0", chunk_index=0, text="Original one.", source_id="src-r"),
                _chunk(chunk_id="c1", chunk_index=1, text="Original two.", source_id="src-r"),
            )
            await repository.stage_source_chunks(generation=generation, chunks=first)
            # Re-stage with a different set; c1 disappears, c2 added.
            second = (
                _chunk(chunk_id="c0", chunk_index=0, text="Replaced one.", source_id="src-r"),
                _chunk(chunk_id="c2", chunk_index=2, text="New three.", source_id="src-r"),
            )
            await repository.stage_source_chunks(generation=generation, chunks=second)
            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            committed = await repository.publish_source_generation(
                grant=grant,
                generation=vector_written,
                pointers=tuple(
                    VectorPointerUpdate(
                        kind="chunk",
                        logical_id=chunk.chunk_id,
                        physical_id=f"vec-{chunk.chunk_id}",
                        aggregate_revision=chunk.chunk_index + 1,
                    )
                    for chunk in second
                ),
            )
            assert committed.state == "COMMITTED"
            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_publish_source_generation_rejects_missing_chunk_pointers(tmp_path: Path) -> None:
    """A non-empty source cannot commit without its staged chunk pointers."""
    database_url = f"sqlite:///{tmp_path / "source_missing_pointers.sqlite3"}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(
                source_id="src-missing", owner_id="worker-a"
            )
            generation = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-missing")
            )
            await repository.stage_source_chunks(
                generation=generation,
                chunks=(
                    _chunk(
                        chunk_id="c0",
                        chunk_index=0,
                        text="Required chunk.",
                        source_id="src-missing",
                    ),
                ),
            )
            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )

            with pytest.raises(
                GenerationStateConflictError,
                match="Source chunk pointers do not match",
            ):
                await repository.publish_source_generation(
                    grant=grant,
                    generation=vector_written,
                    pointers=(),
                )

            state = await repository.current_source_state("src-missing")
            assert state.status == "indexing"
            assert state.source_version is None
            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_source_pointer_transfer_is_hidden_from_document_reads(tmp_path: Path) -> None:
    """Moving a pointer to the source domain clears legacy generation ownership."""
    database_url = f"sqlite:///{tmp_path / "source_pointer_transfer.sqlite3"}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            document_grant = await repository.acquire_document_lease(
                document_id="doc-legacy", owner_id="legacy-worker"
            )
            document_generation = await repository.begin_generation(
                grant=document_grant,
                source_path="docs/guide.md",
                content_hash="legacy-hash",
                chunking_policy_version="cp-v1",
                generation_id="dgen-legacy",
            )
            await repository.store_chunks(
                generation=document_generation,
                chunks=(
                    MarkdownChunk(
                        document_id="doc-legacy",
                        chunk_id="shared-chunk",
                        chunk_index=0,
                        text="Legacy text.",
                        source_path="docs/guide.md",
                        content_hash="legacy-hash",
                        chunking_policy_version="cp-v1",
                        token_count=4,
                        heading_path=(),
                        start_offset=0,
                        end_offset=12,
                    ),
                ),
            )
            document_vector_written = await repository.transition_generation(
                generation=document_generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_generation(
                grant=document_grant,
                generation=document_vector_written,
                pointers=(
                    VectorPointerUpdate(
                        kind="chunk",
                        logical_id="shared-chunk",
                        physical_id="vec-legacy",
                        aggregate_revision=1,
                    ),
                ),
            )
            assert await repository.active_physical_ids(
                kind="chunk", physical_ids=("vec-legacy",)
            ) == {"vec-legacy"}

            source_grant = await repository.acquire_source_lease(
                source_id="src-new", owner_id="source-worker"
            )
            source_generation = await repository.begin_source_generation(
                **_begin(source_grant, source_generation_id="sgen-new")
            )
            await repository.stage_source_chunks(
                generation=source_generation,
                chunks=(
                    _chunk(
                        chunk_id="shared-chunk",
                        chunk_index=0,
                        text="Source text.",
                        source_id="src-new",
                    ),
                ),
            )
            source_vector_written = await repository.transition_source_generation(
                generation=source_generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(
                grant=source_grant,
                generation=source_vector_written,
                pointers=(
                    VectorPointerUpdate(
                        kind="chunk",
                        logical_id="shared-chunk",
                        physical_id="vec-source",
                        aggregate_revision=2,
                    ),
                ),
            )

            assert await repository.active_physical_ids(
                kind="chunk", physical_ids=("vec-source",)
            ) == set()
            assert (
                await repository.validate_source_pointers(source_id="src-new")
            ).drift_count == 0

            assert await repository.release_document_lease(document_grant)
            assert await repository.release_source_lease(source_grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_validate_source_pointers_detects_drift_beyond_sample(tmp_path: Path) -> None:
    """The audit counts all drift while returning only the requested sample."""
    database_url = f"sqlite:///{tmp_path / "source_drift.sqlite3"}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(
                source_id="src-d", owner_id="worker-a"
            )
            # Generation 1: stage and publish three chunk pointers.
            gen1 = await repository.begin_source_generation(
                **_begin(
                    grant,
                    source_generation_id="sgen-d1",
                    content_hash="hash-d1",
                )
            )
            chunks1 = tuple(
                _chunk(
                    chunk_id=f"c{index}",
                    chunk_index=index,
                    text=f"v1 body {index}.",
                    source_id="src-d",
                    source_version="hash-d1",
                )
                for index in range(3)
            )
            await repository.stage_source_chunks(
                generation=gen1,
                chunks=chunks1,
            )
            vw1 = await repository.transition_source_generation(
                generation=gen1,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(
                grant=grant,
                generation=vw1,
                pointers=tuple(
                    VectorPointerUpdate(
                        kind="chunk",
                        logical_id=chunk.chunk_id,
                        physical_id=f"vec-v1-{chunk.chunk_id}",
                        aggregate_revision=1,
                    )
                    for chunk in chunks1
                ),
            )

            # Generation 2 replaces all three logical pointers.
            gen2 = await repository.begin_source_generation(
                **_begin(
                    grant,
                    source_generation_id="sgen-d2",
                    content_hash="hash-d2",
                )
            )
            chunks2 = tuple(
                _chunk(
                    chunk_id=f"c{index}",
                    chunk_index=index,
                    text=f"v2 body {index}.",
                    source_id="src-d",
                    source_version="hash-d2",
                )
                for index in range(3)
            )
            await repository.stage_source_chunks(
                generation=gen2,
                chunks=chunks2,
            )
            vw2 = await repository.transition_source_generation(
                generation=gen2,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(
                grant=grant,
                generation=vw2,
                pointers=tuple(
                    VectorPointerUpdate(
                        kind="chunk",
                        logical_id=chunk.chunk_id,
                        physical_id=f"vec-v2-{chunk.chunk_id}",
                        aggregate_revision=2,
                    )
                    for chunk in chunks2
                ),
            )

            audit = await repository.validate_source_pointers(source_id="src-d")
            assert audit.active_source_generation_id == "sgen-d2"
            assert audit.drift_count == 0

            # Simulate pointer corruption after publication. The total remains
            # three even when the diagnostic sample is bounded to one or zero.
            async with repository._sessions.begin() as session:
                await session.execute(
                    update(VectorPointer)
                    .where(
                        VectorPointer.workspace_id == repository.workspace_id,
                        VectorPointer.source_generation_id == "sgen-d2",
                    )
                    .values(source_generation_id="sgen-d1")
                )

            limited = await repository.validate_source_pointers(
                source_id="src-d", sample_limit=1
            )
            assert limited.drift_count == 3
            assert limited.drifted_sample == ("chunk:c0->sgen-d1",)

            count_only = await repository.validate_source_pointers(
                source_id="src-d", sample_limit=0
            )
            assert count_only.drift_count == 3
            assert count_only.drifted_sample == ()

            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_validate_source_pointers_unknown_source(tmp_path: Path) -> None:
    """An unknown source yields an empty audit with no active generation."""
    database_url = f"sqlite:///{tmp_path / "source_unknown.sqlite3"}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            audit = await repository.validate_source_pointers(source_id="never-seen")
            assert audit.source_id == "never-seen"
            assert audit.active_source_generation_id is None
            assert audit.drift_count == 0
            assert audit.drifted_sample == ()
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_publish_source_generation_tombstones_logical_record(tmp_path: Path) -> None:
    """A source tombstone generation removes the active pointer."""
    database_url = f"sqlite:///{tmp_path / "source_tomb.sqlite3"}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(
                source_id="src-t", owner_id="worker-a"
            )
            gen1 = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-t1", content_hash="hash-t1")
            )
            await repository.stage_source_chunks(
                generation=gen1, chunks=(_chunk(chunk_id="c0", chunk_index=0, text="body.", source_id="src-t"),)
            )
            vw1 = await repository.transition_source_generation(
                generation=gen1,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            ptr = VectorPointerUpdate(
                kind="chunk", logical_id="c0", physical_id="vec-t1", aggregate_revision=1
            )
            await repository.publish_source_generation(
                grant=grant, generation=vw1, pointers=(ptr,)
            )

            # Tombstone generation: no chunks, no new pointers, just removes
            # the prior logical record via the tombstone path.
            gen2 = await repository.begin_source_generation(
                grant=grant,
                relative_path="docs/guide.md",
                file_name="guide.md",
                media_type="text/markdown",
                content_hash="hash-t2",
                source_version="hash-t2",
                parser_id="markdown",
                parser_version="1.0",
                chunking_policy_identity="cp-v1",
                collection_identity="graph-v1",
                source_generation_id="sgen-t2",
                tombstone=True,
                expected_document_count=0,
                expected_chunk_count=0,
            )
            vw2 = await repository.transition_source_generation(
                generation=gen2,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            with pytest.raises(
                GenerationStateConflictError,
                match="Removed source pointers must be tombstoned",
            ):
                await repository.publish_source_generation(
                    grant=grant,
                    generation=vw2,
                    pointers=(),
                )

            tombstone = VectorTombstone(kind="chunk", logical_id="c0")
            committed = await repository.publish_source_generation(
                grant=grant,
                generation=vw2,
                pointers=(),
                tombstones=(tombstone,),
            )
            assert committed.state == "COMMITTED"
            assert committed.tombstone is True
            state = await repository.current_source_state("src-t")
            assert state.status == "deleted"
            assert (
                await repository.validate_source_pointers(source_id="src-t")
            ).drift_count == 0
            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_publish_source_generation_rejects_foreign_tombstone(tmp_path: Path) -> None:
    """A source publication cannot tombstone another source's active pointer."""
    database_url = f"sqlite:///{tmp_path / 'source_foreign_tombstone.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            source_b_grant = await repository.acquire_source_lease(
                source_id="src-owner-b", owner_id="worker-b"
            )
            source_b_generation = await repository.begin_source_generation(
                **_begin(source_b_grant, source_generation_id="sgen-owner-b")
            )
            await repository.stage_source_chunks(
                generation=source_b_generation,
                chunks=(
                    _chunk(
                        chunk_id="chunk-owned-by-b",
                        chunk_index=0,
                        text="Owned by source B.",
                        source_id="src-owner-b",
                    ),
                ),
            )
            source_b_generation = await repository.transition_source_generation(
                generation=source_b_generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(
                grant=source_b_grant,
                generation=source_b_generation,
                pointers=(
                    VectorPointerUpdate(
                        kind="chunk",
                        logical_id="chunk-owned-by-b",
                        physical_id="vec-owned-by-b",
                        aggregate_revision=1,
                    ),
                ),
            )

            source_a_grant = await repository.acquire_source_lease(
                source_id="src-owner-a", owner_id="worker-a"
            )
            source_a_generation = await repository.begin_source_generation(
                **_begin(source_a_grant, source_generation_id="sgen-owner-a")
            )
            source_a_generation = await repository.transition_source_generation(
                generation=source_a_generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )

            with pytest.raises(
                GenerationStateConflictError,
                match="only tombstone active pointers owned by this source",
            ):
                await repository.publish_source_generation(
                    grant=source_a_grant,
                    generation=source_a_generation,
                    pointers=(),
                    tombstones=(
                        VectorTombstone(kind="chunk", logical_id="chunk-owned-by-b"),
                    ),
                )

            async with repository._sessions() as session:
                pointer = await session.scalar(
                    select(VectorPointer).where(
                        VectorPointer.workspace_id == repository.workspace_id,
                        VectorPointer.vector_kind == "chunk",
                        VectorPointer.logical_id == "chunk-owned-by-b",
                    )
                )
            assert pointer is not None
            assert pointer.source_generation_id == "sgen-owner-b"
            assert (await repository.current_source_state("src-owner-a")).status == "indexing"
            assert (
                await repository.validate_source_pointers(source_id="src-owner-b")
            ).drift_count == 0

            assert await repository.release_source_lease(source_a_grant)
            assert await repository.release_source_lease(source_b_grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_chunk_migrations_downgrade_with_source_owned_rows(tmp_path: Path) -> None:
    """A data-bearing source schema can downgrade past generation_id nullable."""
    database_url = f"sqlite:///{tmp_path / 'source_chunk_downgrade.sqlite3'}"
    _upgrade(database_url)

    async def seed_source_chunk() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            document_grant = await repository.acquire_document_lease(
                document_id="doc-rollback", owner_id="legacy-worker"
            )
            document_generation = await repository.begin_generation(
                grant=document_grant,
                source_path="docs/legacy.md",
                content_hash="legacy-hash",
                chunking_policy_version="cp-v1",
                generation_id="dgen-rollback",
            )
            await repository.store_chunks(
                generation=document_generation,
                chunks=(
                    MarkdownChunk(
                        document_id="doc-rollback",
                        chunk_id="legacy-chunk-rollback",
                        chunk_index=0,
                        text="Legacy chunk retained across source rollback.",
                        source_path="docs/legacy.md",
                        content_hash="legacy-hash",
                        chunking_policy_version="cp-v1",
                        token_count=8,
                        heading_path=(),
                        start_offset=0,
                        end_offset=45,
                    ),
                ),
            )
            grant = await repository.acquire_source_lease(
                source_id="src-rollback", owner_id="worker-a"
            )
            generation = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-rollback")
            )
            await repository.stage_source_chunks(
                generation=generation,
                chunks=(
                    _chunk(
                        chunk_id="chunk-rollback",
                        chunk_index=0,
                        text="Discarded when the source-owned schema is rolled back.",
                        source_id="src-rollback",
                    ),
                ),
            )
        finally:
            await repository.close()

    asyncio.run(seed_source_chunk())

    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.downgrade(config, "20260724_unified_parser_sources")
    command.upgrade(config, "head")

    async def verify_source_chunks_were_discarded() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            async with repository._sessions() as session:
                chunks = tuple(
                    await session.execute(
                        select(
                            ChunkRecord.chunk_id,
                            ChunkRecord.generation_id,
                            ChunkRecord.source_generation_id,
                        )
                        .where(ChunkRecord.workspace_id == repository.workspace_id)
                        .order_by(ChunkRecord.chunk_id)
                    )
                )
            assert chunks == (("legacy-chunk-rollback", "dgen-rollback", None),)
        finally:
            await repository.close()

    asyncio.run(verify_source_chunks_were_discarded())
