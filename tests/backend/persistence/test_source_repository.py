"""Migration-backed source-level publication repository tests run entirely offline."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, select, text, update

from backend.core.contracts import MarkdownChunk
from backend.core.documents import (
    Chunk,
    ParseDiagnostic,
    ParsedDocument,
    PreparedDocument,
    SourceSpan,
    TableData,
    TextBlock,
)
from backend.core.graph import (
    EntityEvidence,
    RelationEvidence,
    entity_logical_id,
    relation_logical_id,
    stable_hash,
)
from backend.persistence.graph_repository import (
    AsyncGraphRepository,
    EntityAggregateWrite,
    GenerationStateConflictError,
    GraphMetadataStoreError,
    RelationAggregateWrite,
    SourceLeaseConflictError,
    StaleFencingTokenError,
    VectorManifestEntry,
    VectorPointerUpdate,
    VectorTombstone,
)
from backend.persistence.models import (
    ChunkRecord,
    EntityChunkEvidence,
    EntityRecord,
    GcJob,
    RelationChunkEvidence,
    RelationRecord,
    SourceGeneration,
    SourceGenerationVector,
    SourceLease,
    SourceState,
    VectorPointer,
)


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
    expected_document_count=0,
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
        expected_document_count=expected_document_count,
        expected_chunk_count=expected_chunk_count,
    )


def _chunk(
    *,
    chunk_id: str,
    chunk_index: int,
    text: str,
    source_id: str = "src-1",
    source_version: str = "hash-1",
    document_id: str = "doc-1",
) -> Chunk:
    """Build a minimal valid Chunk for source-owned staging tests."""
    return Chunk(
        document_id=document_id,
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


def _prepared_documents(chunks: tuple[Chunk, ...]) -> tuple[PreparedDocument, ...]:
    grouped: dict[str, list[Chunk]] = {}
    for chunk in chunks:
        grouped.setdefault(chunk.document_id, []).append(chunk)
    return tuple(
        PreparedDocument(
            document=ParsedDocument(
                document_id=document_id,
                source_id=document_chunks[0].source_id,
                logical_key=document_id,
                parser_id="markdown",
                parser_version="1.0",
                content_hash=document_chunks[0].content_hash,
                blocks=tuple(
                    TextBlock(
                        block_id=block_id,
                        block_index=index,
                        kind="prose",
                        text="",
                        heading_path=(),
                        spans=(document_chunks[0].spans[0],),
                    )
                    for index, block_id in enumerate(
                        dict.fromkeys(
                            block_id
                            for chunk in document_chunks
                            for block_id in chunk.contributing_block_ids
                        )
                    )
                ),
                source_boundaries=(0,),
            ),
            chunks=tuple(document_chunks),
        )
        for document_id, document_chunks in grouped.items()
    )


async def _stage_source_snapshot(
    repository: AsyncGraphRepository,
    generation,
    chunks: tuple[Chunk, ...],
) -> None:
    await repository.stage_source_documents(
        generation=generation,
        documents=_prepared_documents(chunks),
    )
    await repository.stage_source_chunks(generation=generation, chunks=chunks)


async def _stage_vector_manifest(
    repository: AsyncGraphRepository,
    generation,
    pointers: tuple[VectorPointerUpdate, ...],
) -> None:
    await repository.stage_source_vector_manifest(
        generation=generation,
        entries=tuple(
            VectorManifestEntry(pointer.kind, pointer.logical_id, pointer.physical_id)
            for pointer in pointers
        ),
    )


def test_source_lease_lifecycle_and_conflict(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'source_lease.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(source_id="src-1", owner_id="worker-a")
            assert grant.source_id == "src-1"
            assert grant.fencing_token == 1

            renewed = await repository.renew_source_lease(grant)
            assert renewed.fencing_token == grant.fencing_token
            assert renewed.expires_at > grant.expires_at

            with pytest.raises(SourceLeaseConflictError):
                await repository.acquire_source_lease(source_id="src-1", owner_id="worker-b")

            # Same owner re-acquires, incrementing the fencing token.
            grant2 = await repository.acquire_source_lease(source_id="src-1", owner_id="worker-a")
            assert grant2.fencing_token == 2

            with pytest.raises(StaleFencingTokenError):
                await repository.renew_source_lease(grant)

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
            assert await repository.retrieval_cache_version() == 0

            grant = await repository.acquire_source_lease(source_id="src-1", owner_id="worker-a")
            generation = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-1")
            )
            assert generation.state == "PREPARING"
            assert generation.source_generation_id == "sgen-1"

            preparing = await repository.current_source_state("src-1")
            assert preparing.status == "indexing"

            with pytest.raises(StaleFencingTokenError):
                await repository.transition_source_generation(
                    generation=replace(generation, fencing_token=generation.fencing_token + 1),
                    expected_state="PREPARING",
                    next_state="VECTOR_WRITTEN",
                )

            # Publish requires VECTOR_WRITTEN; a PREPARING generation is rejected.
            with pytest.raises(GenerationStateConflictError):
                await repository.publish_source_generation(
                    grant=grant, generation=generation, pointers=()
                )
            assert await repository.retrieval_cache_version() == 0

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
            assert await repository.retrieval_cache_version() == 1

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
            grant = await repository.acquire_source_lease(source_id="src-2", owner_id="worker-a")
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
            grant2 = await repository.acquire_source_lease(source_id="src-3", owner_id="worker-a")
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


def test_recovery_marks_generation_abandoned_after_lease_replacement(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'source_replaced_lease.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            first_grant = await repository.acquire_source_lease(
                source_id="src-replaced",
                owner_id="worker-a",
            )
            first_generation = await repository.begin_source_generation(
                **_begin(first_grant, source_generation_id="sgen-replaced-old")
            )
            async with repository._sessions.begin() as session:
                await session.execute(
                    update(SourceLease)
                    .where(
                        SourceLease.workspace_id == repository.workspace_id,
                        SourceLease.source_id == first_grant.source_id,
                    )
                    .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
                )

            replacement_grant = await repository.acquire_source_lease(
                source_id="src-replaced",
                owner_id="worker-b",
            )
            replacement_generation = await repository.begin_source_generation(
                **_begin(
                    replacement_grant,
                    source_generation_id="sgen-replaced-new",
                    content_hash="hash-new",
                )
            )

            assert replacement_grant.fencing_token > first_grant.fencing_token
            assert await repository.recovery_backlog() == 1
            assert await repository.recover_abandoned_source_generations() == 1
            async with repository._sessions() as session:
                old_state = await session.scalar(
                    select(SourceGeneration.state).where(
                        SourceGeneration.source_generation_id
                        == first_generation.source_generation_id
                    )
                )
                new_state = await session.scalar(
                    select(SourceGeneration.state).where(
                        SourceGeneration.source_generation_id
                        == replacement_generation.source_generation_id
                    )
                )
            assert old_state == "FAILED"
            assert new_state == "PREPARING"
            assert await repository.release_source_lease(replacement_grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_abandoned_source_vector_manifest_enters_recoverable_gc(
    tmp_path: Path,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'source_manifest_recovery.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(
                source_id="src-orphan", owner_id="worker-a"
            )
            generation = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-orphan")
            )
            await repository.stage_source_documents(generation=generation, documents=())
            await repository.stage_source_chunks(generation=generation, chunks=())
            await repository.stage_source_vector_manifest(
                generation=generation,
                entries=(VectorManifestEntry("chunk", "orphan-chunk", "physical-orphan-chunk"),),
            )
            await repository.release_source_lease(grant)

            assert await repository.recovery_backlog() == 1
            assert await repository.recover_abandoned_source_generations() == 1
            assert await repository.recovery_backlog() == 0
            async with repository._sessions() as session:
                jobs = tuple(
                    await session.scalars(
                        select(GcJob).where(
                            GcJob.workspace_id == repository.workspace_id,
                            GcJob.physical_id == "physical-orphan-chunk",
                        )
                    )
                )
                assert len(jobs) == 1
                assert jobs[0].state == "GC_PENDING"
                assert not jobs[0].rollback_protected
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_manifest_restage_retains_retry_vectors_until_publish_gc(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'source_manifest_retry.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(source_id="src-1", owner_id="worker-a")
            generation = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-retry")
            )
            chunks = (_chunk(chunk_id="current-chunk", chunk_index=0, text="Current text."),)
            await _stage_source_snapshot(repository, generation, chunks)
            current = VectorManifestEntry("chunk", "current-chunk", "physical-current")
            retry_only = VectorManifestEntry("chunk", "retry-only-chunk", "physical-retry-only")

            await repository.stage_source_vector_manifest(
                generation=generation,
                entries=(current, retry_only),
            )
            await repository.stage_source_vector_manifest(
                generation=generation,
                entries=(current,),
            )

            async with repository._sessions() as session:
                manifested = tuple(
                    await session.scalars(
                        select(SourceGenerationVector).where(
                            SourceGenerationVector.source_generation_id
                            == generation.source_generation_id
                        )
                    )
                )
            assert {row.physical_id for row in manifested} == {
                "physical-current",
                "physical-retry-only",
            }

            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(
                grant=grant,
                generation=vector_written,
                pointers=(VectorPointerUpdate("chunk", "current-chunk", "physical-current", 1),),
            )

            async with repository._sessions() as session:
                jobs = tuple(
                    await session.scalars(
                        select(GcJob).where(
                            GcJob.workspace_id == repository.workspace_id,
                            GcJob.physical_id.in_(("physical-current", "physical-retry-only")),
                        )
                    )
                )
            assert [job.physical_id for job in jobs] == ["physical-retry-only"]
            assert not jobs[0].rollback_protected

            gc_grant = await repository.acquire_gc_lease(owner_id="gc-worker")
            claims = await repository.claim_gc_jobs(
                grant=gc_grant,
                retention_versions=2,
            )
            assert [claim.physical_id for claim in claims] == ["physical-retry-only"]
            assert await repository.release_gc_lease(gc_grant)
            assert await repository.release_source_lease(grant)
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

            grant_a = await workspace_a.acquire_source_lease(source_id="src-1", owner_id="w")
            await workspace_a.begin_source_generation(
                **_begin(grant_a, source_generation_id="sgen-a")
            )

            # Workspace b cannot see workspace a's source state.
            assert (await workspace_b.current_source_state("src-1")).status is None

            # b can lease the same source_id independently.
            grant_b = await workspace_b.acquire_source_lease(source_id="src-1", owner_id="w")
            assert grant_b.fencing_token == 1

            await workspace_a.release_source_lease(grant_a)
            await workspace_b.release_source_lease(grant_b)
        finally:
            await workspace_a.close()
            await workspace_b.close()

    asyncio.run(scenario())


def test_stage_source_chunks_and_publish_with_pointers(tmp_path: Path) -> None:
    """Slice 3c: stage_source_chunks + full publish_source_generation."""
    database_url = f"sqlite:///{tmp_path / 'source_stage_publish.sqlite3'}"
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
                _chunk(
                    chunk_id="c0", chunk_index=0, text="First paragraph.", source_id="src-stage"
                ),
                _chunk(
                    chunk_id="c1", chunk_index=1, text="Second paragraph.", source_id="src-stage"
                ),
                _chunk(
                    chunk_id="c2", chunk_index=2, text="Third paragraph.", source_id="src-stage"
                ),
            )
            await _stage_source_snapshot(repository, generation, chunks)
            pointers = tuple(
                VectorPointerUpdate(
                    kind="chunk",
                    logical_id=chunk.chunk_id,
                    physical_id=f"vec-{chunk.chunk_id}",
                    aggregate_revision=chunk.chunk_index + 1,
                )
                for chunk in chunks
            )
            await _stage_vector_manifest(repository, generation, pointers)
            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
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


def test_source_document_title_page_table_and_provenance_round_trip(
    tmp_path: Path,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'source_document_roundtrip.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(
                source_id="src-table", owner_id="worker-a"
            )
            generation = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-table")
            )
            table_text = "| Name | Value |\n| --- | --- |\n| A | 1 |\n"
            span = SourceSpan(
                source_id="src-table",
                relative_locator="reports/table.md",
                page_number=2,
                start_offset=10,
                end_offset=10 + len(table_text),
                offset_basis="parsed_character",
            )
            block = TextBlock(
                block_id="block-table",
                block_index=0,
                kind="table",
                text=table_text,
                heading_path=("Quarterly",),
                spans=(span,),
                table_data=TableData(
                    state="structured",
                    faithful_text=table_text,
                    headers=("Name", "Value"),
                    rows=(("A", "1"),),
                ),
            )
            chunk = replace(
                _chunk(
                    chunk_id="chunk-table",
                    chunk_index=0,
                    text=table_text,
                    source_id="src-table",
                    document_id="doc-table",
                ),
                source_path="reports/table.md",
                heading_path=("Quarterly",),
                start_offset=10,
                end_offset=10 + len(table_text),
                contributing_block_ids=(block.block_id,),
                spans=(span,),
            )
            prepared = PreparedDocument(
                document=ParsedDocument(
                    document_id="doc-table",
                    source_id="src-table",
                    logical_key="table-report",
                    parser_id="markdown",
                    parser_version="1.0",
                    content_hash="hash-1",
                    blocks=(block,),
                    source_boundaries=tuple(range(len(table_text) + 1)),
                    title="Quarterly",
                    diagnostics=(
                        ParseDiagnostic(
                            code="EMPTY_PAGE_SKIPPED",
                            severity="warning",
                            source_id="src-table",
                            relative_locator="reports/table.md",
                            page_number=3,
                        ),
                    ),
                ),
                chunks=(chunk,),
            )
            await repository.stage_source_documents(generation=generation, documents=(prepared,))
            await repository.stage_source_chunks(generation=generation, chunks=(chunk,))
            pointers = (VectorPointerUpdate("chunk", chunk.chunk_id, "vec-table", 1),)
            await _stage_vector_manifest(repository, generation, pointers)
            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(
                grant=grant,
                generation=vector_written,
                pointers=pointers,
            )

            documents = await repository.active_source_documents("src-table")
            assert len(documents) == 1
            assert documents[0].document_id == "doc-table"
            assert documents[0].title == "Quarterly"
            assert documents[0].blocks[0].spans[0].page_number == 2
            assert documents[0].blocks[0].spans[0].offset_basis == "parsed_character"
            assert documents[0].blocks[0].table_state == "structured"
            assert documents[0].blocks[0].table_headers == ("Name", "Value")
            assert documents[0].blocks[0].table_rows == (("A", "1"),)
            assert documents[0].blocks[0].table_text == table_text
            active_chunks = await repository.get_active_chunks((chunk.chunk_id,))
            assert active_chunks[0].document_id == "doc-table"
            assert active_chunks[0].spans[0].page_number == 2
            summary = await repository.get_source_summary("src-table")
            assert summary is not None
            assert summary.media_type == "text/markdown"
            assert summary.has_warnings
            diagnostics = await repository.active_source_diagnostics("src-table")
            assert [(item.code, item.page_number) for item in diagnostics] == [
                ("EMPTY_PAGE_SKIPPED", 3)
            ]

            pending = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-table-pending")
            )
            pending_document = replace(
                prepared.document,
                diagnostics=(
                    ParseDiagnostic(
                        code="OCR_SKIPPED_PAGE",
                        severity="warning",
                        source_id="src-table",
                        relative_locator="reports/table.md",
                        page_number=9,
                    ),
                ),
            )
            await repository.stage_source_documents(
                generation=pending,
                documents=(replace(prepared, document=pending_document),),
            )
            assert [
                item.page_number for item in await repository.active_source_diagnostics("src-table")
            ] == [3]

            async with repository._sessions() as session:
                stored_chunk = await session.scalar(
                    select(ChunkRecord).where(ChunkRecord.source_generation_id == "sgen-table")
                )
                assert stored_chunk is not None
                assert stored_chunk.logical_document_id == "doc-table"
                assert stored_chunk.contributing_block_ids == '["block-table"]'
                assert '"page_number":2' in (stored_chunk.source_spans or "")
                assert '"offset_basis":"parsed_character"' in (stored_chunk.source_spans or "")
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_stage_source_chunks_rejects_wrong_source(tmp_path: Path) -> None:
    """stage_source_chunks rejects a chunk whose source_id differs."""
    database_url = f"sqlite:///{tmp_path / 'source_wrong_source.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(source_id="src-a", owner_id="worker-a")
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
            await repository.stage_source_documents(
                generation=generation,
                documents=_prepared_documents(
                    (
                        _chunk(
                            chunk_id="c0",
                            chunk_index=0,
                            text="Local chunk.",
                            source_id="src-a",
                        ),
                    )
                ),
            )
            with pytest.raises(GraphMetadataStoreError):
                await repository.stage_source_chunks(generation=generation, chunks=(wrong,))
            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_stage_source_chunks_requires_preparing_state(tmp_path: Path) -> None:
    """staging requires PREPARING; VECTOR_WRITTEN is rejected."""
    database_url = f"sqlite:///{tmp_path / 'source_state.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(source_id="src-s", owner_id="worker-a")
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
                await repository.stage_source_chunks(generation=vector_written, chunks=(chunk,))
            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_stage_source_chunks_idempotent_restage(tmp_path: Path) -> None:
    """Re-staging the same generation replaces prior staged rows."""
    database_url = f"sqlite:///{tmp_path / 'source_restage.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(source_id="src-r", owner_id="worker-a")
            generation = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-r")
            )
            first = (
                _chunk(chunk_id="c0", chunk_index=0, text="Original one.", source_id="src-r"),
                _chunk(chunk_id="c1", chunk_index=1, text="Original two.", source_id="src-r"),
            )
            await _stage_source_snapshot(repository, generation, first)
            # Re-stage with a different set; c1 disappears, c2 added.
            second = (
                _chunk(chunk_id="c0", chunk_index=0, text="Replaced one.", source_id="src-r"),
                _chunk(chunk_id="c2", chunk_index=1, text="New three.", source_id="src-r"),
            )
            await _stage_source_snapshot(repository, generation, second)
            pointers = tuple(
                VectorPointerUpdate(
                    kind="chunk",
                    logical_id=chunk.chunk_id,
                    physical_id=f"vec-{chunk.chunk_id}",
                    aggregate_revision=chunk.chunk_index + 1,
                )
                for chunk in second
            )
            await _stage_vector_manifest(repository, generation, pointers)
            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            committed = await repository.publish_source_generation(
                grant=grant,
                generation=vector_written,
                pointers=pointers,
            )
            assert committed.state == "COMMITTED"
            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_stage_source_graph_data_and_publish_all_pointer_kinds(tmp_path: Path) -> None:
    """Source graph evidence and revisions publish with the owning source generation."""
    database_url = f"sqlite:///{tmp_path / 'source_graph_stage.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(
                source_id="src-graph-stage", owner_id="worker-a"
            )
            generation = await repository.begin_source_generation(
                **_begin(
                    grant,
                    source_generation_id="sgen-graph-stage",
                    expected_chunk_count=1,
                )
            )
            chunk = _chunk(
                chunk_id="chunk-graph-stage",
                chunk_index=0,
                text="Azure uses OAuth.",
                source_id="src-graph-stage",
            )
            await _stage_source_snapshot(repository, generation, (chunk,))

            entity = EntityEvidence(
                chunk_id=chunk.chunk_id,
                name="Azure",
                entity_type="platform",
                description="Cloud platform",
                evidence_text="Azure",
            )
            relation = RelationEvidence(
                chunk_id=chunk.chunk_id,
                source="Azure",
                target="OAuth",
                description="uses",
                keywords=("auth",),
                evidence_text="Azure uses OAuth",
            )
            entity_id = entity.entity_id
            relation_id = relation.relation_id
            await repository.stage_source_graph_data(
                generation=generation,
                entity_evidence=(entity,),
                relation_evidence=(relation,),
                entities=(
                    EntityAggregateWrite(
                        entity_id=entity_id,
                        normalized_name="azure",
                        display_name="Azure",
                        entity_type="platform",
                        description="Cloud platform",
                        source_chunk_ids=(chunk.chunk_id,),
                        aggregate_revision=11,
                        physical_id="vec-entity-stage",
                    ),
                ),
                relations=(
                    RelationAggregateWrite(
                        relation_id=relation_id,
                        canonical_source="azure",
                        canonical_target="oauth",
                        keywords=("auth",),
                        description="uses",
                        weight=1,
                        source_chunk_ids=(chunk.chunk_id,),
                        aggregate_revision=12,
                        physical_id="vec-relation-stage",
                    ),
                ),
            )
            pointers = (
                VectorPointerUpdate("chunk", chunk.chunk_id, "vec-chunk-stage", 10),
                VectorPointerUpdate("entity", entity_id, "vec-entity-stage", 11),
                VectorPointerUpdate("relation", relation_id, "vec-relation-stage", 12),
            )
            await _stage_vector_manifest(repository, generation, pointers)
            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(
                grant=grant,
                generation=vector_written,
                pointers=pointers,
            )

            assert await repository.active_physical_ids(
                kind="entity", physical_ids=("vec-entity-stage",)
            ) == {"vec-entity-stage"}
            assert await repository.active_physical_ids(
                kind="relation", physical_ids=("vec-relation-stage",)
            ) == {"vec-relation-stage"}
            assert await repository.source_chunk_ids(kind="entity", logical_ids=(entity_id,)) == {
                entity_id: (chunk.chunk_id,)
            }
            assert await repository.source_chunk_ids(
                kind="relation", logical_ids=(relation_id,)
            ) == {relation_id: (chunk.chunk_id,)}
            assert await repository.source_owned_chunk_ids("src-graph-stage") == {chunk.chunk_id}
            assert await repository.source_owned_graph_ids("src-graph-stage") == (
                {entity_id},
                {relation_id},
            )
            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_publish_source_generation_rejects_missing_chunk_pointers(tmp_path: Path) -> None:
    """A non-empty source cannot commit without its staged chunk pointers."""
    database_url = f"sqlite:///{tmp_path / 'source_missing_pointers.sqlite3'}"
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
            await _stage_source_snapshot(
                repository,
                generation,
                (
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


def test_source_pointer_transfer_switches_active_retrieval_domain(tmp_path: Path) -> None:
    """Moving a pointer to the source domain hides legacy data and exposes source data."""
    database_url = f"sqlite:///{tmp_path / 'source_pointer_transfer.sqlite3'}"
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
            legacy_entity_id = entity_logical_id("Legacy only")
            await repository.stage_graph_data(
                generation=document_generation,
                entity_evidence=(
                    EntityEvidence(
                        "shared-chunk",
                        "Legacy only",
                        "topic",
                        "Legacy description",
                        "Legacy only",
                    ),
                ),
                relation_evidence=(),
                entities=(
                    EntityAggregateWrite(
                        legacy_entity_id,
                        "legacy only",
                        "Legacy only",
                        "topic",
                        "Legacy description",
                        ("shared-chunk",),
                        1,
                        "vec-legacy-entity",
                    ),
                ),
                relations=(),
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
                    VectorPointerUpdate(
                        kind="entity",
                        logical_id=legacy_entity_id,
                        physical_id="vec-legacy-entity",
                        aggregate_revision=1,
                    ),
                ),
            )
            assert (
                len(
                    await repository.active_entity_evidence(
                        logical_ids=(legacy_entity_id,),
                        excluding_document_id="unrelated",
                    )
                )
                == 1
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
            source_chunks = (
                _chunk(
                    chunk_id="shared-chunk",
                    chunk_index=0,
                    text="Source text.",
                    source_id="src-new",
                    document_id="doc-source",
                ),
            )
            await _stage_source_snapshot(repository, source_generation, source_chunks)
            source_pointers = (
                VectorPointerUpdate(
                    kind="chunk",
                    logical_id="shared-chunk",
                    physical_id="vec-source",
                    aggregate_revision=2,
                ),
            )
            await _stage_vector_manifest(repository, source_generation, source_pointers)
            source_vector_written = await repository.transition_source_generation(
                generation=source_generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(
                grant=source_grant,
                generation=source_vector_written,
                pointers=source_pointers,
            )

            assert await repository.active_physical_ids(
                kind="chunk", physical_ids=("vec-source",)
            ) == {"vec-source"}
            assert (
                await repository.active_physical_ids(kind="chunk", physical_ids=("vec-legacy",))
                == set()
            )
            active_chunks = await repository.get_active_chunks(("shared-chunk",))
            assert [(chunk.document_id, chunk.text) for chunk in active_chunks] == [
                ("doc-source", "Source text.")
            ]
            assert (
                await repository.active_entity_evidence(
                    logical_ids=(legacy_entity_id,),
                    excluding_document_id="unrelated",
                )
                == ()
            )
            assert (await repository.validate_source_pointers(source_id="src-new")).drift_count == 0

            assert await repository.release_document_lease(document_grant)
            assert await repository.release_source_lease(source_grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_validate_source_pointers_detects_drift_beyond_sample(tmp_path: Path) -> None:
    """The audit counts all drift while returning only the requested sample."""
    database_url = f"sqlite:///{tmp_path / 'source_drift.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(source_id="src-d", owner_id="worker-a")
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
            await _stage_source_snapshot(repository, gen1, chunks1)
            pointers1 = tuple(
                VectorPointerUpdate(
                    kind="chunk",
                    logical_id=chunk.chunk_id,
                    physical_id=f"vec-v1-{chunk.chunk_id}",
                    aggregate_revision=1,
                )
                for chunk in chunks1
            )
            await _stage_vector_manifest(repository, gen1, pointers1)
            vw1 = await repository.transition_source_generation(
                generation=gen1,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(
                grant=grant,
                generation=vw1,
                pointers=pointers1,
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
            await _stage_source_snapshot(repository, gen2, chunks2)
            pointers2 = tuple(
                VectorPointerUpdate(
                    kind="chunk",
                    logical_id=chunk.chunk_id,
                    physical_id=f"vec-v2-{chunk.chunk_id}",
                    aggregate_revision=2,
                )
                for chunk in chunks2
            )
            await _stage_vector_manifest(repository, gen2, pointers2)
            vw2 = await repository.transition_source_generation(
                generation=gen2,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(
                grant=grant,
                generation=vw2,
                pointers=pointers2,
            )

            audit = await repository.validate_source_pointers(source_id="src-d")
            assert audit.active_source_generation_id == "sgen-d2"
            assert audit.drift_count == 0
            assert await repository.active_physical_ids(
                kind="chunk",
                physical_ids=tuple(f"vec-v2-c{index}" for index in range(3)),
            ) == {f"vec-v2-c{index}" for index in range(3)}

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

            limited = await repository.validate_source_pointers(source_id="src-d", sample_limit=1)
            assert limited.drift_count == 3
            assert limited.drifted_sample == ("chunk:c0->sgen-d1",)

            count_only = await repository.validate_source_pointers(
                source_id="src-d", sample_limit=0
            )
            assert count_only.drift_count == 3
            assert count_only.drifted_sample == ()
            assert (
                await repository.active_physical_ids(
                    kind="chunk",
                    physical_ids=tuple(f"vec-v2-c{index}" for index in range(3)),
                )
                == set()
            )

            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_validate_source_pointers_unknown_source(tmp_path: Path) -> None:
    """An unknown source yields an empty audit with no active generation."""
    database_url = f"sqlite:///{tmp_path / 'source_unknown.sqlite3'}"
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
    database_url = f"sqlite:///{tmp_path / 'source_tomb.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(source_id="src-t", owner_id="worker-a")
            gen1 = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-t1", content_hash="hash-t1")
            )
            await _stage_source_snapshot(
                repository,
                gen1,
                (_chunk(chunk_id="c0", chunk_index=0, text="body.", source_id="src-t"),),
            )
            ptr = VectorPointerUpdate(
                kind="chunk", logical_id="c0", physical_id="vec-t1", aggregate_revision=1
            )
            await _stage_vector_manifest(repository, gen1, (ptr,))
            vw1 = await repository.transition_source_generation(
                generation=gen1,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(grant=grant, generation=vw1, pointers=(ptr,))
            assert await repository.retrieval_cache_version() == 1
            assert await repository.active_physical_ids(kind="chunk", physical_ids=("vec-t1",)) == {
                "vec-t1"
            }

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
            assert await repository.retrieval_cache_version() == 1

            tombstone = VectorTombstone(kind="chunk", logical_id="c0")
            committed = await repository.publish_source_generation(
                grant=grant,
                generation=vw2,
                pointers=(),
                tombstones=(tombstone,),
            )
            assert committed.state == "COMMITTED"
            assert committed.tombstone is True
            assert await repository.retrieval_cache_version() == 2
            state = await repository.current_source_state("src-t")
            assert state.status == "deleted"
            assert (await repository.validate_source_pointers(source_id="src-t")).drift_count == 0
            assert (
                await repository.active_physical_ids(kind="chunk", physical_ids=("vec-t1",))
                == set()
            )
            assert await repository.get_active_chunks(("c0",)) == ()
            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_source_owned_graph_pointer_requires_active_source_generation(tmp_path: Path) -> None:
    """Entity/relation vector candidates are visible only for the active source generation."""
    database_url = f"sqlite:///{tmp_path / 'source_graph_pointer.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(
                source_id="src-graph", owner_id="worker-a"
            )
            generation = await repository.begin_source_generation(
                **_begin(grant, source_generation_id="sgen-graph")
            )
            await repository.stage_source_documents(generation=generation, documents=())
            await repository.stage_source_chunks(generation=generation, chunks=())
            await repository.stage_source_graph_data(
                generation=generation,
                entity_evidence=(),
                relation_evidence=(),
                entities=(
                    EntityAggregateWrite(
                        entity_id="ent-source",
                        normalized_name="source",
                        display_name="Source",
                        entity_type=None,
                        description="Source entity",
                        source_chunk_ids=(),
                        aggregate_revision=1,
                        physical_id="vec-ent-source",
                    ),
                ),
                relations=(),
            )
            pointers = (VectorPointerUpdate("entity", "ent-source", "vec-ent-source", 1),)
            await _stage_vector_manifest(repository, generation, pointers)

            assert (
                await repository.active_physical_ids(
                    kind="entity", physical_ids=("vec-ent-source",)
                )
                == set()
            )

            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(
                grant=grant,
                generation=vector_written,
                pointers=pointers,
            )
            assert await repository.active_physical_ids(
                kind="entity", physical_ids=("vec-ent-source",)
            ) == {"vec-ent-source"}

            async with repository._sessions.begin() as session:
                pointer = await session.scalar(
                    select(VectorPointer).where(
                        VectorPointer.workspace_id == repository.workspace_id,
                        VectorPointer.vector_kind == "entity",
                        VectorPointer.logical_id == "ent-source",
                    )
                )
                assert pointer is not None
                pointer.source_generation_id = "sgen-stale"

            assert (
                await repository.active_physical_ids(
                    kind="entity", physical_ids=("vec-ent-source",)
                )
                == set()
            )
            assert await repository.release_source_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_source_owned_graph_evidence_requires_active_source_generation(tmp_path: Path) -> None:
    """Graph neighborhoods and source mappings ignore evidence from stale source chunks."""
    database_url = f"sqlite:///{tmp_path / 'source_graph_evidence.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_source_lease(
                source_id="src-evidence", owner_id="worker-a"
            )
            generation = await repository.begin_source_generation(
                **_begin(
                    grant,
                    source_generation_id="sgen-evidence",
                    expected_chunk_count=1,
                )
            )
            chunk = _chunk(
                chunk_id="chunk-evidence",
                chunk_index=0,
                text="Azure uses OAuth.",
                source_id="src-evidence",
            )
            await _stage_source_snapshot(repository, generation, (chunk,))
            chunk_pointers = (
                VectorPointerUpdate(
                    kind="chunk",
                    logical_id=chunk.chunk_id,
                    physical_id="vec-evidence",
                    aggregate_revision=1,
                ),
            )
            await _stage_vector_manifest(repository, generation, chunk_pointers)
            vector_written = await repository.transition_source_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(
                grant=grant,
                generation=vector_written,
                pointers=chunk_pointers,
            )

            entity_id = entity_logical_id("Azure")
            relation_id = relation_logical_id("Azure", "OAuth")
            now = datetime.now(timezone.utc)
            async with repository._sessions.begin() as session:
                chunk_row = await session.scalar(
                    select(ChunkRecord).where(
                        ChunkRecord.workspace_id == repository.workspace_id,
                        ChunkRecord.source_generation_id == "sgen-evidence",
                        ChunkRecord.chunk_id == chunk.chunk_id,
                    )
                )
                assert chunk_row is not None
                entity_pk = stable_hash(f"{repository.workspace_id}\0{entity_id}")
                relation_pk = stable_hash(f"{repository.workspace_id}\0{relation_id}")
                session.add_all(
                    (
                        EntityRecord(
                            entity_pk=entity_pk,
                            workspace_id=repository.workspace_id,
                            entity_id=entity_id,
                            normalized_name="azure",
                            display_name="Azure",
                            entity_type="platform",
                            description="Cloud platform",
                            aggregate_revision=1,
                            tombstoned=False,
                            source_generation_id="sgen-evidence",
                            updated_at=now,
                        ),
                        RelationRecord(
                            relation_pk=relation_pk,
                            workspace_id=repository.workspace_id,
                            relation_id=relation_id,
                            canonical_source="azure",
                            canonical_target="oauth",
                            keywords="auth",
                            description="uses",
                            weight=1,
                            aggregate_revision=1,
                            tombstoned=False,
                            source_generation_id="sgen-evidence",
                            updated_at=now,
                        ),
                        EntityChunkEvidence(
                            evidence_id="source-entity-evidence",
                            workspace_id=repository.workspace_id,
                            entity_pk=entity_pk,
                            chunk_pk=chunk_row.chunk_pk,
                            evidence_text="Azure",
                            description="Cloud platform",
                            entity_type="platform",
                            created_at=now,
                        ),
                        RelationChunkEvidence(
                            evidence_id="source-relation-evidence",
                            workspace_id=repository.workspace_id,
                            relation_pk=relation_pk,
                            chunk_pk=chunk_row.chunk_pk,
                            evidence_text="Azure uses OAuth",
                            description="uses",
                            keywords="auth",
                            weight_contribution=1,
                            created_at=now,
                        ),
                    )
                )

            assert await repository.source_chunk_ids(kind="entity", logical_ids=(entity_id,)) == {
                entity_id: ("chunk-evidence",)
            }
            assert await repository.source_chunk_ids(
                kind="relation", logical_ids=(relation_id,)
            ) == {relation_id: ("chunk-evidence",)}
            neighborhood = await repository.graph_neighborhood(
                entity_ids=(entity_id,), relation_ids=(relation_id,)
            )
            assert [item.entity_id for item in neighborhood.seed_entities] == [entity_id]
            assert [item.relation_id for item in neighborhood.seed_relations] == [relation_id]

            async with repository._sessions.begin() as session:
                source = await session.get(SourceState, (repository.workspace_id, "src-evidence"))
                assert source is not None
                source.active_source_generation_id = "sgen-stale"

            assert await repository.source_chunk_ids(kind="entity", logical_ids=(entity_id,)) == {}
            stale = await repository.graph_neighborhood(
                entity_ids=(entity_id,), relation_ids=(relation_id,)
            )
            assert stale.seed_entities == ()
            assert stale.seed_relations == ()
            assert stale.missing_entity_ids == (entity_id,)
            assert stale.missing_relation_ids == (relation_id,)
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
            source_b_chunks = (
                _chunk(
                    chunk_id="chunk-owned-by-b",
                    chunk_index=0,
                    text="Owned by source B.",
                    source_id="src-owner-b",
                ),
            )
            await _stage_source_snapshot(repository, source_b_generation, source_b_chunks)
            source_b_pointers = (
                VectorPointerUpdate(
                    kind="chunk",
                    logical_id="chunk-owned-by-b",
                    physical_id="vec-owned-by-b",
                    aggregate_revision=1,
                ),
            )
            await _stage_vector_manifest(repository, source_b_generation, source_b_pointers)
            source_b_generation = await repository.transition_source_generation(
                generation=source_b_generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_source_generation(
                grant=source_b_grant,
                generation=source_b_generation,
                pointers=source_b_pointers,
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
                    tombstones=(VectorTombstone(kind="chunk", logical_id="chunk-owned-by-b"),),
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
            await _stage_source_snapshot(
                repository,
                generation,
                (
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


def test_reindex_source_ownership_migration_is_additive_and_reversible(
    tmp_path: Path,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'reindex_source_migration.sqlite3'}"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "20260725_chunk_source_constraints")
    engine = create_engine(database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO reindex_jobs "
                    "(job_id, workspace_id, state, requested_by, created_at, updated_at) "
                    "VALUES ('job-1', 'default', 'PENDING', 'admin', "
                    "'2026-07-26 00:00:00', '2026-07-26 00:00:00')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO reindex_job_items "
                    "(item_id, job_id, document_id, state, retry_count, updated_at) "
                    "VALUES ('item-1', 'job-1', 'doc-1', 'PENDING', 0, "
                    "'2026-07-26 00:00:00')"
                )
            )

        command.upgrade(config, "head")
        assert "source_generation_diagnostics" in inspect(engine).get_table_names()
        columns = {column["name"] for column in inspect(engine).get_columns("reindex_job_items")}
        assert "source_id" in columns
        with engine.begin() as connection:
            connection.execute(
                text("UPDATE reindex_job_items SET source_id = 'source-1' WHERE item_id = 'item-1'")
            )
            row = connection.execute(
                text(
                    "SELECT document_id, source_id FROM reindex_job_items WHERE item_id = 'item-1'"
                )
            ).one()
        assert tuple(row) == ("doc-1", "source-1")

        command.downgrade(config, "20260725_chunk_source_constraints")
        assert "source_generation_diagnostics" not in inspect(engine).get_table_names()
        assert "source_id" not in {
            column["name"] for column in inspect(engine).get_columns("reindex_job_items")
        }
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT document_id FROM reindex_job_items WHERE item_id = 'item-1'")
                ).scalar_one()
                == "doc-1"
            )

        command.upgrade(config, "head")
        assert "source_generation_diagnostics" in inspect(engine).get_table_names()
        assert "source_id" in {
            column["name"] for column in inspect(engine).get_columns("reindex_job_items")
        }
    finally:
        engine.dispose()
