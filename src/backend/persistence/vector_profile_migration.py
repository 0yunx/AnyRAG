"""SQL-authoritative maintenance state for non-destructive vector-profile cutovers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from sqlalchemy import delete, select

from backend.persistence.graph_repository import GraphMetadataStoreError, build_async_engine
from backend.persistence.models import (
    DocumentState,
    SourceState,
    VectorPointer,
    VectorProfileDocumentBaseline,
    VectorProfileMigration,
    VectorProfilePointerBaseline,
    VectorProfileSourceBaseline,
    Workspace,
)
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

MigrationState = Literal[
    "PLANNED",
    "MAINTENANCE",
    "REBUILDING",
    "VALIDATING",
    "READY",
    "COMMITTED",
    "ROLLING_BACK",
    "ROLLED_BACK",
    "FAILED",
]


@dataclass(frozen=True)
class VectorProfileMigrationSnapshot:
    migration_id: str
    workspace_id: str
    state: MigrationState
    reindex_job_id: str | None
    from_profile: str
    to_profile: str
    baseline_index_version: int
    expected_counts: tuple[int, int, int]
    actual_counts: tuple[int, int, int]
    evaluation_acknowledged: bool
    failure_code: str | None


class VectorProfileMigrationRepository:
    def __init__(
        self,
        database_url: str,
        *,
        workspace_id: str,
        engine: AsyncEngine | None = None,
    ) -> None:
        if not workspace_id.strip():
            raise ValueError("workspace_id must not be blank")
        self.workspace_id = workspace_id
        self._engine = engine or build_async_engine(database_url)
        self._owns_engine = engine is None
        self._sessions = async_sessionmaker(self._engine, expire_on_commit=False)

    async def close(self) -> None:
        if self._owns_engine:
            await self._engine.dispose()

    async def current(self) -> VectorProfileMigrationSnapshot | None:
        try:
            async with self._sessions() as session:
                row = await session.scalar(
                    select(VectorProfileMigration)
                    .where(VectorProfileMigration.workspace_id == self.workspace_id)
                    .order_by(VectorProfileMigration.created_at.desc())
                    .limit(1)
                )
                return self._snapshot(row) if row is not None else None
        except Exception as error:
            raise GraphMetadataStoreError(
                "Vector-profile migration status is unavailable."
            ) from error

    async def begin(
        self,
        *,
        from_profile: str,
        to_profile: str,
        expected_counts: tuple[int, int, int] | None = None,
    ) -> VectorProfileMigrationSnapshot:
        if not from_profile.strip() or not to_profile.strip() or from_profile == to_profile:
            raise ValueError("Vector-profile migration identities must be distinct and non-blank.")
        now = datetime.now(timezone.utc)
        migration_id = f"vpm-{uuid4().hex}"
        try:
            async with self._sessions.begin() as session:
                active = await session.scalar(
                    select(VectorProfileMigration)
                    .where(VectorProfileMigration.workspace_id == self.workspace_id)
                    .where(
                        VectorProfileMigration.state.in_(
                            (
                                "PLANNED",
                                "MAINTENANCE",
                                "REBUILDING",
                                "VALIDATING",
                                "READY",
                                "ROLLING_BACK",
                            )
                        )
                    )
                    .limit(1)
                )
                if active is not None:
                    raise GraphMetadataStoreError("A vector-profile migration is already active.")
                workspace = await session.get(Workspace, self.workspace_id)
                if workspace is None:
                    workspace = Workspace(
                        workspace_id=self.workspace_id,
                        index_version=0,
                        created_at=now,
                    )
                    session.add(workspace)
                    await session.flush()
                row = VectorProfileMigration(
                    migration_id=migration_id,
                    workspace_id=self.workspace_id,
                    state="MAINTENANCE",
                    from_profile=from_profile,
                    to_profile=to_profile,
                    baseline_index_version=workspace.index_version,
                    expected_chunk_count=expected_counts[0] if expected_counts else 0,
                    expected_entity_count=expected_counts[1] if expected_counts else 0,
                    expected_relation_count=expected_counts[2] if expected_counts else 0,
                    actual_chunk_count=0,
                    actual_entity_count=0,
                    actual_relation_count=0,
                    evaluation_acknowledged=False,
                    failure_code=None,
                    created_at=now,
                    updated_at=now,
                    finished_at=None,
                )
                session.add(row)
                sources = (
                    await session.scalars(
                        select(SourceState).where(SourceState.workspace_id == self.workspace_id)
                    )
                ).all()
                session.add_all(
                    VectorProfileSourceBaseline(
                        migration_id=migration_id,
                        workspace_id=source.workspace_id,
                        source_id=source.source_id,
                        active_source_generation_id=source.active_source_generation_id,
                        current_source_version=source.current_source_version,
                        current_content_hash=source.current_content_hash,
                        parser_id=source.parser_id,
                        parser_version=source.parser_version,
                        chunking_policy_identity=source.chunking_policy_identity,
                        collection_identity=source.collection_identity,
                        status=source.status,
                        last_error_code=source.last_error_code,
                        updated_at=source.updated_at,
                    )
                    for source in sources
                )
                documents = (
                    await session.scalars(
                        select(DocumentState).where(DocumentState.workspace_id == self.workspace_id)
                    )
                ).all()
                session.add_all(
                    VectorProfileDocumentBaseline(
                        migration_id=migration_id,
                        workspace_id=document.workspace_id,
                        document_id=document.document_id,
                        active_generation_id=document.active_generation_id,
                        current_content_hash=document.current_content_hash,
                        chunking_policy_version=document.chunking_policy_version,
                        collection_name=document.collection_name,
                        embedding_model=document.embedding_model,
                        embedding_dimension=document.embedding_dimension,
                        chunk_count=document.chunk_count,
                        status=document.status,
                        last_error_code=document.last_error_code,
                        updated_at=document.updated_at,
                    )
                    for document in documents
                )
                pointers = (
                    await session.scalars(
                        select(VectorPointer).where(VectorPointer.workspace_id == self.workspace_id)
                    )
                ).all()
                if expected_counts is None:
                    row.expected_chunk_count = sum(
                        pointer.vector_kind == "chunk" for pointer in pointers
                    )
                    row.expected_entity_count = sum(
                        pointer.vector_kind == "entity" for pointer in pointers
                    )
                    row.expected_relation_count = sum(
                        pointer.vector_kind == "relation" for pointer in pointers
                    )
                session.add_all(
                    VectorProfilePointerBaseline(
                        migration_id=migration_id,
                        workspace_id=pointer.workspace_id,
                        vector_kind=pointer.vector_kind,
                        logical_id=pointer.logical_id,
                        pointer_id=pointer.pointer_id,
                        physical_id=pointer.physical_id,
                        aggregate_revision=pointer.aggregate_revision,
                        generation_id=pointer.generation_id,
                        source_generation_id=pointer.source_generation_id,
                        updated_at=pointer.updated_at,
                    )
                    for pointer in pointers
                )
            return self._snapshot(row)
        except GraphMetadataStoreError:
            raise
        except Exception as error:
            raise GraphMetadataStoreError("Vector-profile migration could not start.") from error

    async def set_state(
        self,
        migration_id: str,
        state: MigrationState,
        *,
        failure_code: str | None = None,
        actual_counts: tuple[int, int, int] | None = None,
        evaluation_acknowledged: bool | None = None,
        reindex_job_id: str | None = None,
    ) -> VectorProfileMigrationSnapshot:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                row = await session.scalar(
                    select(VectorProfileMigration)
                    .where(VectorProfileMigration.migration_id == migration_id)
                    .where(VectorProfileMigration.workspace_id == self.workspace_id)
                )
                if row is None:
                    raise GraphMetadataStoreError("Vector-profile migration was not found.")
                row.state = state
                row.updated_at = now
                row.failure_code = failure_code
                if actual_counts is not None:
                    row.actual_chunk_count, row.actual_entity_count, row.actual_relation_count = (
                        actual_counts
                    )
                if evaluation_acknowledged is not None:
                    row.evaluation_acknowledged = evaluation_acknowledged
                if reindex_job_id is not None:
                    row.reindex_job_id = reindex_job_id
                if state in {"COMMITTED", "ROLLED_BACK", "FAILED"}:
                    row.finished_at = now
            return self._snapshot(row)
        except GraphMetadataStoreError:
            raise
        except Exception as error:
            raise GraphMetadataStoreError(
                "Vector-profile migration state update failed."
            ) from error

    async def rollback(self, migration_id: str) -> VectorProfileMigrationSnapshot:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                migration = await session.scalar(
                    select(VectorProfileMigration)
                    .where(VectorProfileMigration.migration_id == migration_id)
                    .where(VectorProfileMigration.workspace_id == self.workspace_id)
                )
                if migration is None:
                    raise GraphMetadataStoreError("Vector-profile migration was not found.")
                migration.state = "ROLLING_BACK"
                migration.updated_at = now
                baselines = (
                    await session.scalars(
                        select(VectorProfilePointerBaseline).where(
                            VectorProfilePointerBaseline.migration_id == migration_id,
                            VectorProfilePointerBaseline.workspace_id == self.workspace_id,
                        )
                    )
                ).all()
                await session.execute(
                    delete(VectorPointer).where(VectorPointer.workspace_id == self.workspace_id)
                )
                session.add_all(
                    VectorPointer(
                        pointer_id=item.pointer_id,
                        workspace_id=item.workspace_id,
                        vector_kind=item.vector_kind,
                        logical_id=item.logical_id,
                        physical_id=item.physical_id,
                        aggregate_revision=item.aggregate_revision,
                        generation_id=item.generation_id,
                        source_generation_id=item.source_generation_id,
                        updated_at=item.updated_at,
                    )
                    for item in baselines
                )
                for source in (
                    await session.scalars(
                        select(VectorProfileSourceBaseline).where(
                            VectorProfileSourceBaseline.migration_id == migration_id,
                            VectorProfileSourceBaseline.workspace_id == self.workspace_id,
                        )
                    )
                ).all():
                    current_source = await session.get(
                        SourceState, (self.workspace_id, source.source_id)
                    )
                    if current_source is not None:
                        current_source.active_source_generation_id = (
                            source.active_source_generation_id
                        )
                        current_source.current_source_version = source.current_source_version
                        current_source.current_content_hash = source.current_content_hash
                        current_source.parser_id = source.parser_id
                        current_source.parser_version = source.parser_version
                        current_source.chunking_policy_identity = source.chunking_policy_identity
                        current_source.collection_identity = source.collection_identity
                        current_source.status = source.status
                        current_source.last_error_code = source.last_error_code
                        current_source.updated_at = source.updated_at
                for document in (
                    await session.scalars(
                        select(VectorProfileDocumentBaseline).where(
                            VectorProfileDocumentBaseline.migration_id == migration_id,
                            VectorProfileDocumentBaseline.workspace_id == self.workspace_id,
                        )
                    )
                ).all():
                    current_document = await session.get(
                        DocumentState, (document.document_id, self.workspace_id)
                    )
                    if current_document is not None:
                        current_document.active_generation_id = document.active_generation_id
                        current_document.current_content_hash = document.current_content_hash
                        current_document.chunking_policy_version = document.chunking_policy_version
                        current_document.collection_name = document.collection_name
                        current_document.embedding_model = document.embedding_model
                        current_document.embedding_dimension = document.embedding_dimension
                        current_document.chunk_count = document.chunk_count
                        current_document.status = document.status
                        current_document.last_error_code = document.last_error_code
                        current_document.updated_at = document.updated_at
                workspace = await session.get(Workspace, self.workspace_id)
                if workspace is not None:
                    workspace.index_version = migration.baseline_index_version
                migration.state = "ROLLED_BACK"
                migration.updated_at = now
                migration.finished_at = now
            return self._snapshot(migration)
        except GraphMetadataStoreError:
            raise
        except Exception as error:
            raise GraphMetadataStoreError("Vector-profile migration rollback failed.") from error

    async def commit(
        self,
        migration_id: str,
        *,
        actual_counts: tuple[int, int, int],
        evaluation_acknowledged: bool,
    ) -> VectorProfileMigrationSnapshot:
        """Publish a validated profile and invalidate retrieval caches atomically."""
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                migration = await session.scalar(
                    select(VectorProfileMigration)
                    .where(VectorProfileMigration.migration_id == migration_id)
                    .where(VectorProfileMigration.workspace_id == self.workspace_id)
                )
                if migration is None:
                    raise GraphMetadataStoreError("Vector-profile migration was not found.")
                if migration.state != "READY":
                    raise GraphMetadataStoreError(
                        "Vector-profile migration is not ready to commit."
                    )
                expected_counts = (
                    migration.expected_chunk_count,
                    migration.expected_entity_count,
                    migration.expected_relation_count,
                )
                if actual_counts != expected_counts or not evaluation_acknowledged:
                    raise GraphMetadataStoreError(
                        "Vector-profile migration validation is incomplete."
                    )
                workspace = await session.get(Workspace, self.workspace_id)
                if workspace is None:
                    raise GraphMetadataStoreError("Vector-profile workspace was not found.")
                migration.actual_chunk_count = actual_counts[0]
                migration.actual_entity_count = actual_counts[1]
                migration.actual_relation_count = actual_counts[2]
                migration.evaluation_acknowledged = True
                migration.state = "COMMITTED"
                migration.failure_code = None
                migration.updated_at = now
                migration.finished_at = now
                workspace.index_version += 1
            return self._snapshot(migration)
        except GraphMetadataStoreError:
            raise
        except Exception as error:
            raise GraphMetadataStoreError("Vector-profile migration commit failed.") from error

    @staticmethod
    def _snapshot(row: VectorProfileMigration) -> VectorProfileMigrationSnapshot:
        return VectorProfileMigrationSnapshot(
            migration_id=row.migration_id,
            workspace_id=row.workspace_id,
            state=row.state,  # type: ignore[arg-type]
            reindex_job_id=row.reindex_job_id,
            from_profile=row.from_profile,
            to_profile=row.to_profile,
            baseline_index_version=row.baseline_index_version,
            expected_counts=(
                row.expected_chunk_count,
                row.expected_entity_count,
                row.expected_relation_count,
            ),
            actual_counts=(
                row.actual_chunk_count,
                row.actual_entity_count,
                row.actual_relation_count,
            ),
            evaluation_acknowledged=row.evaluation_acknowledged,
            failure_code=row.failure_code,
        )
