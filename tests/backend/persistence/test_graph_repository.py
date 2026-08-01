"""Migration-backed async graph repository tests run entirely offline."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import select, update

from backend.core.contracts import CHUNKING_POLICY_VERSION, MarkdownChunk
from backend.core.graph import (
    EntityEvidence,
    RelationEvidence,
    entity_logical_id,
    relation_logical_id,
)
from backend.persistence.graph_repository import (
    AsyncGraphRepository,
    DocumentLeaseConflictError,
    EntityAggregateWrite,
    GcLeaseConflictError,
    RelationAggregateWrite,
    StaleFencingTokenError,
    VectorPointerUpdate,
)
from backend.persistence.models import GcJob, GcLease, ReindexJobItem, VectorPointer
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
                        2,
                        ("Guide",),
                        0,
                        7,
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
            active_texts = await repository.list_active_chunks()
            assert active_texts == (("doc:hash:0", "# Guide"),)
            assert chunks[0].heading_path == ("Guide",)
            assert (chunks[0].start_offset, chunks[0].end_offset) == (0, 7)
            assert chunks[0].token_count == 2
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
                            updated_at=(now - timedelta(minutes=3) if index == 2 else now),
                        )
                    )
            grant = await repository.acquire_gc_lease(owner_id="gc-a")
            with pytest.raises(GcLeaseConflictError):
                await repository.acquire_gc_lease(owner_id="gc-b")
            claims = await repository.claim_gc_jobs(grant=grant, retention_versions=2)
            assert len(claims) == 1
            assert claims[0].physical_id == "physical-2"
            assert await repository.gc_job_ready_for_delete(grant=grant, job_id=claims[0].job_id)
            await repository.mark_gc_job_succeeded(grant=grant, job_id=claims[0].job_id)
            assert await repository.release_gc_lease(grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_reindex_jobs_resume_with_cas_and_record_partial_success(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'reindex.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        resumed_repository: AsyncGraphRepository | None = None
        try:
            job = await repository.create_reindex_job(
                ["doc-a", "doc-b", "doc-a"], requested_by="admin"
            )
            assert job.state == "PENDING"
            assert {item.document_id for item in job.items} == {"doc-a", "doc-b"}

            first_claim = (
                await repository.claim_reindex_items(worker_id="worker-a", limit=1, max_retries=1)
            )[0]
            renewed_claim = await repository.renew_reindex_item_claim(first_claim)
            assert renewed_claim.claim_token == first_claim.claim_token
            assert renewed_claim.claimed_at >= first_claim.claimed_at
            first_claim = renewed_claim
            async with repository._sessions.begin() as session:
                await session.execute(
                    update(ReindexJobItem)
                    .where(ReindexJobItem.item_id == first_claim.item_id)
                    .values(updated_at=datetime.now(timezone.utc) - timedelta(minutes=3))
                )
            resumed_repository = AsyncGraphRepository(database_url)
            resumed_claims = await resumed_repository.claim_reindex_items(
                worker_id="worker-b", limit=2, max_retries=1
            )
            resumed = next(
                claim for claim in resumed_claims if claim.item_id == first_claim.item_id
            )
            assert resumed.claim_token != first_claim.claim_token
            with pytest.raises(StaleFencingTokenError):
                await repository.mark_reindex_item_succeeded(first_claim, max_retries=1)
            await resumed_repository.mark_reindex_item_succeeded(resumed, max_retries=1)

            second_claim = next(
                claim for claim in resumed_claims if claim.item_id != first_claim.item_id
            )
            await resumed_repository.mark_reindex_item_failed(
                second_claim, error_code="indexing_unavailable", max_retries=1
            )
            finished = await resumed_repository.get_reindex_job(job.job_id)
            assert finished is not None and finished.state == "PARTIAL_FAILED"
            assert sorted(item.state for item in finished.items) == ["FAILED", "SUCCEEDED"]
            assert next(item for item in finished.items if item.state == "FAILED").retry_count == 1
        finally:
            if resumed_repository is not None:
                await resumed_repository.close()
            await repository.close()

    asyncio.run(scenario())


def test_worker_heartbeat_and_recovery_backlog_are_workspace_scoped(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'worker.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            await repository.heartbeat_worker(
                worker_id="worker-a",
                worker_kind="reindex",
                status="IDLE",
                successful=True,
            )
            worker = await repository.get_worker_status("reindex")
            assert worker is not None
            assert worker.status == "IDLE" and worker.last_success_at is not None
            assert await repository.recovery_backlog() == 0
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_active_chunks_and_vector_pointers_are_workspace_isolated(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'workspace-isolation.sqlite3'}"
    _upgrade(database_url)

    async def publish(repository: AsyncGraphRepository, text: str, physical_id: str) -> None:
        grant = await repository.acquire_document_lease(
            document_id="shared-doc", owner_id=f"worker-{repository.workspace_id}"
        )
        generation = await repository.begin_generation(
            grant=grant,
            source_path="guide.md",
            content_hash=f"hash-{repository.workspace_id}",
            chunking_policy_version=CHUNKING_POLICY_VERSION,
        )
        await repository.store_chunks(
            generation=generation,
            chunks=[
                MarkdownChunk(
                    "shared-doc",
                    "shared-chunk",
                    0,
                    text,
                    "guide.md",
                    f"hash-{repository.workspace_id}",
                    CHUNKING_POLICY_VERSION,
                    max(1, len(text.split())),
                    (),
                    0,
                    len(text),
                )
            ],
        )
        vector_written = await repository.transition_generation(
            generation=generation,
            expected_state="PREPARING",
            next_state="VECTOR_WRITTEN",
        )
        await repository.publish_generation(
            grant=grant,
            generation=vector_written,
            pointers=[VectorPointerUpdate("chunk", "shared-chunk", physical_id, 1)],
        )
        await repository.release_document_lease(grant)

    async def scenario() -> None:
        first = AsyncGraphRepository(database_url, workspace_id="workspace-a")
        second = AsyncGraphRepository(database_url, workspace_id="workspace-b")
        try:
            await publish(first, "workspace A text", "physical-a")
            await publish(second, "workspace B text", "physical-b")

            first_chunks = await first.get_active_chunks(["shared-chunk"])
            second_chunks = await second.get_active_chunks(["shared-chunk"])
            assert [chunk.text for chunk in first_chunks] == ["workspace A text"]
            assert [chunk.text for chunk in second_chunks] == ["workspace B text"]
            assert await first.active_physical_ids(
                kind="chunk", physical_ids=["physical-a", "physical-b"]
            ) == {"physical-a"}
            assert await second.active_physical_ids(
                kind="chunk", physical_ids=["physical-a", "physical-b"]
            ) == {"physical-b"}
        finally:
            await first.close()
            await second.close()

    asyncio.run(scenario())


def test_stale_gc_worker_cannot_complete_claim_or_change_active_pointer(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'stale-gc.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            now = datetime.now(timezone.utc)
            async with repository._sessions.begin() as session:
                session.add(
                    GcJob(
                        job_id="old-job",
                        workspace_id="default",
                        vector_kind="chunk",
                        logical_id="logical",
                        physical_id="physical-old",
                        state="GC_PENDING",
                        retry_count=0,
                        next_retry_at=None,
                        error_code=None,
                        eligible_at=now - timedelta(hours=25),
                        rollback_protected=True,
                        created_at=now - timedelta(hours=25),
                        updated_at=now,
                    )
                )
                session.add(
                    GcJob(
                        job_id="protected-job",
                        workspace_id="default",
                        vector_kind="chunk",
                        logical_id="logical",
                        physical_id="physical-newer-old",
                        state="GC_PENDING",
                        retry_count=0,
                        next_retry_at=None,
                        error_code=None,
                        eligible_at=now - timedelta(hours=24),
                        rollback_protected=True,
                        created_at=now - timedelta(hours=24),
                        updated_at=now,
                    )
                )
                session.add(
                    VectorPointer(
                        pointer_id="active-pointer",
                        workspace_id="default",
                        vector_kind="chunk",
                        logical_id="logical",
                        physical_id="physical-active",
                        aggregate_revision=2,
                        generation_id=None,
                        updated_at=now,
                    )
                )
            stale_grant = await repository.acquire_gc_lease(owner_id="gc-a")
            claims = await repository.claim_gc_jobs(grant=stale_grant, retention_versions=2)
            assert [claim.job_id for claim in claims] == ["old-job"]
            async with repository._sessions.begin() as session:
                await session.execute(
                    update(GcLease)
                    .where(GcLease.lease_name == stale_grant.lease_name)
                    .values(expires_at=now - timedelta(seconds=1))
                )
            current_grant = await repository.acquire_gc_lease(owner_id="gc-b")

            with pytest.raises(StaleFencingTokenError):
                await repository.mark_gc_job_succeeded(grant=stale_grant, job_id="old-job")
            async with repository._sessions() as session:
                pointer = await session.scalar(
                    select(VectorPointer).where(
                        VectorPointer.workspace_id == "default",
                        VectorPointer.logical_id == "logical",
                    )
                )
                assert pointer is not None and pointer.physical_id == "physical-active"
            assert await repository.release_gc_lease(current_grant)
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_policy_reindex_job_reuses_only_an_active_request(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'policy-reindex.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            first = await repository.create_reindex_job_if_absent(
                ["doc-a"], requested_by="policy:policy-v2"
            )
            repeated = await repository.create_reindex_job_if_absent(
                ["doc-a"], requested_by="policy:policy-v2"
            )
            assert repeated.job_id == first.job_id

            claim = (
                await repository.claim_reindex_items(worker_id="worker", limit=1, max_retries=1)
            )[0]
            await repository.mark_reindex_item_succeeded(claim, max_retries=1)
            replacement = await repository.create_reindex_job_if_absent(
                ["doc-a"], requested_by="policy:policy-v2"
            )
            assert replacement.job_id != first.job_id
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_graph_neighborhood_loads_one_active_hop_with_deterministic_degrees(
    tmp_path: Path,
) -> None:
    database_url = f"sqlite:///{tmp_path / 'neighborhood.sqlite3'}"
    _upgrade(database_url)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            grant = await repository.acquire_document_lease(document_id="doc", owner_id="worker")
            generation = await repository.begin_generation(
                grant=grant,
                source_path="guide.md",
                content_hash="hash",
                chunking_policy_version=CHUNKING_POLICY_VERSION,
            )
            chunks = [
                MarkdownChunk(
                    "doc",
                    "chunk-1",
                    0,
                    "Azure uses OAuth",
                    "guide.md",
                    "hash",
                    CHUNKING_POLICY_VERSION,
                    3,
                    (),
                    0,
                    len("Azure uses OAuth"),
                ),
                MarkdownChunk(
                    "doc",
                    "chunk-2",
                    1,
                    "OAuth works with Entra",
                    "guide.md",
                    "hash",
                    CHUNKING_POLICY_VERSION,
                    4,
                    (),
                    0,
                    len("OAuth works with Entra"),
                ),
            ]
            await repository.store_chunks(generation=generation, chunks=chunks)
            azure_id = entity_logical_id("Azure")
            oauth_id = entity_logical_id("OAuth")
            entra_id = entity_logical_id("Entra")
            azure_oauth_id = relation_logical_id("Azure", "OAuth")
            oauth_entra_id = relation_logical_id("OAuth", "Entra")
            await repository.stage_graph_data(
                generation=generation,
                entity_evidence=[
                    EntityEvidence("chunk-1", "Azure", "platform", "Cloud"),
                    EntityEvidence("chunk-1", "OAuth", "protocol", "Auth"),
                    EntityEvidence("chunk-2", "OAuth", "protocol", "Auth"),
                    EntityEvidence("chunk-2", "Entra", "platform", "Identity"),
                ],
                relation_evidence=[
                    RelationEvidence("chunk-1", "Azure", "OAuth", "uses", ("auth",)),
                    RelationEvidence("chunk-2", "OAuth", "Entra", "connects", ("identity",)),
                ],
                entities=[
                    EntityAggregateWrite(
                        azure_id, "azure", "Azure", "platform", "Cloud", ("chunk-1",), 1, "p-azure"
                    ),
                    EntityAggregateWrite(
                        oauth_id,
                        "oauth",
                        "OAuth",
                        "protocol",
                        "Auth",
                        ("chunk-1", "chunk-2"),
                        1,
                        "p-oauth",
                    ),
                    EntityAggregateWrite(
                        entra_id,
                        "entra",
                        "Entra",
                        "platform",
                        "Identity",
                        ("chunk-2",),
                        1,
                        "p-entra",
                    ),
                ],
                relations=[
                    RelationAggregateWrite(
                        azure_oauth_id,
                        "azure",
                        "oauth",
                        ("auth",),
                        "uses",
                        1,
                        ("chunk-1",),
                        1,
                        "p-azure-oauth",
                    ),
                    RelationAggregateWrite(
                        oauth_entra_id,
                        "entra",
                        "oauth",
                        ("identity",),
                        "connects",
                        1,
                        ("chunk-2",),
                        1,
                        "p-oauth-entra",
                    ),
                ],
            )
            vector_written = await repository.transition_generation(
                generation=generation,
                expected_state="PREPARING",
                next_state="VECTOR_WRITTEN",
            )
            await repository.publish_generation(
                grant=grant,
                generation=vector_written,
                pointers=[
                    VectorPointerUpdate("chunk", "chunk-1", "p-chunk-1", 1),
                    VectorPointerUpdate("chunk", "chunk-2", "p-chunk-2", 1),
                    VectorPointerUpdate("entity", azure_id, "p-azure", 1),
                    VectorPointerUpdate("entity", oauth_id, "p-oauth", 1),
                    VectorPointerUpdate("entity", entra_id, "p-entra", 1),
                    VectorPointerUpdate("relation", azure_oauth_id, "p-azure-oauth", 1),
                    VectorPointerUpdate("relation", oauth_entra_id, "p-oauth-entra", 1),
                ],
            )

            neighborhood = await repository.graph_neighborhood(
                entity_ids=[azure_id, "ent-missing"],
                relation_ids=[oauth_entra_id, "rel-missing"],
            )
            assert [entity.entity_id for entity in neighborhood.seed_entities] == [azure_id]
            assert neighborhood.seed_entities[0].degree == 1
            assert [
                relation.relation_id for relation in neighborhood.incident_relations[azure_id]
            ] == [azure_oauth_id]
            assert neighborhood.incident_relations[azure_id][0].endpoint_degree == 3
            assert [
                entity.entity_id for entity in neighborhood.endpoint_entities[oauth_entra_id]
            ] == [entra_id, oauth_id]
            assert [entity.degree for entity in neighborhood.endpoint_entities[oauth_entra_id]] == [
                1,
                2,
            ]
            assert neighborhood.missing_entity_ids == ("ent-missing",)
            assert neighborhood.missing_relation_ids == ("rel-missing",)
        finally:
            await repository.close()

    asyncio.run(scenario())
