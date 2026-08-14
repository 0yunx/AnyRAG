"""Async SQLAlchemy repository for fenced graph indexing and active reads."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, cast
from uuid import uuid4

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import Select

from backend.core.documents import (
    Chunk,
    ChunkProjection,
    ParseDiagnostic,
    PreparedDocument,
    SourceSpan,
)
from backend.core.graph import (
    DEFAULT_WORKSPACE_ID,
    EntityEvidence,
    RelationEvidence,
    entity_logical_id,
    relation_logical_id,
    stable_hash,
)
from backend.persistence.models import (
    ChunkRecord,
    DocumentGeneration,
    DocumentLease,
    DocumentState,
    EntityChunkEvidence,
    EntityRecord,
    EntityRevision,
    ExtractionCache as ExtractionCacheRecord,
    GcLease,
    GcJob,
    IngestionJob,
    ReindexJob,
    ReindexJobItem,
    RelationChunkEvidence,
    RelationRecord,
    RelationRevision,
    SourceBlockRecord,
    SourceDocumentRecord,
    SourceGeneration,
    SourceGenerationDiagnostic,
    SourceGenerationVector,
    SourceLease,
    SourceState,
    VectorPointer,
    WorkerStatus,
    Workspace,
)
from backend.vector_store.contracts import VectorKind

GenerationState = Literal[
    "PREPARING",
    "VECTOR_WRITTEN",
    "COMMITTED",
    "FAILED",
    "VECTOR_REBUILD_REQUIRED",
]
PointerDomain = Literal["legacy", "source", "both"]


class GraphMetadataStoreError(RuntimeError):
    """Raised when graph metadata cannot be read or committed safely."""


class DocumentLeaseConflictError(GraphMetadataStoreError):
    """Raised when another live worker owns a document lease."""


class SourceLeaseConflictError(GraphMetadataStoreError):
    """Raised when another live worker owns a source publication lease."""


class GcLeaseConflictError(GraphMetadataStoreError):
    """Raised when another live worker owns the workspace GC lease."""


class StaleFencingTokenError(GraphMetadataStoreError):
    """Raised when a stale worker attempts a generation state mutation."""


class GenerationStateConflictError(GraphMetadataStoreError):
    """Raised when a generation is not in the expected state."""


class GraphPublicationConflictError(GraphMetadataStoreError):
    """Raised when a shared graph pointer changes during source aggregation."""


@dataclass(frozen=True)
class LeaseGrant:
    document_id: str
    owner_id: str
    fencing_token: int
    expires_at: datetime


@dataclass(frozen=True)
class SourceLeaseGrant:
    source_id: str
    owner_id: str
    fencing_token: int
    expires_at: datetime


@dataclass(frozen=True)
class GcLeaseGrant:
    lease_name: str
    owner_id: str
    fencing_token: int
    expires_at: datetime


@dataclass(frozen=True)
class GcJobClaim:
    job_id: str
    workspace_id: str
    vector_kind: VectorKind
    logical_id: str
    physical_id: str
    retry_count: int


@dataclass(frozen=True)
class GenerationSnapshot:
    generation_id: str
    document_id: str
    state: str
    fencing_token: int
    tombstone: bool


@dataclass(frozen=True)
class SourceGenerationSnapshot:
    source_generation_id: str
    source_id: str
    state: str
    fencing_token: int
    tombstone: bool


@dataclass(frozen=True)
class AuthoritativeChunk:
    document_id: str
    chunk_id: str
    chunk_index: int
    text: str
    source_path: str
    token_count: int = 0
    heading_path: tuple[str, ...] = ()
    start_offset: int = 0
    end_offset: int = 0
    spans: tuple[SourceSpan, ...] = ()


@dataclass(frozen=True)
class ActiveGraphEntity:
    entity_id: str
    normalized_name: str
    display_name: str
    entity_type: str | None
    description: str
    degree: int


@dataclass(frozen=True)
class ActiveGraphRelation:
    relation_id: str
    canonical_source: str
    canonical_target: str
    keywords: tuple[str, ...]
    description: str
    weight: int
    endpoint_degree: int


@dataclass(frozen=True)
class GraphNeighborhood:
    seed_entities: tuple[ActiveGraphEntity, ...]
    seed_relations: tuple[ActiveGraphRelation, ...]
    incident_relations: dict[str, tuple[ActiveGraphRelation, ...]]
    endpoint_entities: dict[str, tuple[ActiveGraphEntity, ...]]
    missing_entity_ids: tuple[str, ...]
    missing_relation_ids: tuple[str, ...]


@dataclass(frozen=True)
class ActiveDocumentState:
    content_hash: str | None
    chunking_policy_version: str | None
    collection_identity: str | None
    status: str | None


@dataclass(frozen=True)
class ActiveSourceState:
    content_hash: str | None
    source_version: str | None
    parser_id: str | None
    parser_version: str | None
    chunking_policy_identity: str | None
    collection_identity: str | None
    status: str | None


@dataclass(frozen=True)
class SourcePointerAudit:
    """Read-only drift probe for source-owned vector pointers (Q7 contract).

    Counts pointers in the source domain whose ``source_generation_id`` differs
    from the active source generation, plus a bounded sample. Repair stays
    with ``recover_abandoned_source_generations`` or manual intervention.
    """

    source_id: str
    active_source_generation_id: str | None
    drift_count: int
    drifted_sample: tuple[str, ...]


@dataclass(frozen=True)
class AsyncDocumentRecord:
    document_id: str
    source_path: str
    content_hash: str | None
    chunking_policy_version: str | None
    collection_name: str | None
    embedding_model: str | None
    embedding_dimension: int | None
    chunk_count: int
    status: str
    error_code: str | None
    updated_at: datetime


@dataclass(frozen=True)
class SourceSummary:
    source_id: str
    relative_path: str
    file_name: str
    media_type: str
    content_hash: str | None
    source_version: str | None
    parser_id: str | None
    parser_version: str | None
    chunking_policy_identity: str | None
    collection_identity: str | None
    chunk_count: int
    status: str
    error_code: str | None
    updated_at: datetime
    has_warnings: bool = False


@dataclass(frozen=True)
class StoredSourceBlock:
    block_id: str
    block_index: int
    kind: str
    heading_path: tuple[str, ...]
    spans: tuple[SourceSpan, ...]
    table_state: str | None
    table_headers: tuple[str, ...]
    table_rows: tuple[tuple[str, ...], ...]
    table_text: str | None


@dataclass(frozen=True)
class StoredSourceDocument:
    document_id: str
    document_index: int
    logical_key: str
    title: str | None
    parser_id: str
    parser_version: str
    content_hash: str
    blocks: tuple[StoredSourceBlock, ...]


@dataclass(frozen=True)
class VectorPointerUpdate:
    kind: VectorKind
    logical_id: str
    physical_id: str
    aggregate_revision: int


@dataclass(frozen=True)
class GraphPointerBaseline:
    kind: Literal["entity", "relation"]
    logical_id: str
    physical_id: str | None
    aggregate_revision: int | None
    generation_id: str | None
    source_generation_id: str | None


@dataclass(frozen=True)
class VectorTombstone:
    kind: VectorKind
    logical_id: str


@dataclass(frozen=True)
class VectorManifestEntry:
    kind: VectorKind
    logical_id: str
    physical_id: str


@dataclass(frozen=True)
class EntityAggregateWrite:
    entity_id: str
    normalized_name: str
    display_name: str
    entity_type: str | None
    description: str
    source_chunk_ids: tuple[str, ...]
    aggregate_revision: int
    physical_id: str


@dataclass(frozen=True)
class RelationAggregateWrite:
    relation_id: str
    canonical_source: str
    canonical_target: str
    keywords: tuple[str, ...]
    description: str
    weight: int
    source_chunk_ids: tuple[str, ...]
    aggregate_revision: int
    physical_id: str


@dataclass(frozen=True)
class ReindexJobItemSnapshot:
    item_id: str
    document_id: str
    state: str
    retry_count: int
    error_code: str | None
    updated_at: datetime


@dataclass(frozen=True)
class ReindexJobSnapshot:
    job_id: str
    state: str
    requested_by: str
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None
    items: tuple[ReindexJobItemSnapshot, ...]


@dataclass(frozen=True)
class IngestionJobClaim:
    job_id: str
    file_name: str
    attempt_count: int
    claim_token: str


@dataclass(frozen=True)
class ReindexItemClaim:
    item_id: str
    job_id: str
    document_id: str
    source_id: str | None
    retry_count: int
    claim_token: str
    claimed_at: datetime


@dataclass(frozen=True)
class MigrationSourceStatus:
    source_id: str | None
    document_id: str
    state: str
    error_code: str | None


@dataclass(frozen=True)
class UnifiedCutoverStatus:
    job_id: str
    total_sources: int
    committed_sources: int
    failed_sources: tuple[str, ...]
    sources: tuple[MigrationSourceStatus, ...]
    legacy_source_count: int
    unified_source_count: int
    legacy_document_count: int
    unified_document_count: int
    legacy_chunk_count: int
    unified_chunk_count: int
    all_items_committed: bool
    counts_match: bool
    golden_parity_passed: bool
    no_failed_generations: bool
    ready: bool


@dataclass(frozen=True)
class WorkerStatusSnapshot:
    worker_id: str
    worker_kind: str
    last_heartbeat_at: datetime
    last_success_at: datetime | None
    status: str
    error_code: str | None


def async_database_url(database_url: str) -> str:
    """Map a sync SQLAlchemy URL to its async driver equivalent.

    SQLite URLs target aiosqlite; PostgreSQL URLs target psycopg3 async.
    URLs that already carry an async driver are returned untouched so callers
    may pass explicitly-versioned URLs.
    """
    if database_url.startswith("sqlite+aiosqlite:///"):
        return database_url
    if database_url.startswith("sqlite:///"):
        return database_url.replace("sqlite:///", "sqlite+aiosqlite:///", 1)
    if database_url.startswith("postgresql+psycopg_async://"):
        return database_url
    if database_url.startswith(("postgresql://", "postgresql+psycopg://")):
        return "postgresql+psycopg_async://" + database_url.split("://", 1)[1]
    return database_url


def build_async_engine(database_url: str) -> AsyncEngine:
    return create_async_engine(async_database_url(database_url), pool_pre_ping=True)


def _rowcount(result: object) -> int:
    value = getattr(result, "rowcount", 0)
    return value if isinstance(value, int) else 0


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _serialize_source_spans(spans: Sequence[SourceSpan]) -> str:
    return json.dumps(
        [
            {
                "source_id": span.source_id,
                "relative_locator": span.relative_locator,
                "page_number": span.page_number,
                "row_number": span.row_number,
                "start_offset": span.start_offset,
                "end_offset": span.end_offset,
                "offset_basis": span.offset_basis,
            }
            for span in spans
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _deserialize_source_spans(payload: str) -> tuple[SourceSpan, ...]:
    values = cast(list[dict[str, object]], json.loads(payload))
    return tuple(
        SourceSpan(
            source_id=str(value["source_id"]),
            relative_locator=str(value["relative_locator"]),
            page_number=cast(int | None, value.get("page_number")),
            row_number=cast(int | None, value.get("row_number")),
            start_offset=cast(int | None, value.get("start_offset")),
            end_offset=cast(int | None, value.get("end_offset")),
            offset_basis=cast(Any, value.get("offset_basis", "raw_character")),
        )
        for value in values
    )


def _legacy_chunk_pointer_matches() -> ColumnElement[bool]:
    return (
        (VectorPointer.workspace_id == ChunkRecord.workspace_id)
        & (VectorPointer.vector_kind == "chunk")
        & (VectorPointer.logical_id == ChunkRecord.chunk_id)
        & ChunkRecord.generation_id.is_not(None)
        & (VectorPointer.generation_id == ChunkRecord.generation_id)
        & VectorPointer.source_generation_id.is_(None)
    )


def _source_chunk_pointer_matches() -> ColumnElement[bool]:
    return (
        (VectorPointer.workspace_id == ChunkRecord.workspace_id)
        & (VectorPointer.vector_kind == "chunk")
        & (VectorPointer.logical_id == ChunkRecord.chunk_id)
        & ChunkRecord.source_generation_id.is_not(None)
        & (VectorPointer.source_generation_id == ChunkRecord.source_generation_id)
        & VectorPointer.generation_id.is_(None)
    )


def _active_chunk_owner_statements(
    statement: Select[Any], *, workspace_id: str
) -> tuple[Select[Any], Select[Any]]:
    legacy = (
        statement.join(VectorPointer, _legacy_chunk_pointer_matches())
        .join(
            DocumentState,
            (DocumentState.document_id == ChunkRecord.document_id)
            & (DocumentState.workspace_id == ChunkRecord.workspace_id)
            & (DocumentState.active_generation_id == ChunkRecord.generation_id),
        )
        .where(
            ChunkRecord.workspace_id == workspace_id,
            DocumentState.status == "indexed",
        )
    )
    source = (
        statement.join(VectorPointer, _source_chunk_pointer_matches())
        .join(
            SourceState,
            (SourceState.source_id == ChunkRecord.document_id)
            & (SourceState.workspace_id == ChunkRecord.workspace_id)
            & (SourceState.active_source_generation_id == ChunkRecord.source_generation_id),
        )
        .where(
            ChunkRecord.workspace_id == workspace_id,
            SourceState.status == "indexed",
        )
    )
    return legacy, source


class AsyncGraphRepository:
    """Own graph transactions; Chroma and provider clients never enter this layer."""

    def __init__(
        self,
        database_url: str,
        *,
        workspace_id: str = DEFAULT_WORKSPACE_ID,
        engine: AsyncEngine | None = None,
    ) -> None:
        if not workspace_id.strip():
            raise ValueError("workspace_id must not be blank.")
        self.workspace_id = workspace_id
        self._engine = engine or build_async_engine(database_url)
        self._owns_engine = engine is None
        self._sessions = async_sessionmaker(self._engine, expire_on_commit=False)

    async def close(self) -> None:
        if self._owns_engine:
            await self._engine.dispose()

    async def ping(self) -> None:
        try:
            async with self._sessions() as session:
                await session.execute(select(1))
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL health check failed.") from error

    async def ensure_workspace(self) -> None:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                if await session.get(Workspace, self.workspace_id) is None:
                    session.add(
                        Workspace(
                            workspace_id=self.workspace_id,
                            index_version=0,
                            created_at=now,
                        )
                    )
        except IntegrityError:
            # A concurrent creator won the unique-key race; the workspace now exists.
            return
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not initialize the workspace.") from error

    async def enqueue_ingestion(self, *, file_name: str, job_id: str) -> str:
        """Queue one uploaded source for asynchronous ingestion; idempotent per open job."""
        if not file_name.strip() or not job_id.strip():
            raise ValueError("Ingestion job file name and ID must not be blank.")
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                open_job = await session.scalar(
                    select(IngestionJob.job_id).where(
                        IngestionJob.workspace_id == self.workspace_id,
                        IngestionJob.file_name == file_name,
                        IngestionJob.status.in_(("pending", "processing")),
                    )
                )
                if open_job is not None:
                    return str(open_job)
                session.add(
                    IngestionJob(
                        job_id=job_id,
                        workspace_id=self.workspace_id,
                        file_name=file_name,
                        status="pending",
                        error_code=None,
                        attempt_count=0,
                        claim_token=None,
                        created_at=now,
                        updated_at=now,
                    )
                )
        except IntegrityError:
            # A concurrent uploader won the open-job unique-index race; treat as queued.
            return job_id
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not enqueue the ingestion job.") from error
        return job_id

    async def claim_ingestion_jobs(
        self, *, limit: int, claim_token: str
    ) -> tuple[IngestionJobClaim, ...]:
        """Atomically claim up to ``limit`` pending jobs for one worker token."""
        if limit < 1 or not claim_token.strip():
            raise ValueError("Ingestion claim limits and token must be valid.")
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                rows = (
                    (
                        await session.execute(
                            select(IngestionJob)
                            .where(
                                IngestionJob.workspace_id == self.workspace_id,
                                IngestionJob.status == "pending",
                            )
                            .order_by(IngestionJob.created_at)
                            .limit(limit)
                        )
                    )
                    .scalars()
                    .all()
                )
                claims: list[IngestionJobClaim] = []
                for row in rows:
                    # Compute the new attempt count once: the ORM session
                    # synchronizes the pending row object with the UPDATE
                    # values, so reading row.attempt_count after execute()
                    # would already reflect the increment.
                    new_attempt_count = row.attempt_count + 1
                    result = await session.execute(
                        update(IngestionJob)
                        .where(
                            IngestionJob.job_id == row.job_id,
                            IngestionJob.status == "pending",
                        )
                        .values(
                            status="processing",
                            claim_token=claim_token,
                            attempt_count=new_attempt_count,
                            updated_at=now,
                        )
                    )
                    if _rowcount(result) != 1:
                        continue
                    claims.append(
                        IngestionJobClaim(
                            job_id=row.job_id,
                            file_name=row.file_name,
                            attempt_count=new_attempt_count,
                            claim_token=claim_token,
                        )
                    )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not claim ingestion jobs.") from error
        return tuple(claims)

    async def complete_ingestion(self, *, job_id: str, claim_token: str) -> None:
        """Mark one claimed job done; a mismatched fencing token is a typed failure."""
        await self._finalize_ingestion(
            job_id=job_id, claim_token=claim_token, status="done", error_code=None
        )

    async def fail_ingestion(self, *, job_id: str, claim_token: str, error_code: str) -> None:
        """Mark one claimed job failed with a stable error code."""
        if not error_code.strip():
            raise ValueError("Ingestion failure error code must not be blank.")
        await self._finalize_ingestion(
            job_id=job_id, claim_token=claim_token, status="failed", error_code=error_code
        )

    async def _finalize_ingestion(
        self, *, job_id: str, claim_token: str, status: str, error_code: str | None
    ) -> None:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    update(IngestionJob)
                    .where(
                        IngestionJob.job_id == job_id,
                        IngestionJob.workspace_id == self.workspace_id,
                        IngestionJob.claim_token == claim_token,
                    )
                    .values(status=status, error_code=error_code, updated_at=now)
                )
                if _rowcount(result) != 1:
                    raise StaleFencingTokenError(
                        "The ingestion job fencing token is stale or missing."
                    )
        except StaleFencingTokenError:
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not finalize the ingestion job.") from error

    async def requeue_stale_ingestions(self) -> int:
        """Crash recovery: every interrupted processing job becomes pending again."""
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    update(IngestionJob)
                    .where(
                        IngestionJob.workspace_id == self.workspace_id,
                        IngestionJob.status == "processing",
                    )
                    .values(status="pending", claim_token=None, updated_at=now)
                )
                return _rowcount(result)
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not recover ingestion jobs.") from error

    async def failed_ingestion_errors(self) -> dict[str, str]:
        """Latest failed-job error code per uploaded file name in this workspace."""
        try:
            async with self._sessions() as session:
                rows = (
                    (
                        await session.execute(
                            select(IngestionJob.file_name, IngestionJob.error_code)
                            .where(
                                IngestionJob.workspace_id == self.workspace_id,
                                IngestionJob.status == "failed",
                                IngestionJob.error_code.is_not(None),
                            )
                            .order_by(IngestionJob.updated_at.desc())
                        )
                    )
                    .all()
                )
                errors: dict[str, str] = {}
                for file_name, error_code in rows:
                    if file_name not in errors and error_code is not None:
                        errors[str(file_name)] = str(error_code)
                return errors
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not read ingestion errors.") from error

    async def latest_ingestion_error(self, *, file_name: str) -> str | None:
        """Read the newest failed job error code for one uploaded source, if any."""
        try:
            async with self._sessions() as session:
                return await session.scalar(
                    select(IngestionJob.error_code)
                    .where(
                        IngestionJob.workspace_id == self.workspace_id,
                        IngestionJob.file_name == file_name,
                        IngestionJob.status == "failed",
                    )
                    .order_by(IngestionJob.updated_at.desc())
                    .limit(1)
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not read the ingestion error.") from error

    async def retrieval_cache_version(self) -> int:
        await self.ensure_workspace()
        try:
            async with self._sessions() as session:
                version = await session.scalar(
                    select(Workspace.index_version).where(
                        Workspace.workspace_id == self.workspace_id
                    )
                )
                if version is None:
                    raise GraphMetadataStoreError("The workspace cache version is unavailable.")
                return int(version)
        except GraphMetadataStoreError:
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError(
                "SQL could not read the workspace cache version."
            ) from error

    async def _advance_retrieval_cache_version(self, session: AsyncSession) -> None:
        result = await session.execute(
            update(Workspace)
            .where(Workspace.workspace_id == self.workspace_id)
            .values(index_version=Workspace.index_version + 1)
        )
        if _rowcount(result) != 1:
            raise GraphMetadataStoreError("The workspace cache version could not advance.")

    async def current_document_state(self, document_id: str) -> ActiveDocumentState:
        try:
            async with self._sessions() as session:
                row = await session.scalar(
                    select(DocumentState).where(
                        DocumentState.workspace_id == self.workspace_id,
                        DocumentState.document_id == document_id,
                    )
                )
                if row is None or row.workspace_id != self.workspace_id:
                    return ActiveDocumentState(None, None, None, None)
                return ActiveDocumentState(
                    row.current_content_hash,
                    row.chunking_policy_version,
                    row.collection_name,
                    row.status,
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not read document state.") from error

    async def list_documents(self) -> tuple[AsyncDocumentRecord, ...]:
        try:
            async with self._sessions() as session:
                rows = (
                    (
                        await session.execute(
                            select(DocumentState)
                            .where(DocumentState.workspace_id == self.workspace_id)
                            .order_by(DocumentState.updated_at.desc())
                        )
                    )
                    .scalars()
                    .all()
                )
                return tuple(self._document_record(row) for row in rows)
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not list document state.") from error

    async def get_document_record(self, document_id: str) -> AsyncDocumentRecord | None:
        try:
            async with self._sessions() as session:
                row = await session.scalar(
                    select(DocumentState).where(
                        DocumentState.workspace_id == self.workspace_id,
                        DocumentState.document_id == document_id,
                    )
                )
                return self._document_record(row) if row is not None else None
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not read document metadata.") from error

    async def list_sources(self) -> tuple[SourceSummary, ...]:
        """Return source-owned publication state for document-library projections."""
        try:
            async with self._sessions() as session:
                warning_count = (
                    select(func.count(SourceGenerationDiagnostic.diagnostic_index))
                    .where(
                        SourceGenerationDiagnostic.workspace_id == SourceState.workspace_id,
                        SourceGenerationDiagnostic.source_generation_id
                        == SourceState.active_source_generation_id,
                        SourceGenerationDiagnostic.severity == "warning",
                    )
                    .correlate(SourceState)
                    .scalar_subquery()
                )
                rows = await session.execute(
                    select(
                        SourceState,
                        SourceGeneration.expected_chunk_count,
                        warning_count,
                    )
                    .outerjoin(
                        SourceGeneration,
                        (SourceGeneration.workspace_id == SourceState.workspace_id)
                        & (
                            SourceGeneration.source_generation_id
                            == SourceState.active_source_generation_id
                        ),
                    )
                    .where(SourceState.workspace_id == self.workspace_id)
                    .order_by(SourceState.updated_at.desc())
                )
                return tuple(
                    self._source_summary(source, chunk_count, bool(warnings))
                    for source, chunk_count, warnings in rows
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not list source state.") from error

    async def get_source_summary(self, source_id: str) -> SourceSummary | None:
        try:
            async with self._sessions() as session:
                warning_count = (
                    select(func.count(SourceGenerationDiagnostic.diagnostic_index))
                    .where(
                        SourceGenerationDiagnostic.workspace_id == SourceState.workspace_id,
                        SourceGenerationDiagnostic.source_generation_id
                        == SourceState.active_source_generation_id,
                        SourceGenerationDiagnostic.severity == "warning",
                    )
                    .correlate(SourceState)
                    .scalar_subquery()
                )
                row = (
                    await session.execute(
                        select(
                            SourceState,
                            SourceGeneration.expected_chunk_count,
                            warning_count,
                        )
                        .outerjoin(
                            SourceGeneration,
                            (SourceGeneration.workspace_id == SourceState.workspace_id)
                            & (
                                SourceGeneration.source_generation_id
                                == SourceState.active_source_generation_id
                            ),
                        )
                        .where(
                            SourceState.workspace_id == self.workspace_id,
                            SourceState.source_id == source_id,
                        )
                    )
                ).one_or_none()
                return self._source_summary(*row) if row is not None else None
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not read source metadata.") from error

    async def active_source_diagnostics(self, source_id: str) -> tuple[ParseDiagnostic, ...]:
        """Read ordered diagnostics belonging to the active source generation."""
        try:
            async with self._sessions() as session:
                source = await session.scalar(
                    select(SourceState).where(
                        SourceState.workspace_id == self.workspace_id,
                        SourceState.source_id == source_id,
                    )
                )
                if source is None or source.active_source_generation_id is None:
                    return ()
                rows = tuple(
                    await session.scalars(
                        select(SourceGenerationDiagnostic)
                        .where(
                            SourceGenerationDiagnostic.workspace_id == self.workspace_id,
                            SourceGenerationDiagnostic.source_generation_id
                            == source.active_source_generation_id,
                        )
                        .order_by(SourceGenerationDiagnostic.diagnostic_index)
                    )
                )
                return tuple(
                    ParseDiagnostic(
                        code=row.code,
                        severity=cast(Any, row.severity),
                        source_id=source_id,
                        relative_locator=row.relative_locator,
                        page_number=row.page_number,
                        row_number=row.row_number,
                    )
                    for row in rows
                )
        except (SQLAlchemyError, TypeError, ValueError) as error:
            raise GraphMetadataStoreError("SQL could not read source diagnostics.") from error

    async def active_source_documents(self, source_id: str) -> tuple[StoredSourceDocument, ...]:
        """Read logical documents and typed block provenance from the active source."""
        try:
            async with self._sessions() as session:
                source = await session.scalar(
                    select(SourceState).where(
                        SourceState.workspace_id == self.workspace_id,
                        SourceState.source_id == source_id,
                    )
                )
                if (
                    source is None
                    or source.status != "indexed"
                    or source.active_source_generation_id is None
                ):
                    return ()
                generation_id = source.active_source_generation_id
                documents = tuple(
                    await session.scalars(
                        select(SourceDocumentRecord)
                        .where(
                            SourceDocumentRecord.workspace_id == self.workspace_id,
                            SourceDocumentRecord.source_generation_id == generation_id,
                            SourceDocumentRecord.source_id == source_id,
                        )
                        .order_by(SourceDocumentRecord.document_index)
                    )
                )
                blocks = tuple(
                    await session.scalars(
                        select(SourceBlockRecord)
                        .where(
                            SourceBlockRecord.workspace_id == self.workspace_id,
                            SourceBlockRecord.source_generation_id == generation_id,
                        )
                        .order_by(
                            SourceBlockRecord.document_id,
                            SourceBlockRecord.block_index,
                        )
                    )
                )
                blocks_by_document: dict[str, list[StoredSourceBlock]] = {}
                for block in blocks:
                    headers = (
                        tuple(cast(list[str], json.loads(block.table_headers)))
                        if block.table_headers is not None
                        else ()
                    )
                    rows = (
                        tuple(
                            tuple(row)
                            for row in cast(list[list[str]], json.loads(block.table_rows))
                        )
                        if block.table_rows is not None
                        else ()
                    )
                    blocks_by_document.setdefault(block.document_id, []).append(
                        StoredSourceBlock(
                            block_id=block.block_id,
                            block_index=block.block_index,
                            kind=block.kind,
                            heading_path=tuple(cast(list[str], json.loads(block.heading_path))),
                            spans=_deserialize_source_spans(block.source_spans),
                            table_state=block.table_state,
                            table_headers=headers,
                            table_rows=rows,
                            table_text=block.table_text,
                        )
                    )
                return tuple(
                    StoredSourceDocument(
                        document_id=document.document_id,
                        document_index=document.document_index,
                        logical_key=document.logical_key,
                        title=document.title,
                        parser_id=document.parser_id,
                        parser_version=document.parser_version,
                        content_hash=document.content_hash,
                        blocks=tuple(blocks_by_document.get(document.document_id, ())),
                    )
                    for document in documents
                )
        except (SQLAlchemyError, TypeError, ValueError, KeyError) as error:
            raise GraphMetadataStoreError("SQL could not read active source documents.") from error

    @staticmethod
    def _source_summary(
        source: SourceState,
        chunk_count: int | None,
        has_warnings: bool = False,
    ) -> SourceSummary:
        return SourceSummary(
            source_id=source.source_id,
            relative_path=source.relative_path,
            file_name=source.file_name,
            media_type=source.media_type,
            content_hash=source.current_content_hash,
            source_version=source.current_source_version,
            parser_id=source.parser_id,
            parser_version=source.parser_version,
            chunking_policy_identity=source.chunking_policy_identity,
            collection_identity=source.collection_identity,
            chunk_count=chunk_count or 0,
            status=source.status,
            error_code=source.last_error_code,
            updated_at=source.updated_at,
            has_warnings=has_warnings,
        )

    @staticmethod
    def _document_record(row: DocumentState) -> AsyncDocumentRecord:
        return AsyncDocumentRecord(
            row.document_id,
            row.source_path,
            row.current_content_hash,
            row.chunking_policy_version,
            row.collection_name,
            row.embedding_model,
            row.embedding_dimension,
            row.chunk_count,
            row.status,
            row.last_error_code,
            row.updated_at,
        )

    async def read_extraction_cache(self, cache_key: str) -> str | None:
        try:
            async with self._sessions() as session:
                row = await session.scalar(
                    select(ExtractionCacheRecord).where(
                        ExtractionCacheRecord.workspace_id == self.workspace_id,
                        ExtractionCacheRecord.cache_key == cache_key,
                    )
                )
                return row.payload if row is not None else None
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not read extraction cache.") from error

    async def read_llm_cache(self, cache_key: str) -> str | None:
        """Read a validated extraction, summary, or keyword payload."""
        return await self.read_extraction_cache(cache_key)

    async def write_extraction_cache(self, cache_key: str, payload: str) -> None:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                row = await session.scalar(
                    select(ExtractionCacheRecord)
                    .where(
                        ExtractionCacheRecord.workspace_id == self.workspace_id,
                        ExtractionCacheRecord.cache_key == cache_key,
                    )
                    .with_for_update()
                )
                if row is None:
                    session.add(
                        ExtractionCacheRecord(
                            cache_id=stable_hash(f"{self.workspace_id}\0{cache_key}"),
                            workspace_id=self.workspace_id,
                            cache_key=cache_key,
                            payload=payload,
                            created_at=now,
                            validated_at=now,
                        )
                    )
                else:
                    row.payload = payload
                    row.validated_at = now
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not write extraction cache.") from error

    async def write_llm_cache(self, cache_key: str, payload: str) -> None:
        """Store a validated extraction, summary, or keyword payload."""
        await self.write_extraction_cache(cache_key, payload)

    async def acquire_document_lease(
        self,
        *,
        document_id: str,
        owner_id: str,
        ttl: timedelta = timedelta(minutes=5),
    ) -> LeaseGrant:
        if not document_id or not owner_id or ttl <= timedelta(0):
            raise ValueError("Document lease identity and TTL must be valid.")
        now = datetime.now(timezone.utc)
        expires_at = now + ttl
        lease_id = stable_hash(f"{self.workspace_id}\0{document_id}")
        try:
            async with self._sessions.begin() as session:
                row = await session.scalar(
                    select(DocumentLease)
                    .where(
                        DocumentLease.workspace_id == self.workspace_id,
                        DocumentLease.document_id == document_id,
                    )
                    .with_for_update()
                )
                if row is not None and _utc(row.expires_at) > now and row.owner_id != owner_id:
                    raise DocumentLeaseConflictError("The document is leased by another worker.")
                fencing_token = 1 if row is None else row.fencing_token + 1
                if row is None:
                    session.add(
                        DocumentLease(
                            lease_id=lease_id,
                            workspace_id=self.workspace_id,
                            document_id=document_id,
                            owner_id=owner_id,
                            fencing_token=fencing_token,
                            expires_at=expires_at,
                            renewed_at=now,
                        )
                    )
                else:
                    row.owner_id = owner_id
                    row.fencing_token = fencing_token
                    row.expires_at = expires_at
                    row.renewed_at = now
            return LeaseGrant(document_id, owner_id, fencing_token, expires_at)
        except DocumentLeaseConflictError:
            raise
        except IntegrityError as error:
            raise DocumentLeaseConflictError("The document lease changed concurrently.") from error
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not acquire the document lease.") from error

    async def release_document_lease(self, grant: LeaseGrant) -> bool:
        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    delete(DocumentLease).where(
                        DocumentLease.workspace_id == self.workspace_id,
                        DocumentLease.document_id == grant.document_id,
                        DocumentLease.owner_id == grant.owner_id,
                        DocumentLease.fencing_token == grant.fencing_token,
                    )
                )
                return bool(_rowcount(result))
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not release the document lease.") from error

    async def begin_generation(
        self,
        *,
        grant: LeaseGrant,
        source_path: str,
        content_hash: str,
        chunking_policy_version: str,
        collection_identity: str = "graph-v1",
        generation_id: str | None = None,
        tombstone: bool = False,
    ) -> GenerationSnapshot:
        await self.ensure_workspace()
        now = datetime.now(timezone.utc)
        generation_id = generation_id or uuid4().hex
        try:
            async with self._sessions.begin() as session:
                await self._assert_lease(session, grant, now)
                document = await session.scalar(
                    select(DocumentState).where(
                        DocumentState.workspace_id == self.workspace_id,
                        DocumentState.document_id == grant.document_id,
                    )
                )
                if document is None:
                    document = DocumentState(
                        document_id=grant.document_id,
                        source_path=source_path,
                        workspace_id=self.workspace_id,
                        active_generation_id=None,
                        current_content_hash=None,
                        chunking_policy_version=None,
                        collection_name=None,
                        embedding_model=None,
                        embedding_dimension=None,
                        chunk_count=0,
                        status="indexing",
                        last_error_code=None,
                        updated_at=now,
                    )
                    session.add(document)
                elif document.workspace_id != self.workspace_id:
                    raise GraphMetadataStoreError("The document belongs to another workspace.")
                elif document.active_generation_id is None:
                    document.status = "indexing"
                    document.last_error_code = None
                    document.updated_at = now
                session.add(
                    DocumentGeneration(
                        generation_id=generation_id,
                        workspace_id=self.workspace_id,
                        document_id=grant.document_id,
                        state="PREPARING",
                        fencing_token=grant.fencing_token,
                        content_hash=content_hash,
                        chunking_policy_version=chunking_policy_version,
                        collection_identity=collection_identity,
                        attempt_id=None,
                        error_code=None,
                        created_at=now,
                        updated_at=now,
                        committed_at=None,
                        tombstone=tombstone,
                        expected_chunk_count=0,
                        expected_entity_count=0,
                        expected_relation_count=0,
                    )
                )
            return GenerationSnapshot(
                generation_id, grant.document_id, "PREPARING", grant.fencing_token, tombstone
            )
        except (GraphMetadataStoreError, StaleFencingTokenError):
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not begin the document generation.") from error

    async def store_chunks(
        self,
        *,
        generation: GenerationSnapshot,
        chunks: Sequence[ChunkProjection],
    ) -> None:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                row = await self._generation_for_update(session, generation)
                if row.state != "PREPARING":
                    raise GenerationStateConflictError("Chunks require a PREPARING generation.")
                await session.execute(
                    delete(ChunkRecord).where(
                        ChunkRecord.workspace_id == self.workspace_id,
                        ChunkRecord.generation_id == generation.generation_id,
                    )
                )
                for chunk in chunks:
                    if chunk.document_id != generation.document_id:
                        raise GraphMetadataStoreError("A chunk belongs to another document.")
                    session.add(
                        ChunkRecord(
                            chunk_pk=stable_hash(
                                f"{self.workspace_id}\0{generation.generation_id}\0{chunk.chunk_id}"
                            ),
                            workspace_id=self.workspace_id,
                            generation_id=generation.generation_id,
                            document_id=chunk.document_id,
                            chunk_id=chunk.chunk_id,
                            chunk_index=chunk.chunk_index,
                            token_count=chunk.token_count,
                            heading_path=json.dumps(
                                chunk.heading_path, ensure_ascii=False, separators=(",", ":")
                            ),
                            start_offset=chunk.start_offset,
                            end_offset=chunk.end_offset,
                            text=chunk.text,
                            source_path=chunk.source_path,
                            content_hash=chunk.content_hash,
                            created_at=now,
                        )
                    )
                row.expected_chunk_count = len(chunks)
                row.updated_at = now
        except (GraphMetadataStoreError, GenerationStateConflictError, StaleFencingTokenError):
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not store authoritative chunks.") from error

    async def transition_generation(
        self,
        *,
        generation: GenerationSnapshot,
        expected_state: GenerationState,
        next_state: GenerationState,
    ) -> GenerationSnapshot:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    update(DocumentGeneration)
                    .where(
                        DocumentGeneration.workspace_id == self.workspace_id,
                        DocumentGeneration.generation_id == generation.generation_id,
                        DocumentGeneration.fencing_token == generation.fencing_token,
                        DocumentGeneration.state == expected_state,
                    )
                    .values(state=next_state, updated_at=now)
                )
                if _rowcount(result) != 1:
                    raise StaleFencingTokenError(
                        "The generation state or fencing token changed before transition."
                    )
            return GenerationSnapshot(
                generation.generation_id,
                generation.document_id,
                next_state,
                generation.fencing_token,
                generation.tombstone,
            )
        except StaleFencingTokenError:
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not transition the generation.") from error

    async def stage_graph_data(
        self,
        *,
        generation: GenerationSnapshot,
        entity_evidence: Sequence[EntityEvidence],
        relation_evidence: Sequence[RelationEvidence],
        entities: Sequence[EntityAggregateWrite],
        relations: Sequence[RelationAggregateWrite],
    ) -> None:
        """Persist evidence and immutable aggregate revisions before vector publication."""
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                generation_row = await self._generation_for_update(session, generation)
                if generation_row.state != "PREPARING":
                    raise GenerationStateConflictError(
                        "Graph staging requires a PREPARING generation."
                    )
                chunk_rows = tuple(
                    await session.scalars(
                        select(ChunkRecord).where(
                            ChunkRecord.workspace_id == self.workspace_id,
                            ChunkRecord.generation_id == generation.generation_id,
                        )
                    )
                )
                await self._stage_graph_rows(
                    session,
                    chunk_rows=chunk_rows,
                    entity_evidence=entity_evidence,
                    relation_evidence=relation_evidence,
                    entities=entities,
                    relations=relations,
                    now=now,
                )
                generation_row.expected_entity_count = len(entities)
                generation_row.expected_relation_count = len(relations)
                generation_row.updated_at = now
        except (
            GenerationStateConflictError,
            GraphMetadataStoreError,
            StaleFencingTokenError,
        ):
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not stage graph evidence.") from error

    async def stage_source_graph_data(
        self,
        *,
        generation: SourceGenerationSnapshot,
        entity_evidence: Sequence[EntityEvidence],
        relation_evidence: Sequence[RelationEvidence],
        entities: Sequence[EntityAggregateWrite],
        relations: Sequence[RelationAggregateWrite],
    ) -> None:
        """Persist graph evidence against source-owned staged chunks."""
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                generation_row = await self._source_generation_for_update(session, generation)
                if generation_row.state != "PREPARING":
                    raise GenerationStateConflictError(
                        "Source graph staging requires a PREPARING generation."
                    )
                chunk_rows = tuple(
                    await session.scalars(
                        select(ChunkRecord).where(
                            ChunkRecord.workspace_id == self.workspace_id,
                            ChunkRecord.source_generation_id == generation.source_generation_id,
                        )
                    )
                )
                await self._stage_graph_rows(
                    session,
                    chunk_rows=chunk_rows,
                    entity_evidence=entity_evidence,
                    relation_evidence=relation_evidence,
                    entities=entities,
                    relations=relations,
                    now=now,
                )
                generation_row.expected_entity_count = len(entities)
                generation_row.expected_relation_count = len(relations)
                generation_row.updated_at = now
        except (
            GenerationStateConflictError,
            GraphMetadataStoreError,
            StaleFencingTokenError,
        ):
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not stage source graph evidence.") from error

    async def _stage_graph_rows(
        self,
        session: AsyncSession,
        *,
        chunk_rows: Sequence[ChunkRecord],
        entity_evidence: Sequence[EntityEvidence],
        relation_evidence: Sequence[RelationEvidence],
        entities: Sequence[EntityAggregateWrite],
        relations: Sequence[RelationAggregateWrite],
        now: datetime,
    ) -> None:
        chunks_by_id = {row.chunk_id: row for row in chunk_rows}
        chunk_pks = tuple(row.chunk_pk for row in chunks_by_id.values())
        if chunk_pks:
            await session.execute(
                delete(EntityChunkEvidence).where(
                    EntityChunkEvidence.workspace_id == self.workspace_id,
                    EntityChunkEvidence.chunk_pk.in_(chunk_pks),
                )
            )
            await session.execute(
                delete(RelationChunkEvidence).where(
                    RelationChunkEvidence.workspace_id == self.workspace_id,
                    RelationChunkEvidence.chunk_pk.in_(chunk_pks),
                )
            )

        entity_rows: dict[str, EntityRecord] = {}
        for entity_write in entities:
            entity_pk = stable_hash(f"{self.workspace_id}\0{entity_write.entity_id}")
            entity = await session.get(EntityRecord, entity_pk)
            if entity is None:
                entity = EntityRecord(
                    entity_pk=entity_pk,
                    workspace_id=self.workspace_id,
                    entity_id=entity_write.entity_id,
                    normalized_name=entity_write.normalized_name,
                    display_name=entity_write.display_name,
                    entity_type=None,
                    description="",
                    aggregate_revision=0,
                    tombstoned=True,
                    updated_at=now,
                )
                session.add(entity)
            entity_rows[entity_write.entity_id] = entity
            revision_pk = stable_hash(
                f"{self.workspace_id}\0{entity_write.entity_id}\0{entity_write.aggregate_revision}"
            )
            await session.execute(
                delete(EntityRevision).where(EntityRevision.revision_pk == revision_pk)
            )
            session.add(
                EntityRevision(
                    revision_pk=revision_pk,
                    workspace_id=self.workspace_id,
                    entity_pk=entity_pk,
                    aggregate_revision=entity_write.aggregate_revision,
                    physical_id=entity_write.physical_id,
                    display_name=entity_write.display_name,
                    entity_type=entity_write.entity_type,
                    description=entity_write.description,
                    source_count=len(entity_write.source_chunk_ids),
                    created_at=now,
                )
            )

        relation_rows: dict[str, RelationRecord] = {}
        for relation_write in relations:
            relation_pk = stable_hash(f"{self.workspace_id}\0{relation_write.relation_id}")
            relation = await session.get(RelationRecord, relation_pk)
            if relation is None:
                relation = RelationRecord(
                    relation_pk=relation_pk,
                    workspace_id=self.workspace_id,
                    relation_id=relation_write.relation_id,
                    canonical_source=relation_write.canonical_source,
                    canonical_target=relation_write.canonical_target,
                    keywords="",
                    description="",
                    weight=0,
                    aggregate_revision=0,
                    tombstoned=True,
                    updated_at=now,
                )
                session.add(relation)
            relation_rows[relation_write.relation_id] = relation
            revision_pk = stable_hash(
                f"{self.workspace_id}\0{relation_write.relation_id}\0"
                f"{relation_write.aggregate_revision}"
            )
            await session.execute(
                delete(RelationRevision).where(RelationRevision.revision_pk == revision_pk)
            )
            session.add(
                RelationRevision(
                    revision_pk=revision_pk,
                    workspace_id=self.workspace_id,
                    relation_pk=relation_pk,
                    aggregate_revision=relation_write.aggregate_revision,
                    physical_id=relation_write.physical_id,
                    keywords=",".join(relation_write.keywords),
                    description=relation_write.description,
                    weight=relation_write.weight,
                    source_count=len(relation_write.source_chunk_ids),
                    created_at=now,
                )
            )

        for entity_item in entity_evidence:
            chunk = chunks_by_id.get(entity_item.chunk_id)
            entity = entity_rows.get(entity_logical_id(entity_item.name))
            if chunk is None or entity is None:
                raise GraphMetadataStoreError(
                    "Entity evidence does not match a staged chunk and aggregate."
                )
            session.add(
                EntityChunkEvidence(
                    evidence_id=stable_hash(
                        f"{self.workspace_id}\0{entity.entity_pk}\0{chunk.chunk_pk}"
                    ),
                    workspace_id=self.workspace_id,
                    entity_pk=entity.entity_pk,
                    chunk_pk=chunk.chunk_pk,
                    evidence_text=entity_item.evidence_text,
                    description=entity_item.description,
                    entity_type=entity_item.entity_type,
                    created_at=now,
                )
            )
        for relation_item in relation_evidence:
            chunk = chunks_by_id.get(relation_item.chunk_id)
            relation = relation_rows.get(
                relation_logical_id(relation_item.source, relation_item.target)
            )
            if chunk is None or relation is None:
                raise GraphMetadataStoreError(
                    "Relation evidence does not match a staged chunk and aggregate."
                )
            session.add(
                RelationChunkEvidence(
                    evidence_id=stable_hash(
                        f"{self.workspace_id}\0{relation.relation_pk}\0{chunk.chunk_pk}"
                    ),
                    workspace_id=self.workspace_id,
                    relation_pk=relation.relation_pk,
                    chunk_pk=chunk.chunk_pk,
                    evidence_text=relation_item.evidence_text,
                    description=relation_item.description,
                    keywords=",".join(relation_item.keywords),
                    weight_contribution=1,
                    created_at=now,
                )
            )

    async def publish_generation(
        self,
        *,
        grant: LeaseGrant,
        generation: GenerationSnapshot,
        pointers: Sequence[VectorPointerUpdate],
        tombstones: Sequence[VectorTombstone] = (),
        gc_retention: timedelta = timedelta(hours=24),
    ) -> GenerationSnapshot:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                await self._assert_lease(session, grant, now)
                row = await self._generation_for_update(session, generation)
                if row.state != "VECTOR_WRITTEN":
                    raise GenerationStateConflictError(
                        "Only VECTOR_WRITTEN generations may be published."
                    )
                document = await session.scalar(
                    select(DocumentState).where(
                        DocumentState.workspace_id == self.workspace_id,
                        DocumentState.document_id == generation.document_id,
                    )
                )
                if document is None:
                    raise GraphMetadataStoreError("The generation document is unavailable.")
                for pointer in pointers:
                    await self._publish_pointer(
                        session,
                        pointer=pointer,
                        generation_id=generation.generation_id,
                        now=now,
                        gc_retention=gc_retention,
                    )
                    await self._activate_aggregate_revision(session, pointer=pointer, now=now)
                for tombstone in tombstones:
                    await self._tombstone_logical_record(
                        session,
                        tombstone=tombstone,
                        now=now,
                        gc_retention=gc_retention,
                    )
                document.active_generation_id = generation.generation_id
                document.current_content_hash = row.content_hash
                document.chunking_policy_version = row.chunking_policy_version
                document.collection_name = row.collection_identity
                document.chunk_count = 0 if row.tombstone else row.expected_chunk_count
                document.status = "deleted" if row.tombstone else "indexed"
                document.last_error_code = None
                document.updated_at = now
                row.state = "COMMITTED"
                row.updated_at = now
                row.committed_at = now
                await self._advance_retrieval_cache_version(session)
            return GenerationSnapshot(
                generation.generation_id,
                generation.document_id,
                "COMMITTED",
                generation.fencing_token,
                generation.tombstone,
            )
        except (
            GenerationStateConflictError,
            GraphMetadataStoreError,
            StaleFencingTokenError,
        ):
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not publish the generation.") from error

    async def mark_generation_failed(
        self, *, generation: GenerationSnapshot, error_code: str
    ) -> None:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    update(DocumentGeneration)
                    .where(
                        DocumentGeneration.workspace_id == self.workspace_id,
                        DocumentGeneration.generation_id == generation.generation_id,
                        DocumentGeneration.fencing_token == generation.fencing_token,
                        DocumentGeneration.state.in_(("PREPARING", "VECTOR_WRITTEN")),
                    )
                    .values(state="FAILED", error_code=error_code[:128], updated_at=now)
                )
                if _rowcount(result) != 1:
                    raise StaleFencingTokenError("The stale generation cannot be failed.")
                document = await session.scalar(
                    select(DocumentState).where(
                        DocumentState.workspace_id == self.workspace_id,
                        DocumentState.document_id == generation.document_id,
                    )
                )
                if (
                    document is not None
                    and document.workspace_id == self.workspace_id
                    and document.active_generation_id is None
                ):
                    document.status = "failed"
                    document.last_error_code = error_code[:128]
                    document.updated_at = now
        except StaleFencingTokenError:
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not fail the generation.") from error

    async def recover_abandoned_generations(self, *, limit: int = 100) -> int:
        """Fail generations whose document lease expired before publication."""
        if limit < 1:
            raise ValueError("Recovery limit must be positive.")
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                rows = (
                    (
                        await session.execute(
                            select(DocumentGeneration)
                            .outerjoin(
                                DocumentLease,
                                (DocumentLease.workspace_id == DocumentGeneration.workspace_id)
                                & (DocumentLease.document_id == DocumentGeneration.document_id),
                            )
                            .where(
                                DocumentGeneration.workspace_id == self.workspace_id,
                                DocumentGeneration.state.in_(("PREPARING", "VECTOR_WRITTEN")),
                                or_(
                                    DocumentLease.lease_id.is_(None),
                                    DocumentLease.expires_at <= now,
                                ),
                            )
                            .order_by(DocumentGeneration.updated_at)
                            .limit(limit)
                        )
                    )
                    .scalars()
                    .all()
                )
                for row in rows:
                    row.state = "FAILED"
                    row.error_code = "abandoned_generation"
                    row.updated_at = now
                    document = await session.scalar(
                        select(DocumentState).where(
                            DocumentState.workspace_id == self.workspace_id,
                            DocumentState.document_id == row.document_id,
                        )
                    )
                    if (
                        document is not None
                        and document.workspace_id == self.workspace_id
                        and document.active_generation_id is None
                    ):
                        document.status = "failed"
                        document.last_error_code = "abandoned_generation"
                        document.updated_at = now
                return len(rows)
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not recover abandoned generations.") from error

    async def acquire_source_lease(
        self,
        *,
        source_id: str,
        owner_id: str,
        ttl: timedelta = timedelta(minutes=5),
    ) -> SourceLeaseGrant:
        """Acquire the per-source publication lease; independent of document leases."""
        if not source_id or not owner_id or ttl <= timedelta(0):
            raise ValueError("Source lease identity and TTL must be valid.")
        now = datetime.now(timezone.utc)
        expires_at = now + ttl
        lease_id = stable_hash(f"{self.workspace_id}\0source\0{source_id}")
        try:
            async with self._sessions.begin() as session:
                row = await session.scalar(
                    select(SourceLease)
                    .where(
                        SourceLease.workspace_id == self.workspace_id,
                        SourceLease.source_id == source_id,
                    )
                    .with_for_update()
                )
                if row is not None and _utc(row.expires_at) > now and row.owner_id != owner_id:
                    raise SourceLeaseConflictError("The source is leased by another worker.")
                fencing_token = 1 if row is None else row.fencing_token + 1
                if row is None:
                    session.add(
                        SourceLease(
                            lease_id=lease_id,
                            workspace_id=self.workspace_id,
                            source_id=source_id,
                            owner_id=owner_id,
                            fencing_token=fencing_token,
                            expires_at=expires_at,
                            renewed_at=now,
                        )
                    )
                else:
                    row.owner_id = owner_id
                    row.fencing_token = fencing_token
                    row.expires_at = expires_at
                    row.renewed_at = now
            return SourceLeaseGrant(source_id, owner_id, fencing_token, expires_at)
        except SourceLeaseConflictError:
            raise
        except IntegrityError as error:
            raise SourceLeaseConflictError("The source lease changed concurrently.") from error
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not acquire the source lease.") from error

    async def release_source_lease(self, grant: SourceLeaseGrant) -> bool:
        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    delete(SourceLease).where(
                        SourceLease.workspace_id == self.workspace_id,
                        SourceLease.source_id == grant.source_id,
                        SourceLease.owner_id == grant.owner_id,
                        SourceLease.fencing_token == grant.fencing_token,
                    )
                )
                return bool(_rowcount(result))
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not release the source lease.") from error

    async def renew_source_lease(
        self,
        grant: SourceLeaseGrant,
        *,
        ttl: timedelta = timedelta(minutes=5),
    ) -> SourceLeaseGrant:
        """Extend one live source lease without changing its fencing identity."""
        if ttl <= timedelta(0):
            raise ValueError("Source lease TTL must be positive.")
        now = datetime.now(timezone.utc)
        expires_at = now + ttl
        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    update(SourceLease)
                    .where(
                        SourceLease.workspace_id == self.workspace_id,
                        SourceLease.source_id == grant.source_id,
                        SourceLease.owner_id == grant.owner_id,
                        SourceLease.fencing_token == grant.fencing_token,
                        SourceLease.expires_at > now,
                    )
                    .values(expires_at=expires_at, renewed_at=now)
                )
                if _rowcount(result) != 1:
                    raise StaleFencingTokenError(
                        "The source lease changed or expired before renewal."
                    )
        except StaleFencingTokenError:
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not renew the source lease.") from error
        return SourceLeaseGrant(
            grant.source_id,
            grant.owner_id,
            grant.fencing_token,
            expires_at,
        )

    async def current_source_state(self, source_id: str) -> ActiveSourceState:
        try:
            async with self._sessions() as session:
                row = await session.scalar(
                    select(SourceState).where(
                        SourceState.workspace_id == self.workspace_id,
                        SourceState.source_id == source_id,
                    )
                )
                if row is None or row.workspace_id != self.workspace_id:
                    return ActiveSourceState(None, None, None, None, None, None, None)
                return ActiveSourceState(
                    row.current_content_hash,
                    row.current_source_version,
                    row.parser_id,
                    row.parser_version,
                    row.chunking_policy_identity,
                    row.collection_identity,
                    row.status,
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not read source state.") from error

    async def validate_source_pointers(
        self, *, source_id: str, sample_limit: int = 50
    ) -> SourcePointerAudit:
        """Read-only drift probe for source-owned vector pointers (Q7).

        Reads ``sources.active_source_generation_id`` then scans
        ``vector_pointers`` for rows whose ``source_generation_id`` belongs to
        this source but differs from the active generation. Returns a drift
        count plus a bounded sample. Does not repair; repair stays with
        ``recover_abandoned_source_generations`` or manual intervention. Not
        wired into ``current_source_state`` (that stays a lightweight
        metadata read).
        """
        if sample_limit < 0:
            raise ValueError("Sample limit must be non-negative.")
        try:
            async with self._sessions() as session:
                source = await session.scalar(
                    select(SourceState).where(
                        SourceState.workspace_id == self.workspace_id,
                        SourceState.source_id == source_id,
                    )
                )
                active_sg_id = (
                    source.active_source_generation_id
                    if source is not None and source.workspace_id == self.workspace_id
                    else None
                )
                source_generation_ids = select(SourceGeneration.source_generation_id).where(
                    SourceGeneration.workspace_id == self.workspace_id,
                    SourceGeneration.source_id == source_id,
                )
                drift_predicates = (
                    VectorPointer.workspace_id == self.workspace_id,
                    VectorPointer.source_generation_id.in_(source_generation_ids),
                    VectorPointer.source_generation_id != active_sg_id,
                )
                drift_count = (
                    await session.scalar(
                        select(func.count()).select_from(VectorPointer).where(*drift_predicates)
                    )
                    or 0
                )
                drift_rows = (
                    await session.execute(
                        select(
                            VectorPointer.source_generation_id,
                            VectorPointer.vector_kind,
                            VectorPointer.logical_id,
                        )
                        .where(*drift_predicates)
                        .order_by(
                            VectorPointer.vector_kind,
                            VectorPointer.logical_id,
                            VectorPointer.source_generation_id,
                        )
                        .limit(sample_limit)
                    )
                ).all()
                sample = tuple(f"{r[1]}:{r[2]}->{r[0]}" for r in drift_rows)
                return SourcePointerAudit(source_id, active_sg_id, drift_count, sample)
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not validate source pointers.") from error

    async def begin_source_generation(
        self,
        *,
        grant: SourceLeaseGrant,
        relative_path: str,
        file_name: str,
        media_type: str,
        content_hash: str,
        source_version: str,
        parser_id: str,
        parser_version: str,
        chunking_policy_identity: str,
        collection_identity: str = "graph-v1",
        source_generation_id: str | None = None,
        tombstone: bool = False,
        expected_document_count: int = 0,
        expected_chunk_count: int = 0,
        expected_entity_count: int = 0,
        expected_relation_count: int = 0,
    ) -> SourceGenerationSnapshot:
        await self.ensure_workspace()
        now = datetime.now(timezone.utc)
        source_generation_id = source_generation_id or uuid4().hex
        try:
            async with self._sessions.begin() as session:
                await self._assert_source_lease(session, grant, now)
                source = await session.scalar(
                    select(SourceState).where(
                        SourceState.workspace_id == self.workspace_id,
                        SourceState.source_id == grant.source_id,
                    )
                )
                if source is None:
                    source = SourceState(
                        workspace_id=self.workspace_id,
                        source_id=grant.source_id,
                        relative_path=relative_path,
                        file_name=file_name,
                        media_type=media_type,
                        active_source_generation_id=None,
                        current_source_version=None,
                        current_content_hash=None,
                        parser_id=None,
                        parser_version=None,
                        chunking_policy_identity=None,
                        collection_identity=None,
                        status="indexing",
                        last_error_code=None,
                        updated_at=now,
                    )
                    session.add(source)
                elif source.workspace_id != self.workspace_id:
                    raise GraphMetadataStoreError("The source belongs to another workspace.")
                elif source.active_source_generation_id is None:
                    source.status = "indexing"
                    source.last_error_code = None
                    source.updated_at = now
                session.add(
                    SourceGeneration(
                        source_generation_id=source_generation_id,
                        workspace_id=self.workspace_id,
                        source_id=grant.source_id,
                        state="PREPARING",
                        fencing_token=grant.fencing_token,
                        parser_id=parser_id,
                        parser_version=parser_version,
                        chunking_policy_identity=chunking_policy_identity,
                        collection_identity=collection_identity,
                        content_hash=content_hash,
                        source_version=source_version,
                        expected_document_count=expected_document_count,
                        expected_chunk_count=expected_chunk_count,
                        expected_entity_count=expected_entity_count,
                        expected_relation_count=expected_relation_count,
                        tombstone=tombstone,
                        attempt_id=None,
                        error_code=None,
                        created_at=now,
                        updated_at=now,
                        committed_at=None,
                    )
                )
            return SourceGenerationSnapshot(
                source_generation_id, grant.source_id, "PREPARING", grant.fencing_token, tombstone
            )
        except (GraphMetadataStoreError, StaleFencingTokenError):
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not begin the source generation.") from error

    async def transition_source_generation(
        self,
        *,
        generation: SourceGenerationSnapshot,
        expected_state: GenerationState,
        next_state: GenerationState,
    ) -> SourceGenerationSnapshot:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    update(SourceGeneration)
                    .where(
                        SourceGeneration.workspace_id == self.workspace_id,
                        SourceGeneration.source_generation_id == generation.source_generation_id,
                        SourceGeneration.fencing_token == generation.fencing_token,
                        SourceGeneration.state == expected_state,
                    )
                    .values(state=next_state, updated_at=now)
                )
                if _rowcount(result) != 1:
                    raise StaleFencingTokenError(
                        "The source generation state or fencing token changed before transition."
                    )
            return SourceGenerationSnapshot(
                generation.source_generation_id,
                generation.source_id,
                next_state,
                generation.fencing_token,
                generation.tombstone,
            )
        except StaleFencingTokenError:
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError(
                "SQL could not transition the source generation."
            ) from error

    async def reopen_source_generation_for_graph_retry(
        self,
        *,
        grant: SourceLeaseGrant,
        generation: SourceGenerationSnapshot,
    ) -> SourceGenerationSnapshot:
        """Return a conflicted VECTOR_WRITTEN generation to fenced staging."""
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                await self._assert_source_lease(session, grant, now)
                result = await session.execute(
                    update(SourceGeneration)
                    .where(
                        SourceGeneration.workspace_id == self.workspace_id,
                        SourceGeneration.source_generation_id == generation.source_generation_id,
                        SourceGeneration.fencing_token == generation.fencing_token,
                        SourceGeneration.state == "VECTOR_WRITTEN",
                    )
                    .values(state="PREPARING", updated_at=now)
                )
                if _rowcount(result) != 1:
                    raise StaleFencingTokenError(
                        "The source generation cannot be reopened for graph retry."
                    )
        except StaleFencingTokenError:
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError(
                "SQL could not reopen the source generation for graph retry."
            ) from error
        return SourceGenerationSnapshot(
            generation.source_generation_id,
            generation.source_id,
            "PREPARING",
            generation.fencing_token,
            generation.tombstone,
        )

    async def stage_source_documents(
        self,
        *,
        generation: SourceGenerationSnapshot,
        documents: Sequence[PreparedDocument],
    ) -> None:
        """Stage logical-document identity, provenance, and table metadata."""
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                generation_row = await self._source_generation_for_update(session, generation)
                if generation_row.state != "PREPARING":
                    raise GenerationStateConflictError(
                        "Source document staging requires a PREPARING source generation."
                    )
                await session.execute(
                    delete(SourceGenerationDiagnostic).where(
                        SourceGenerationDiagnostic.workspace_id == self.workspace_id,
                        SourceGenerationDiagnostic.source_generation_id
                        == generation.source_generation_id,
                    )
                )
                await session.execute(
                    delete(SourceBlockRecord).where(
                        SourceBlockRecord.workspace_id == self.workspace_id,
                        SourceBlockRecord.source_generation_id == generation.source_generation_id,
                    )
                )
                await session.execute(
                    delete(SourceDocumentRecord).where(
                        SourceDocumentRecord.workspace_id == self.workspace_id,
                        SourceDocumentRecord.source_generation_id
                        == generation.source_generation_id,
                    )
                )
                diagnostic_index = 0
                for document_index, prepared in enumerate(documents):
                    document = prepared.document
                    if document.source_id != generation.source_id:
                        raise GraphMetadataStoreError(
                            "A staged logical document belongs to another source."
                        )
                    if (
                        document.parser_id != generation_row.parser_id
                        or document.parser_version != generation_row.parser_version
                    ):
                        raise GraphMetadataStoreError(
                            "A staged logical document has a different Parser identity."
                        )
                    source_document_pk = stable_hash(
                        f"{self.workspace_id}\0{generation.source_generation_id}\0"
                        f"{document.document_id}"
                    )
                    session.add(
                        SourceDocumentRecord(
                            source_document_pk=source_document_pk,
                            workspace_id=self.workspace_id,
                            source_generation_id=generation.source_generation_id,
                            source_id=generation.source_id,
                            document_id=document.document_id,
                            document_index=document_index,
                            logical_key=document.logical_key,
                            title=document.title,
                            parser_id=document.parser_id,
                            parser_version=document.parser_version,
                            content_hash=document.content_hash,
                            created_at=now,
                        )
                    )
                    for block in document.blocks:
                        table = block.table_data
                        session.add(
                            SourceBlockRecord(
                                source_block_pk=stable_hash(
                                    f"{self.workspace_id}\0"
                                    f"{generation.source_generation_id}\0{block.block_id}"
                                ),
                                workspace_id=self.workspace_id,
                                source_generation_id=generation.source_generation_id,
                                source_document_pk=source_document_pk,
                                document_id=document.document_id,
                                block_id=block.block_id,
                                block_index=block.block_index,
                                kind=block.kind,
                                heading_path=json.dumps(
                                    block.heading_path,
                                    ensure_ascii=False,
                                    separators=(",", ":"),
                                ),
                                source_spans=_serialize_source_spans(block.spans),
                                table_state=table.state if table is not None else None,
                                table_headers=(
                                    json.dumps(
                                        table.headers,
                                        ensure_ascii=False,
                                        separators=(",", ":"),
                                    )
                                    if table is not None
                                    else None
                                ),
                                table_rows=(
                                    json.dumps(
                                        table.rows,
                                        ensure_ascii=False,
                                        separators=(",", ":"),
                                    )
                                    if table is not None
                                    else None
                                ),
                                table_text=(table.faithful_text if table is not None else None),
                                created_at=now,
                            )
                        )
                    for diagnostic in document.diagnostics:
                        if diagnostic.source_id != generation.source_id:
                            raise GraphMetadataStoreError(
                                "A staged diagnostic belongs to another source."
                            )
                        session.add(
                            SourceGenerationDiagnostic(
                                workspace_id=self.workspace_id,
                                source_generation_id=generation.source_generation_id,
                                diagnostic_index=diagnostic_index,
                                code=diagnostic.code,
                                severity=diagnostic.severity,
                                relative_locator=diagnostic.relative_locator,
                                page_number=diagnostic.page_number,
                                row_number=diagnostic.row_number,
                                created_at=now,
                            )
                        )
                        diagnostic_index += 1
                generation_row.expected_document_count = len(documents)
                generation_row.updated_at = now
        except (
            GenerationStateConflictError,
            GraphMetadataStoreError,
            StaleFencingTokenError,
        ):
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not stage source documents.") from error

    async def stage_source_chunks(
        self,
        *,
        generation: SourceGenerationSnapshot,
        chunks: Sequence[Chunk],
    ) -> None:
        """Stage source-owned ``Chunk`` rows for one source generation.

        Slice 3c contract (Q3/Q5, grill-me 2026-07-25): deletes stale rows by
        ``(workspace_id, source_generation_id)`` then writes one
        ``ChunkRecord`` per shared ``Chunk``. Each row writes
        ``source_generation_id = sg_id`` and leaves ``generation_id = NULL``
        (the document-generation domain is untouched). The ``document_id``
        slot is filled with ``source_id`` per the source-key convention (Q5),
        so ``ix_chunk_source_active_lookup (workspace_id, document_id,
        source_generation_id)`` serves active-generation chunk lookups keyed by
        source. The row pk is ``stable_hash(workspace\0sg_id\0chunk_id)``,
        disjoint from the document-path pk namespace by construction.
        Mirrors ``store_chunks`` structure; the source path emits
        ``SourceGenerationSnapshot``-owned rows only.
        """
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                row = await self._source_generation_for_update(session, generation)
                if row.state != "PREPARING":
                    raise GenerationStateConflictError(
                        "Source chunk staging requires a PREPARING source generation."
                    )
                staged_document_ids = set(
                    await session.scalars(
                        select(SourceDocumentRecord.document_id).where(
                            SourceDocumentRecord.workspace_id == self.workspace_id,
                            SourceDocumentRecord.source_generation_id
                            == generation.source_generation_id,
                        )
                    )
                )
                if len(staged_document_ids) != row.expected_document_count:
                    raise GenerationStateConflictError(
                        "Source chunks require the complete staged logical-document set."
                    )
                await session.execute(
                    delete(ChunkRecord).where(
                        ChunkRecord.workspace_id == self.workspace_id,
                        ChunkRecord.source_generation_id == generation.source_generation_id,
                    )
                )
                for chunk in chunks:
                    if chunk.source_id != generation.source_id:
                        raise GraphMetadataStoreError("A staged chunk belongs to another source.")
                    if chunk.document_id not in staged_document_ids:
                        raise GraphMetadataStoreError(
                            "A staged chunk belongs to an unstaged logical document."
                        )
                    session.add(
                        ChunkRecord(
                            chunk_pk=stable_hash(
                                f"{self.workspace_id}\0{generation.source_generation_id}\0{chunk.chunk_id}"
                            ),
                            workspace_id=self.workspace_id,
                            generation_id=None,
                            document_id=generation.source_id,
                            chunk_id=chunk.chunk_id,
                            chunk_index=chunk.chunk_index,
                            token_count=chunk.token_count,
                            heading_path=json.dumps(
                                chunk.heading_path, ensure_ascii=False, separators=(",", ":")
                            ),
                            start_offset=chunk.start_offset,
                            end_offset=chunk.end_offset,
                            text=chunk.text,
                            source_path=chunk.source_path,
                            content_hash=chunk.content_hash,
                            source_generation_id=generation.source_generation_id,
                            logical_document_id=chunk.document_id,
                            contributing_block_ids=json.dumps(
                                chunk.contributing_block_ids,
                                ensure_ascii=False,
                                separators=(",", ":"),
                            ),
                            source_spans=_serialize_source_spans(chunk.spans),
                            created_at=now,
                        )
                    )
                row.expected_chunk_count = len(chunks)
                row.updated_at = now
        except (
            GenerationStateConflictError,
            GraphMetadataStoreError,
            StaleFencingTokenError,
        ):
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not stage source chunks.") from error

    async def stage_source_vector_manifest(
        self,
        *,
        generation: SourceGenerationSnapshot,
        entries: Sequence[VectorManifestEntry],
    ) -> None:
        """Persist every physical vector identity before any vector upsert."""
        keys = [(entry.kind, entry.logical_id) for entry in entries]
        if len(keys) != len(set(keys)):
            raise ValueError("Source vector manifests require unique logical keys.")
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                row = await self._source_generation_for_update(session, generation)
                if row.state != "PREPARING":
                    raise GenerationStateConflictError(
                        "Source vector manifests require a PREPARING source generation."
                    )
                existing = {
                    (manifest.vector_kind, manifest.logical_id): manifest
                    for manifest in await session.scalars(
                        select(SourceGenerationVector).where(
                            SourceGenerationVector.workspace_id == self.workspace_id,
                            SourceGenerationVector.source_generation_id
                            == generation.source_generation_id,
                        )
                    )
                }
                for entry in entries:
                    if not entry.logical_id or not entry.physical_id:
                        raise GraphMetadataStoreError(
                            "Source vector manifests require stable identities."
                        )
                    prior = existing.get((entry.kind, entry.logical_id))
                    if prior is not None:
                        if prior.physical_id != entry.physical_id:
                            raise GraphMetadataStoreError(
                                "A source manifest key cannot change physical identity."
                            )
                        continue
                    session.add(
                        SourceGenerationVector(
                            manifest_id=stable_hash(
                                f"{self.workspace_id}\0"
                                f"{generation.source_generation_id}\0"
                                f"{entry.kind}\0{entry.logical_id}"
                            ),
                            workspace_id=self.workspace_id,
                            source_generation_id=generation.source_generation_id,
                            vector_kind=entry.kind,
                            logical_id=entry.logical_id,
                            physical_id=entry.physical_id,
                            created_at=now,
                        )
                    )
        except (
            GenerationStateConflictError,
            GraphMetadataStoreError,
            StaleFencingTokenError,
        ):
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError(
                "SQL could not stage the source vector manifest."
            ) from error

    async def _can_tombstone_graph_pointer_without_active_evidence(
        self,
        session: AsyncSession,
        *,
        key: tuple[str, str],
        excluding_source_id: str,
    ) -> bool:
        kind, logical_id = key
        if kind == "chunk":
            return False
        pointer = await session.scalar(
            select(VectorPointer).where(
                VectorPointer.workspace_id == self.workspace_id,
                VectorPointer.vector_kind == kind,
                VectorPointer.logical_id == logical_id,
            )
        )
        if pointer is None or pointer.source_generation_id is None:
            return False
        owner_generation = await session.scalar(
            select(SourceGeneration.source_generation_id).where(
                SourceGeneration.workspace_id == self.workspace_id,
                SourceGeneration.source_generation_id == pointer.source_generation_id,
            )
        )
        if owner_generation is None:
            return False
        if kind == "entity":
            statement = (
                select(func.count(EntityChunkEvidence.evidence_id))
                .select_from(EntityChunkEvidence)
                .join(EntityRecord, EntityRecord.entity_pk == EntityChunkEvidence.entity_pk)
                .join(ChunkRecord, ChunkRecord.chunk_pk == EntityChunkEvidence.chunk_pk)
                .where(
                    EntityRecord.workspace_id == self.workspace_id,
                    EntityRecord.entity_id == logical_id,
                    ChunkRecord.document_id != excluding_source_id,
                )
            )
        else:
            statement = (
                select(func.count(RelationChunkEvidence.evidence_id))
                .select_from(RelationChunkEvidence)
                .join(
                    RelationRecord,
                    RelationRecord.relation_pk == RelationChunkEvidence.relation_pk,
                )
                .join(ChunkRecord, ChunkRecord.chunk_pk == RelationChunkEvidence.chunk_pk)
                .where(
                    RelationRecord.workspace_id == self.workspace_id,
                    RelationRecord.relation_id == logical_id,
                    ChunkRecord.document_id != excluding_source_id,
                )
            )
        legacy_statement, source_statement = _active_chunk_owner_statements(
            statement,
            workspace_id=self.workspace_id,
        )
        legacy_evidence = await session.scalar(legacy_statement)
        source_evidence = await session.scalar(source_statement)
        return int(legacy_evidence or 0) + int(source_evidence or 0) == 0

    async def publish_source_generation(
        self,
        *,
        grant: SourceLeaseGrant,
        generation: SourceGenerationSnapshot,
        pointers: Sequence[VectorPointerUpdate],
        tombstones: Sequence[VectorTombstone] = (),
        graph_baseline: Sequence[GraphPointerBaseline] = (),
        gc_retention: timedelta = timedelta(hours=24),
    ) -> SourceGenerationSnapshot:
        """Atomically switch source-owned pointers and commit the generation.

        Slice 3c full form (Q6, grill-me 2026-07-25): structurally parallel to
        ``publish_generation``. For each pointer: ``_publish_source_pointer``
        (writes ``VectorPointer.source_generation_id``, leaves
        ``generation_id`` NULL) + ``_activate_aggregate_revision`` (reused
        verbatim per Q4 — it only touches ``(workspace, vector_kind,
        logical_id)`` keys and aggregate revisions, never ``generation_id``).
        For each tombstone: ``_tombstone_logical_record`` (reused verbatim).
        Then atomically advance ``sources.active_source_generation_id`` /
        version / parser / schema identity and set
        ``source_generations.state = COMMITTED``. Pointer switching and
        source-state commit share one fenced transaction (Q6: no split-step
        variant). Tombstones cannot publish Chunk pointers, but may publish
        entity/relation pointers re-aggregated from other active sources.
        Non-empty snapshots must publish exactly one chunk pointer for every
        staged chunk.
        """
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                await self._assert_source_lease(session, grant, now)
                row = await self._source_generation_for_update(session, generation)
                if row.state != "VECTOR_WRITTEN":
                    raise GenerationStateConflictError(
                        "Only VECTOR_WRITTEN source generations may be published."
                    )
                source = await session.scalar(
                    select(SourceState).where(
                        SourceState.workspace_id == self.workspace_id,
                        SourceState.source_id == generation.source_id,
                    )
                )
                if source is None:
                    raise GraphMetadataStoreError("The source state is unavailable.")
                staged_document_count = await session.scalar(
                    select(func.count(SourceDocumentRecord.source_document_pk)).where(
                        SourceDocumentRecord.workspace_id == self.workspace_id,
                        SourceDocumentRecord.source_generation_id
                        == generation.source_generation_id,
                    )
                )
                staged_chunk_ids = set(
                    await session.scalars(
                        select(ChunkRecord.chunk_id).where(
                            ChunkRecord.workspace_id == self.workspace_id,
                            ChunkRecord.source_generation_id == generation.source_generation_id,
                        )
                    )
                )
                chunk_pointer_ids = tuple(
                    pointer.logical_id for pointer in pointers if pointer.kind == "chunk"
                )
                pointer_keys = tuple((pointer.kind, pointer.logical_id) for pointer in pointers)
                manifest_rows = tuple(
                    await session.scalars(
                        select(SourceGenerationVector).where(
                            SourceGenerationVector.workspace_id == self.workspace_id,
                            SourceGenerationVector.source_generation_id
                            == generation.source_generation_id,
                        )
                    )
                )
                manifest_records = {
                    (row.vector_kind, row.logical_id, row.physical_id) for row in manifest_rows
                }
                pointer_records = {
                    (pointer.kind, pointer.logical_id, pointer.physical_id) for pointer in pointers
                }
                tombstone_keys = tuple(
                    (tombstone.kind, tombstone.logical_id) for tombstone in tombstones
                )
                graph_operation_keys = {
                    (kind, logical_id)
                    for kind, logical_id in (*pointer_keys, *tombstone_keys)
                    if kind in ("entity", "relation")
                }
                graph_baseline_keys = {(item.kind, item.logical_id) for item in graph_baseline}
                pointer_counts = {
                    kind: sum(pointer.kind == kind for pointer in pointers)
                    for kind in ("chunk", "entity", "relation")
                }
                if int(staged_document_count or 0) != row.expected_document_count:
                    raise GenerationStateConflictError(
                        "Source logical documents do not match the generation manifest."
                    )
                if (
                    len(staged_chunk_ids) != row.expected_chunk_count
                    or len(chunk_pointer_ids) != row.expected_chunk_count
                    or set(chunk_pointer_ids) != staged_chunk_ids
                ):
                    raise GenerationStateConflictError(
                        "Source chunk pointers do not match the staged source chunks."
                    )
                if (
                    pointer_counts["entity"] != row.expected_entity_count
                    or pointer_counts["relation"] != row.expected_relation_count
                    or not pointer_records.issubset(manifest_records)
                ):
                    raise GenerationStateConflictError(
                        "Source vector pointers are not covered by the staged vector manifest."
                    )
                if (
                    len(pointer_keys) != len(set(pointer_keys))
                    or len(tombstone_keys) != len(set(tombstone_keys))
                    or set(pointer_keys) & set(tombstone_keys)
                ):
                    raise GenerationStateConflictError(
                        "Source publication contains duplicate or conflicting pointer operations."
                    )
                if graph_baseline and (
                    len(graph_baseline_keys) != len(graph_baseline)
                    or graph_baseline_keys != graph_operation_keys
                ):
                    raise GenerationStateConflictError(
                        "Source graph operations do not match their pointer baseline."
                    )
                if row.tombstone and any(pointer.kind == "chunk" for pointer in pointers):
                    raise GenerationStateConflictError(
                        "Tombstone source generations cannot publish Chunk pointers."
                    )
                active_pointer_keys: set[tuple[str, str]] = set()
                if source.active_source_generation_id is not None:
                    active_pointer_rows = await session.execute(
                        select(VectorPointer.vector_kind, VectorPointer.logical_id).where(
                            VectorPointer.workspace_id == self.workspace_id,
                            VectorPointer.source_generation_id
                            == source.active_source_generation_id,
                        )
                    )
                    active_pointer_keys = {
                        (vector_kind, logical_id) for vector_kind, logical_id in active_pointer_rows
                    }
                unexpected_tombstones = set(tombstone_keys) - active_pointer_keys
                permitted_graph_tombstones = {
                    key
                    for key in unexpected_tombstones
                    if await self._can_tombstone_graph_pointer_without_active_evidence(
                        session,
                        key=key,
                        excluding_source_id=generation.source_id,
                    )
                }
                if unexpected_tombstones - permitted_graph_tombstones:
                    raise GenerationStateConflictError(
                        "Source publications may only tombstone active pointers owned by this source."
                    )
                missing_tombstones = active_pointer_keys - set(pointer_keys) - set(tombstone_keys)
                if missing_tombstones:
                    raise GenerationStateConflictError(
                        "Removed source pointers must be tombstoned before publication."
                    )
                await self._claim_graph_pointer_baseline(
                    session,
                    baseline=graph_baseline,
                    now=now,
                )
                self._enqueue_source_manifest_gc(
                    session,
                    manifests=tuple(
                        manifest
                        for manifest in manifest_rows
                        if (
                            manifest.vector_kind,
                            manifest.logical_id,
                            manifest.physical_id,
                        )
                        not in pointer_records
                    ),
                    now=now,
                )
                for pointer in pointers:
                    await self._publish_source_pointer(
                        session,
                        pointer=pointer,
                        source_generation_id=generation.source_generation_id,
                        now=now,
                        gc_retention=gc_retention,
                    )
                    await self._activate_aggregate_revision(session, pointer=pointer, now=now)
                for tombstone in tombstones:
                    await self._tombstone_logical_record(
                        session,
                        tombstone=tombstone,
                        now=now,
                        gc_retention=gc_retention,
                    )
                source.active_source_generation_id = generation.source_generation_id
                source.current_source_version = row.source_version
                source.current_content_hash = row.content_hash
                source.parser_id = row.parser_id
                source.parser_version = row.parser_version
                source.chunking_policy_identity = row.chunking_policy_identity
                source.collection_identity = row.collection_identity
                source.status = "deleted" if row.tombstone else "indexed"
                source.last_error_code = None
                source.updated_at = now
                row.state = "COMMITTED"
                row.updated_at = now
                row.committed_at = now
                await self._advance_retrieval_cache_version(session)
            return SourceGenerationSnapshot(
                generation.source_generation_id,
                generation.source_id,
                "COMMITTED",
                generation.fencing_token,
                generation.tombstone,
            )
        except (
            GenerationStateConflictError,
            GraphMetadataStoreError,
            StaleFencingTokenError,
        ):
            raise
        except SQLAlchemyError as error:
            if graph_baseline:
                raise GraphPublicationConflictError(
                    "A shared graph publication conflicted with another writer."
                ) from error
            raise GraphMetadataStoreError("SQL could not publish the source generation.") from error

    def _enqueue_source_manifest_gc(
        self,
        session: AsyncSession,
        *,
        manifests: Sequence[SourceGenerationVector],
        now: datetime,
    ) -> None:
        for manifest in manifests:
            session.add(
                GcJob(
                    job_id=uuid4().hex,
                    workspace_id=self.workspace_id,
                    vector_kind=manifest.vector_kind,
                    logical_id=manifest.logical_id,
                    physical_id=manifest.physical_id,
                    state="GC_PENDING",
                    retry_count=0,
                    next_retry_at=None,
                    error_code=None,
                    eligible_at=now,
                    rollback_protected=False,
                    created_at=now,
                    updated_at=now,
                )
            )

    async def _queue_failed_source_vectors(
        self,
        session: AsyncSession,
        *,
        source_generation_id: str,
        now: datetime,
    ) -> None:
        manifests = tuple(
            await session.scalars(
                select(SourceGenerationVector).where(
                    SourceGenerationVector.workspace_id == self.workspace_id,
                    SourceGenerationVector.source_generation_id == source_generation_id,
                )
            )
        )
        self._enqueue_source_manifest_gc(session, manifests=manifests, now=now)

    async def mark_source_generation_failed(
        self, *, generation: SourceGenerationSnapshot, error_code: str
    ) -> None:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    update(SourceGeneration)
                    .where(
                        SourceGeneration.workspace_id == self.workspace_id,
                        SourceGeneration.source_generation_id == generation.source_generation_id,
                        SourceGeneration.fencing_token == generation.fencing_token,
                        SourceGeneration.state.in_(("PREPARING", "VECTOR_WRITTEN")),
                    )
                    .values(state="FAILED", error_code=error_code[:128], updated_at=now)
                )
                if _rowcount(result) != 1:
                    raise StaleFencingTokenError("The stale source generation cannot be failed.")
                await self._queue_failed_source_vectors(
                    session,
                    source_generation_id=generation.source_generation_id,
                    now=now,
                )
                source = await session.scalar(
                    select(SourceState).where(
                        SourceState.workspace_id == self.workspace_id,
                        SourceState.source_id == generation.source_id,
                    )
                )
                if (
                    source is not None
                    and source.workspace_id == self.workspace_id
                    and source.active_source_generation_id is None
                ):
                    source.status = "failed"
                    source.last_error_code = error_code[:128]
                    source.updated_at = now
        except StaleFencingTokenError:
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not fail the source generation.") from error

    async def recover_abandoned_source_generations(self, *, limit: int = 100) -> int:
        """Fail source generations whose lease expired before publication."""
        if limit < 1:
            raise ValueError("Recovery limit must be positive.")
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                rows = (
                    (
                        await session.execute(
                            select(SourceGeneration)
                            .outerjoin(
                                SourceLease,
                                (SourceLease.workspace_id == SourceGeneration.workspace_id)
                                & (SourceLease.source_id == SourceGeneration.source_id),
                            )
                            .where(
                                SourceGeneration.workspace_id == self.workspace_id,
                                SourceGeneration.state.in_(("PREPARING", "VECTOR_WRITTEN")),
                                or_(
                                    SourceLease.lease_id.is_(None),
                                    SourceLease.expires_at <= now,
                                    SourceLease.fencing_token != SourceGeneration.fencing_token,
                                ),
                            )
                            .order_by(SourceGeneration.updated_at)
                            .limit(limit)
                        )
                    )
                    .scalars()
                    .all()
                )
                for row in rows:
                    row.state = "FAILED"
                    row.error_code = "abandoned_generation"
                    row.updated_at = now
                    await self._queue_failed_source_vectors(
                        session,
                        source_generation_id=row.source_generation_id,
                        now=now,
                    )
                    source = await session.scalar(
                        select(SourceState).where(
                            SourceState.workspace_id == self.workspace_id,
                            SourceState.source_id == row.source_id,
                        )
                    )
                    if (
                        source is not None
                        and source.workspace_id == self.workspace_id
                        and source.active_source_generation_id is None
                    ):
                        source.status = "failed"
                        source.last_error_code = "abandoned_generation"
                        source.updated_at = now
                return len(rows)
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError(
                "SQL could not recover abandoned source generations."
            ) from error

    async def _assert_source_lease(
        self, session: AsyncSession, grant: SourceLeaseGrant, now: datetime
    ) -> SourceLease:
        row = await session.scalar(
            select(SourceLease)
            .where(
                SourceLease.workspace_id == self.workspace_id,
                SourceLease.source_id == grant.source_id,
            )
            .with_for_update()
        )
        if (
            row is None
            or row.owner_id != grant.owner_id
            or row.fencing_token != grant.fencing_token
            or _utc(row.expires_at) <= now
        ):
            raise StaleFencingTokenError("The source lease is absent, stale, or expired.")
        return row

    async def _source_generation_for_update(
        self, session: AsyncSession, generation: SourceGenerationSnapshot
    ) -> SourceGeneration:
        row = await session.scalar(
            select(SourceGeneration)
            .where(
                SourceGeneration.workspace_id == self.workspace_id,
                SourceGeneration.source_generation_id == generation.source_generation_id,
            )
            .with_for_update()
        )
        if row is None:
            raise GraphMetadataStoreError("The source generation does not exist.")
        if row.fencing_token != generation.fencing_token:
            raise StaleFencingTokenError("The source generation fencing token is stale.")
        return row

    async def create_reindex_job(
        self,
        document_ids: Sequence[str],
        *,
        requested_by: str = "admin",
        job_id: str | None = None,
        source_ids: Mapping[str, str] | None = None,
    ) -> ReindexJobSnapshot:
        """Persist an explicit per-document reindex plan before any work begins."""
        return await self._create_reindex_job(
            document_ids,
            requested_by=requested_by,
            job_id=job_id,
            reuse_active=False,
            source_ids=source_ids,
        )

    async def create_reindex_job_if_absent(
        self,
        document_ids: Sequence[str],
        *,
        requested_by: str,
        source_ids: Mapping[str, str] | None = None,
    ) -> ReindexJobSnapshot:
        """Reuse an active policy job so repeated startups do not duplicate work."""
        return await self._create_reindex_job(
            document_ids,
            requested_by=requested_by,
            job_id=None,
            reuse_active=True,
            source_ids=source_ids,
        )

    async def _create_reindex_job(
        self,
        document_ids: Sequence[str],
        *,
        requested_by: str,
        job_id: str | None,
        reuse_active: bool,
        source_ids: Mapping[str, str] | None,
    ) -> ReindexJobSnapshot:
        if not requested_by.strip():
            raise ValueError("Reindex requester must not be blank.")
        normalized = tuple(dict.fromkeys(document_id.strip() for document_id in document_ids))
        if any(not document_id for document_id in normalized):
            raise ValueError("Reindex document IDs must not be blank.")
        source_ids = source_ids or {}
        if any(
            document_id in source_ids and not source_ids[document_id].strip()
            for document_id in normalized
        ):
            raise ValueError("Reindex source IDs must not be blank.")
        now = datetime.now(timezone.utc)
        selected_job_id = job_id or uuid4().hex
        initial_state = "PENDING" if normalized else "COMPLETED"
        try:
            async with self._sessions.begin() as session:
                active_job: ReindexJob | None = None
                if reuse_active:
                    active_job = await session.scalar(
                        select(ReindexJob)
                        .where(
                            ReindexJob.workspace_id == self.workspace_id,
                            ReindexJob.requested_by == requested_by[:255],
                            ReindexJob.state.in_(("PENDING", "RUNNING")),
                        )
                        .order_by(ReindexJob.created_at)
                        .limit(1)
                    )
                    if active_job is not None:
                        selected_job_id = active_job.job_id
                if not reuse_active or active_job is None:
                    session.add(
                        ReindexJob(
                            job_id=selected_job_id,
                            workspace_id=self.workspace_id,
                            state=initial_state,
                            requested_by=requested_by[:255],
                            created_at=now,
                            updated_at=now,
                            finished_at=now if not normalized else None,
                        )
                    )
                    for document_id in normalized:
                        session.add(
                            ReindexJobItem(
                                item_id=stable_hash(
                                    f"{self.workspace_id}\0{selected_job_id}\0{document_id}"
                                ),
                                job_id=selected_job_id,
                                document_id=document_id[:255],
                                source_id=(
                                    source_ids[document_id][:255]
                                    if document_id in source_ids
                                    else None
                                ),
                                state="PENDING",
                                retry_count=0,
                                error_code=None,
                                claim_token=None,
                                claimed_by=None,
                                updated_at=now,
                            )
                        )
        except IntegrityError as error:
            raise GraphMetadataStoreError("The reindex job already exists.") from error
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not create the reindex job.") from error
        snapshot = await self.get_reindex_job(selected_job_id)
        if snapshot is None:  # pragma: no cover - transaction visibility invariant
            raise GraphMetadataStoreError("SQL did not retain the reindex job.")
        return snapshot

    async def get_reindex_job(self, job_id: str) -> ReindexJobSnapshot | None:
        try:
            async with self._sessions() as session:
                job = await session.scalar(
                    select(ReindexJob).where(
                        ReindexJob.workspace_id == self.workspace_id,
                        ReindexJob.job_id == job_id,
                    )
                )
                if job is None:
                    return None
                items = (
                    (
                        await session.execute(
                            select(ReindexJobItem)
                            .where(ReindexJobItem.job_id == job.job_id)
                            .order_by(ReindexJobItem.item_id)
                        )
                    )
                    .scalars()
                    .all()
                )
                return ReindexJobSnapshot(
                    job_id=job.job_id,
                    state=job.state,
                    requested_by=job.requested_by,
                    created_at=_utc(job.created_at),
                    updated_at=_utc(job.updated_at),
                    finished_at=_utc(job.finished_at) if job.finished_at else None,
                    items=tuple(
                        ReindexJobItemSnapshot(
                            item_id=item.item_id,
                            document_id=item.document_id,
                            state=item.state,
                            retry_count=item.retry_count,
                            error_code=item.error_code,
                            updated_at=_utc(item.updated_at),
                        )
                        for item in items
                    ),
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not read the reindex job.") from error

    async def cancel_reindex_job(self, job_id: str) -> ReindexJobSnapshot | None:
        """Fence every unfinished item so a rollback can wait for workers to settle."""
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                job = await session.scalar(
                    select(ReindexJob)
                    .where(
                        ReindexJob.workspace_id == self.workspace_id,
                        ReindexJob.job_id == job_id,
                    )
                    .with_for_update()
                )
                if job is None:
                    return None
                if job.state in {"PENDING", "RUNNING"}:
                    await session.execute(
                        update(ReindexJobItem)
                        .where(
                            ReindexJobItem.job_id == job_id,
                            ReindexJobItem.state != "SUCCEEDED",
                        )
                        .values(
                            state="CANCELLED",
                            error_code="job_cancelled",
                            claim_token=None,
                            claimed_by=None,
                            updated_at=now,
                        )
                    )
                    job.state = "CANCELLED"
                    job.updated_at = now
                    job.finished_at = now
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not cancel the reindex job.") from error
        return await self.get_reindex_job(job_id)

    async def latest_reindex_job(self, *, requested_by: str) -> ReindexJobSnapshot | None:
        """Return the newest job for one stable requester in this workspace."""
        if not requested_by.strip():
            raise ValueError("Reindex requester must not be blank.")
        try:
            async with self._sessions() as session:
                job_id = await session.scalar(
                    select(ReindexJob.job_id)
                    .where(
                        ReindexJob.workspace_id == self.workspace_id,
                        ReindexJob.requested_by == requested_by[:255],
                    )
                    .order_by(ReindexJob.created_at.desc(), ReindexJob.job_id.desc())
                    .limit(1)
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not read the latest reindex job.") from error
        return await self.get_reindex_job(job_id) if job_id is not None else None

    async def unified_cutover_status(
        self, *, job_id: str, golden_parity_passed: bool
    ) -> UnifiedCutoverStatus | None:
        """Evaluate the four objective maintenance-window cutover criteria."""
        try:
            async with self._sessions() as session:
                job = await session.scalar(
                    select(ReindexJob).where(
                        ReindexJob.workspace_id == self.workspace_id,
                        ReindexJob.job_id == job_id,
                    )
                )
                if job is None:
                    return None
                items = tuple(
                    await session.scalars(
                        select(ReindexJobItem)
                        .where(ReindexJobItem.job_id == job_id)
                        .order_by(ReindexJobItem.item_id)
                    )
                )
                legacy_count, legacy_chunks = (
                    await session.execute(
                        select(
                            func.count(DocumentState.document_id),
                            func.coalesce(func.sum(DocumentState.chunk_count), 0),
                        ).where(
                            DocumentState.workspace_id == self.workspace_id,
                            DocumentState.status == "indexed",
                        )
                    )
                ).one()
                active_source_filter = (
                    SourceState.workspace_id == self.workspace_id,
                    SourceState.status == "indexed",
                    SourceGeneration.state == "COMMITTED",
                )
                unified_count = await session.scalar(
                    select(func.count(SourceState.source_id))
                    .join(
                        SourceGeneration,
                        (SourceGeneration.workspace_id == SourceState.workspace_id)
                        & (
                            SourceGeneration.source_generation_id
                            == SourceState.active_source_generation_id
                        ),
                    )
                    .where(*active_source_filter)
                )
                unified_documents = await session.scalar(
                    select(func.count(SourceDocumentRecord.source_document_pk))
                    .join(
                        SourceState,
                        (SourceState.workspace_id == SourceDocumentRecord.workspace_id)
                        & (SourceState.source_id == SourceDocumentRecord.source_id)
                        & (
                            SourceState.active_source_generation_id
                            == SourceDocumentRecord.source_generation_id
                        ),
                    )
                    .join(
                        SourceGeneration,
                        SourceGeneration.source_generation_id
                        == SourceDocumentRecord.source_generation_id,
                    )
                    .where(*active_source_filter)
                )
                unified_chunks = await session.scalar(
                    select(func.count(ChunkRecord.chunk_pk))
                    .join(
                        SourceState,
                        (SourceState.workspace_id == ChunkRecord.workspace_id)
                        & (SourceState.source_id == ChunkRecord.document_id)
                        & (
                            SourceState.active_source_generation_id
                            == ChunkRecord.source_generation_id
                        ),
                    )
                    .join(
                        SourceGeneration,
                        SourceGeneration.source_generation_id == ChunkRecord.source_generation_id,
                    )
                    .where(
                        *active_source_filter,
                        ChunkRecord.source_generation_id.is_not(None),
                    )
                )
                migration_source_ids = tuple(
                    dict.fromkeys(item.source_id for item in items if item.source_id is not None)
                )
                failed_generation_count = 0
                if migration_source_ids:
                    failed_generation = aliased(SourceGeneration)
                    later_commit = aliased(SourceGeneration)
                    resolved_by_later_commit = (
                        select(later_commit.source_generation_id)
                        .where(
                            later_commit.workspace_id == failed_generation.workspace_id,
                            later_commit.source_id == failed_generation.source_id,
                            later_commit.state == "COMMITTED",
                            later_commit.created_at > failed_generation.created_at,
                        )
                        .exists()
                    )
                    failed_generation_count = int(
                        await session.scalar(
                            select(func.count(failed_generation.source_generation_id)).where(
                                failed_generation.workspace_id == self.workspace_id,
                                failed_generation.source_id.in_(migration_source_ids),
                                failed_generation.state == "FAILED",
                                ~resolved_by_later_commit,
                            )
                        )
                        or 0
                    )
                source_statuses = tuple(
                    MigrationSourceStatus(
                        item.source_id,
                        item.document_id,
                        item.state,
                        item.error_code,
                    )
                    for item in items
                )
                failed_sources = tuple(
                    item.source_id or item.document_id for item in items if item.state == "FAILED"
                )
                all_items_committed = all(item.state == "SUCCEEDED" for item in items)
                legacy_count = int(legacy_count or 0)
                legacy_chunks = int(legacy_chunks or 0)
                unified_count = int(unified_count or 0)
                unified_documents = int(unified_documents or 0)
                unified_chunks = int(unified_chunks or 0)
                counts_match = (
                    legacy_count == unified_count
                    and legacy_count == unified_documents
                    and legacy_chunks == unified_chunks
                )
                no_failed_generations = int(failed_generation_count or 0) == 0
                ready = (
                    all_items_committed
                    and counts_match
                    and golden_parity_passed
                    and no_failed_generations
                )
                return UnifiedCutoverStatus(
                    job_id=job_id,
                    total_sources=len(items),
                    committed_sources=sum(item.state == "SUCCEEDED" for item in items),
                    failed_sources=failed_sources,
                    sources=source_statuses,
                    legacy_source_count=legacy_count,
                    unified_source_count=unified_count,
                    legacy_document_count=legacy_count,
                    unified_document_count=unified_documents,
                    legacy_chunk_count=legacy_chunks,
                    unified_chunk_count=unified_chunks,
                    all_items_committed=all_items_committed,
                    counts_match=counts_match,
                    golden_parity_passed=golden_parity_passed,
                    no_failed_generations=no_failed_generations,
                    ready=ready,
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError(
                "SQL could not evaluate unified cutover state."
            ) from error

    async def claim_reindex_items(
        self,
        *,
        worker_id: str,
        limit: int,
        max_retries: int = 3,
        stale_after: timedelta = timedelta(minutes=2),
    ) -> tuple[ReindexItemClaim, ...]:
        """CAS-claim resumable items and invalidate claims abandoned by crashed workers."""
        if not worker_id or limit < 1 or max_retries < 1 or stale_after <= timedelta(0):
            raise ValueError("Reindex claim settings are invalid.")
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                await session.execute(
                    update(ReindexJobItem)
                    .where(
                        ReindexJobItem.state == "RUNNING",
                        ReindexJobItem.updated_at <= now - stale_after,
                        ReindexJobItem.job_id.in_(
                            select(ReindexJob.job_id).where(
                                ReindexJob.workspace_id == self.workspace_id
                            )
                        ),
                    )
                    .values(
                        state="PENDING",
                        error_code="worker_interrupted",
                        claim_token=None,
                        claimed_by=None,
                        updated_at=now,
                    )
                )
                candidates = (
                    (
                        await session.execute(
                            select(ReindexJobItem)
                            .join(ReindexJob, ReindexJob.job_id == ReindexJobItem.job_id)
                            .where(
                                ReindexJob.workspace_id == self.workspace_id,
                                ReindexJob.state.in_(("PENDING", "RUNNING")),
                                or_(
                                    ReindexJobItem.state == "PENDING",
                                    (
                                        (ReindexJobItem.state == "FAILED")
                                        & (ReindexJobItem.retry_count < max_retries)
                                    ),
                                ),
                            )
                            .order_by(ReindexJob.created_at, ReindexJobItem.updated_at)
                            .limit(limit * 2)
                        )
                    )
                    .scalars()
                    .all()
                )
                claims: list[ReindexItemClaim] = []
                for item in candidates:
                    if len(claims) >= limit:
                        break
                    previous_state = item.state
                    claim_token = uuid4().hex
                    result = await session.execute(
                        update(ReindexJobItem)
                        .where(
                            ReindexJobItem.item_id == item.item_id,
                            ReindexJobItem.state == previous_state,
                        )
                        .values(
                            state="RUNNING",
                            error_code=None,
                            claim_token=claim_token,
                            claimed_by=worker_id[:255],
                            updated_at=now,
                        )
                    )
                    if _rowcount(result) != 1:
                        continue
                    await session.execute(
                        update(ReindexJob)
                        .where(
                            ReindexJob.job_id == item.job_id,
                            ReindexJob.workspace_id == self.workspace_id,
                            ReindexJob.state.in_(("PENDING", "RUNNING")),
                        )
                        .values(state="RUNNING", updated_at=now, finished_at=None)
                    )
                    claims.append(
                        ReindexItemClaim(
                            item_id=item.item_id,
                            job_id=item.job_id,
                            document_id=item.document_id,
                            source_id=item.source_id,
                            retry_count=item.retry_count,
                            claim_token=claim_token,
                            claimed_at=now,
                        )
                    )
                return tuple(claims)
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not claim reindex work.") from error

    async def renew_reindex_item_claim(self, claim: ReindexItemClaim) -> ReindexItemClaim:
        """Renew one live claim without changing its portable fencing token."""
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    update(ReindexJobItem)
                    .where(
                        ReindexJobItem.item_id == claim.item_id,
                        ReindexJobItem.job_id == claim.job_id,
                        ReindexJobItem.state == "RUNNING",
                        ReindexJobItem.claim_token == claim.claim_token,
                    )
                    .values(updated_at=now)
                )
                if _rowcount(result) != 1:
                    raise StaleFencingTokenError("The reindex item claim is stale.")
            return ReindexItemClaim(
                item_id=claim.item_id,
                job_id=claim.job_id,
                document_id=claim.document_id,
                source_id=claim.source_id,
                retry_count=claim.retry_count,
                claim_token=claim.claim_token,
                claimed_at=now,
            )
        except StaleFencingTokenError:
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not renew reindex work.") from error

    async def mark_reindex_item_succeeded(
        self, claim: ReindexItemClaim, *, max_retries: int = 3
    ) -> None:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    update(ReindexJobItem)
                    .where(
                        ReindexJobItem.item_id == claim.item_id,
                        ReindexJobItem.job_id == claim.job_id,
                        ReindexJobItem.state == "RUNNING",
                        ReindexJobItem.claim_token == claim.claim_token,
                    )
                    .values(
                        state="SUCCEEDED",
                        error_code=None,
                        claim_token=None,
                        claimed_by=None,
                        updated_at=now,
                    )
                )
                if _rowcount(result) != 1:
                    raise StaleFencingTokenError("The reindex item claim is stale.")
                await self._refresh_reindex_job(session, claim.job_id, now, max_retries)
        except StaleFencingTokenError:
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not complete reindex work.") from error

    async def mark_reindex_item_failed(
        self,
        claim: ReindexItemClaim,
        *,
        error_code: str,
        max_retries: int = 3,
    ) -> None:
        if not error_code:
            raise ValueError("Reindex failure code must not be blank.")
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    update(ReindexJobItem)
                    .where(
                        ReindexJobItem.item_id == claim.item_id,
                        ReindexJobItem.job_id == claim.job_id,
                        ReindexJobItem.state == "RUNNING",
                        ReindexJobItem.claim_token == claim.claim_token,
                    )
                    .values(
                        state="FAILED",
                        retry_count=claim.retry_count + 1,
                        error_code=error_code[:128],
                        claim_token=None,
                        claimed_by=None,
                        updated_at=now,
                    )
                )
                if _rowcount(result) != 1:
                    raise StaleFencingTokenError("The reindex item claim is stale.")
                await self._refresh_reindex_job(session, claim.job_id, now, max_retries)
        except StaleFencingTokenError:
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not record reindex failure.") from error

    async def heartbeat_worker(
        self,
        *,
        worker_id: str,
        worker_kind: str,
        status: str,
        error_code: str | None = None,
        successful: bool = False,
    ) -> None:
        if not worker_id or not worker_kind or not status:
            raise ValueError("Worker heartbeat identity and status must not be blank.")
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                row = await session.get(WorkerStatus, worker_id)
                if row is None:
                    session.add(
                        WorkerStatus(
                            worker_id=worker_id,
                            workspace_id=self.workspace_id,
                            worker_kind=worker_kind[:64],
                            last_heartbeat_at=now,
                            last_success_at=now if successful else None,
                            status=status[:32],
                            error_code=error_code[:128] if error_code else None,
                        )
                    )
                else:
                    row.workspace_id = self.workspace_id
                    row.worker_kind = worker_kind[:64]
                    row.last_heartbeat_at = now
                    if successful:
                        row.last_success_at = now
                    row.status = status[:32]
                    row.error_code = error_code[:128] if error_code else None
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not record the worker heartbeat.") from error

    async def get_worker_status(self, worker_kind: str) -> WorkerStatusSnapshot | None:
        try:
            async with self._sessions() as session:
                row = await session.scalar(
                    select(WorkerStatus)
                    .where(
                        WorkerStatus.workspace_id == self.workspace_id,
                        WorkerStatus.worker_kind == worker_kind,
                    )
                    .order_by(WorkerStatus.last_heartbeat_at.desc())
                    .limit(1)
                )
                if row is None:
                    return None
                return WorkerStatusSnapshot(
                    worker_id=row.worker_id,
                    worker_kind=row.worker_kind,
                    last_heartbeat_at=_utc(row.last_heartbeat_at),
                    last_success_at=_utc(row.last_success_at) if row.last_success_at else None,
                    status=row.status,
                    error_code=row.error_code,
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not read worker status.") from error

    async def recovery_backlog(
        self, *, reindex_stale_after: timedelta = timedelta(minutes=2)
    ) -> int:
        """Count abandoned graph generations and stale reindex claims without mutating them."""
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions() as session:
                generation_count = await session.scalar(
                    select(func.count())
                    .select_from(DocumentGeneration)
                    .outerjoin(
                        DocumentLease,
                        (DocumentLease.workspace_id == DocumentGeneration.workspace_id)
                        & (DocumentLease.document_id == DocumentGeneration.document_id),
                    )
                    .where(
                        DocumentGeneration.workspace_id == self.workspace_id,
                        DocumentGeneration.state.in_(("PREPARING", "VECTOR_WRITTEN")),
                        or_(
                            DocumentLease.lease_id.is_(None),
                            DocumentLease.expires_at <= now,
                        ),
                    )
                )
                source_generation_count = await session.scalar(
                    select(func.count())
                    .select_from(SourceGeneration)
                    .outerjoin(
                        SourceLease,
                        (SourceLease.workspace_id == SourceGeneration.workspace_id)
                        & (SourceLease.source_id == SourceGeneration.source_id),
                    )
                    .where(
                        SourceGeneration.workspace_id == self.workspace_id,
                        SourceGeneration.state.in_(("PREPARING", "VECTOR_WRITTEN")),
                        or_(
                            SourceLease.lease_id.is_(None),
                            SourceLease.expires_at <= now,
                            SourceLease.fencing_token != SourceGeneration.fencing_token,
                        ),
                    )
                )
                reindex_count = await session.scalar(
                    select(func.count())
                    .select_from(ReindexJobItem)
                    .join(ReindexJob, ReindexJob.job_id == ReindexJobItem.job_id)
                    .where(
                        ReindexJob.workspace_id == self.workspace_id,
                        ReindexJobItem.state == "RUNNING",
                        ReindexJobItem.updated_at <= now - reindex_stale_after,
                    )
                )
                return (
                    int(generation_count or 0)
                    + int(source_generation_count or 0)
                    + int(reindex_count or 0)
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not inspect the recovery backlog.") from error

    @staticmethod
    async def _refresh_reindex_job(
        session: AsyncSession,
        job_id: str,
        now: datetime,
        max_retries: int,
    ) -> None:
        items = (
            (await session.execute(select(ReindexJobItem).where(ReindexJobItem.job_id == job_id)))
            .scalars()
            .all()
        )
        if items and all(item.state == "SUCCEEDED" for item in items):
            state, finished_at = "COMPLETED", now
        elif items and all(
            item.state == "SUCCEEDED"
            or (item.state == "FAILED" and item.retry_count >= max_retries)
            for item in items
        ):
            state, finished_at = "PARTIAL_FAILED", now
        else:
            state, finished_at = "RUNNING", None
        await session.execute(
            update(ReindexJob)
            .where(ReindexJob.job_id == job_id)
            .values(state=state, updated_at=now, finished_at=finished_at)
        )

    async def acquire_gc_lease(
        self,
        *,
        owner_id: str,
        ttl: timedelta = timedelta(minutes=2),
    ) -> GcLeaseGrant:
        if not owner_id or ttl <= timedelta(0):
            raise ValueError("GC lease owner and TTL must be valid.")
        now = datetime.now(timezone.utc)
        expires_at = now + ttl
        lease_name = f"graph-gc:{self.workspace_id}"
        try:
            async with self._sessions.begin() as session:
                row = await session.scalar(
                    select(GcLease)
                    .where(
                        GcLease.lease_name == lease_name,
                        GcLease.workspace_id == self.workspace_id,
                    )
                    .with_for_update()
                )
                if row is not None and _utc(row.expires_at) > now and row.owner_id != owner_id:
                    raise GcLeaseConflictError("The workspace GC lease is owned by another worker.")
                fencing_token = 1 if row is None else row.fencing_token + 1
                if row is None:
                    session.add(
                        GcLease(
                            lease_name=lease_name,
                            workspace_id=self.workspace_id,
                            owner_id=owner_id,
                            fencing_token=fencing_token,
                            expires_at=expires_at,
                            renewed_at=now,
                        )
                    )
                else:
                    row.owner_id = owner_id
                    row.fencing_token = fencing_token
                    row.expires_at = expires_at
                    row.renewed_at = now
            return GcLeaseGrant(lease_name, owner_id, fencing_token, expires_at)
        except GcLeaseConflictError:
            raise
        except IntegrityError as error:
            raise GcLeaseConflictError("The workspace GC lease changed concurrently.") from error
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not acquire the GC lease.") from error

    async def release_gc_lease(self, grant: GcLeaseGrant) -> bool:
        try:
            async with self._sessions.begin() as session:
                result = await session.execute(
                    delete(GcLease).where(
                        GcLease.lease_name == grant.lease_name,
                        GcLease.workspace_id == self.workspace_id,
                        GcLease.owner_id == grant.owner_id,
                        GcLease.fencing_token == grant.fencing_token,
                    )
                )
                return bool(_rowcount(result))
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not release the GC lease.") from error

    async def claim_gc_jobs(
        self,
        *,
        grant: GcLeaseGrant,
        limit: int = 25,
        retention_versions: int = 2,
    ) -> tuple[GcJobClaim, ...]:
        if limit < 1 or retention_versions < 2:
            raise ValueError("GC limits must be positive and retain at least two versions.")
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                await self._assert_gc_lease(session, grant, now)
                await session.execute(
                    update(GcJob)
                    .where(
                        GcJob.workspace_id == self.workspace_id,
                        GcJob.state == "GC_RUNNING",
                        GcJob.updated_at <= now - timedelta(minutes=2),
                    )
                    .values(state="GC_PENDING", next_retry_at=None, updated_at=now)
                )
                candidates = (
                    (
                        await session.execute(
                            select(GcJob)
                            .where(
                                GcJob.workspace_id == self.workspace_id,
                                GcJob.state.in_(("GC_PENDING", "GC_FAILED")),
                            )
                            .order_by(GcJob.created_at.desc())
                        )
                    )
                    .scalars()
                    .all()
                )
                grouped: dict[tuple[str, str], list[GcJob]] = {}
                for job in candidates:
                    grouped.setdefault((job.vector_kind, job.logical_id), []).append(job)
                active_pointers: dict[tuple[str, str], VectorPointer | None] = {}
                for key in grouped:
                    active_pointers[key] = await session.scalar(
                        select(VectorPointer).where(
                            VectorPointer.workspace_id == self.workspace_id,
                            VectorPointer.vector_kind == key[0],
                            VectorPointer.logical_id == key[1],
                        )
                    )
                for key, jobs in grouped.items():
                    # Failed or unpublished vectors opt out of rollback retention at creation.
                    protected_jobs = [job for job in jobs if job.rollback_protected]
                    keep_old = retention_versions - (1 if active_pointers[key] else 0)
                    for index, job in enumerate(protected_jobs):
                        job.rollback_protected = index < keep_old
                claims: list[GcJobClaim] = []
                for job in sorted(candidates, key=lambda item: item.created_at):
                    if (
                        len(claims) >= limit
                        or job.rollback_protected
                        or _utc(job.eligible_at) > now
                        or (job.next_retry_at is not None and _utc(job.next_retry_at) > now)
                    ):
                        continue
                    pointer = active_pointers[(job.vector_kind, job.logical_id)]
                    if pointer is not None and pointer.physical_id == job.physical_id:
                        job.state = "GC_SKIPPED"
                        job.updated_at = now
                        continue
                    job.state = "GC_RUNNING"
                    job.updated_at = now
                    claims.append(
                        GcJobClaim(
                            job.job_id,
                            job.workspace_id,
                            cast(VectorKind, job.vector_kind),
                            job.logical_id,
                            job.physical_id,
                            job.retry_count,
                        )
                    )
                return tuple(claims)
        except (GcLeaseConflictError, StaleFencingTokenError):
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not claim GC jobs.") from error

    async def gc_job_ready_for_delete(self, *, grant: GcLeaseGrant, job_id: str) -> bool:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                await self._assert_gc_lease(session, grant, now)
                job = await session.scalar(
                    select(GcJob)
                    .where(
                        GcJob.workspace_id == self.workspace_id,
                        GcJob.job_id == job_id,
                        GcJob.state == "GC_RUNNING",
                    )
                    .with_for_update()
                )
                if job is None or job.rollback_protected:
                    return False
                pointer = await session.scalar(
                    select(VectorPointer).where(
                        VectorPointer.workspace_id == self.workspace_id,
                        VectorPointer.vector_kind == job.vector_kind,
                        VectorPointer.logical_id == job.logical_id,
                    )
                )
                return pointer is None or pointer.physical_id != job.physical_id
        except (GcLeaseConflictError, StaleFencingTokenError):
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not recheck the GC job.") from error

    async def mark_gc_job_succeeded(self, *, grant: GcLeaseGrant, job_id: str) -> None:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                await self._assert_gc_lease(session, grant, now)
                result = await session.execute(
                    update(GcJob)
                    .where(
                        GcJob.workspace_id == self.workspace_id,
                        GcJob.job_id == job_id,
                        GcJob.state == "GC_RUNNING",
                    )
                    .values(
                        state="GC_COMPLETE", error_code=None, next_retry_at=None, updated_at=now
                    )
                )
                if _rowcount(result) != 1:
                    raise StaleFencingTokenError("The GC job is no longer owned by this worker.")
        except (StaleFencingTokenError, GcLeaseConflictError):
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not complete the GC job.") from error

    async def mark_gc_job_failed(
        self, *, grant: GcLeaseGrant, job_id: str, error_code: str
    ) -> None:
        now = datetime.now(timezone.utc)
        try:
            async with self._sessions.begin() as session:
                await self._assert_gc_lease(session, grant, now)
                job = await session.scalar(
                    select(GcJob).where(
                        GcJob.workspace_id == self.workspace_id,
                        GcJob.job_id == job_id,
                        GcJob.state == "GC_RUNNING",
                    )
                )
                if job is None:
                    raise StaleFencingTokenError("The GC job is no longer owned by this worker.")
                job.retry_count += 1
                delay_seconds = min(3600, 2 ** min(job.retry_count, 10))
                job.state = "GC_FAILED"
                job.error_code = error_code[:128]
                job.next_retry_at = now + timedelta(seconds=delay_seconds)
                job.updated_at = now
        except (StaleFencingTokenError, GcLeaseConflictError):
            raise
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not record the GC failure.") from error

    async def get_active_chunks(self, chunk_ids: Sequence[str]) -> Sequence[AuthoritativeChunk]:
        if not chunk_ids:
            return ()
        try:
            async with self._sessions() as session:
                statement = select(ChunkRecord).where(ChunkRecord.chunk_id.in_(tuple(chunk_ids)))
                legacy_statement, source_statement = _active_chunk_owner_statements(
                    statement,
                    workspace_id=self.workspace_id,
                )
                legacy_rows = tuple(await session.scalars(legacy_statement))
                source_rows = tuple(await session.scalars(source_statement))
                rows_by_pk = {row.chunk_pk: row for row in (*legacy_rows, *source_rows)}
                rows = sorted(
                    rows_by_pk.values(),
                    key=lambda row: (
                        row.logical_document_id or row.document_id,
                        row.chunk_index,
                    ),
                )
                return tuple(
                    AuthoritativeChunk(
                        row.logical_document_id or row.document_id,
                        row.chunk_id,
                        row.chunk_index,
                        row.text,
                        row.source_path,
                        row.token_count,
                        tuple(cast(list[str], json.loads(row.heading_path))),
                        row.start_offset,
                        row.end_offset,
                        (
                            _deserialize_source_spans(row.source_spans)
                            if row.source_spans is not None
                            else ()
                        ),
                    )
                    for row in rows
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError(
                "SQL could not load active authoritative chunks."
            ) from error

    async def list_active_chunks(self) -> Sequence[tuple[str, str]]:
        """Return ``(chunk_id, text)`` for every active chunk in this workspace.

        The BM25 sparse backend scores raw chunk text and never touches the
        learned-sparse vector index. SQL remains authoritative; this method
        never mutates generations, evidence, pointers, or vector records.
        """
        try:
            async with self._sessions() as session:
                statement = select(ChunkRecord.chunk_id, ChunkRecord.text)
                legacy_statement, source_statement = _active_chunk_owner_statements(
                    statement,
                    workspace_id=self.workspace_id,
                )
                legacy_rows = (await session.execute(legacy_statement)).all()
                source_rows = (await session.execute(source_statement)).all()
                seen: dict[str, str] = {}
                for row in (*legacy_rows, *source_rows):
                    seen.setdefault(row.chunk_id, row.text)
                return tuple(seen.items())
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError(
                "SQL could not load active chunk texts for BM25."
            ) from error

    async def document_graph_ids(self, document_id: str) -> tuple[set[str], set[str]]:
        """Return logical graph IDs contributed by the document's active generation."""
        try:
            async with self._sessions() as session:
                entity_ids = await session.scalars(
                    select(EntityRecord.entity_id)
                    .join(
                        EntityChunkEvidence,
                        EntityChunkEvidence.entity_pk == EntityRecord.entity_pk,
                    )
                    .join(ChunkRecord, ChunkRecord.chunk_pk == EntityChunkEvidence.chunk_pk)
                    .join(
                        DocumentState,
                        (DocumentState.document_id == ChunkRecord.document_id)
                        & (DocumentState.active_generation_id == ChunkRecord.generation_id),
                    )
                    .where(
                        EntityRecord.workspace_id == self.workspace_id,
                        ChunkRecord.document_id == document_id,
                        DocumentState.workspace_id == self.workspace_id,
                    )
                )
                relation_ids = await session.scalars(
                    select(RelationRecord.relation_id)
                    .join(
                        RelationChunkEvidence,
                        RelationChunkEvidence.relation_pk == RelationRecord.relation_pk,
                    )
                    .join(ChunkRecord, ChunkRecord.chunk_pk == RelationChunkEvidence.chunk_pk)
                    .join(
                        DocumentState,
                        (DocumentState.document_id == ChunkRecord.document_id)
                        & (DocumentState.active_generation_id == ChunkRecord.generation_id),
                    )
                    .where(
                        RelationRecord.workspace_id == self.workspace_id,
                        ChunkRecord.document_id == document_id,
                        DocumentState.workspace_id == self.workspace_id,
                    )
                )
                return set(entity_ids), set(relation_ids)
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not resolve document graph IDs.") from error

    async def document_chunk_ids(self, document_id: str) -> set[str]:
        """Return chunk vector IDs from the document's active generation."""
        try:
            async with self._sessions() as session:
                rows = await session.scalars(
                    select(ChunkRecord.chunk_id)
                    .join(
                        DocumentState,
                        (DocumentState.document_id == ChunkRecord.document_id)
                        & (DocumentState.active_generation_id == ChunkRecord.generation_id),
                    )
                    .where(
                        ChunkRecord.workspace_id == self.workspace_id,
                        ChunkRecord.document_id == document_id,
                        DocumentState.workspace_id == self.workspace_id,
                        DocumentState.status == "indexed",
                    )
                )
                return set(rows)
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not resolve document chunk IDs.") from error

    async def source_owned_graph_ids(self, source_id: str) -> tuple[set[str], set[str]]:
        """Return graph IDs evidenced by or pointer-owned by the active source generation."""
        try:
            async with self._sessions() as session:
                entity_ids = await session.scalars(
                    select(EntityRecord.entity_id)
                    .join(
                        EntityChunkEvidence,
                        EntityChunkEvidence.entity_pk == EntityRecord.entity_pk,
                    )
                    .join(ChunkRecord, ChunkRecord.chunk_pk == EntityChunkEvidence.chunk_pk)
                    .join(
                        SourceState,
                        (SourceState.source_id == ChunkRecord.document_id)
                        & (SourceState.workspace_id == ChunkRecord.workspace_id)
                        & (
                            SourceState.active_source_generation_id
                            == ChunkRecord.source_generation_id
                        ),
                    )
                    .where(
                        ChunkRecord.workspace_id == self.workspace_id,
                        ChunkRecord.document_id == source_id,
                        SourceState.status == "indexed",
                    )
                )
                relation_ids = await session.scalars(
                    select(RelationRecord.relation_id)
                    .join(
                        RelationChunkEvidence,
                        RelationChunkEvidence.relation_pk == RelationRecord.relation_pk,
                    )
                    .join(ChunkRecord, ChunkRecord.chunk_pk == RelationChunkEvidence.chunk_pk)
                    .join(
                        SourceState,
                        (SourceState.source_id == ChunkRecord.document_id)
                        & (SourceState.workspace_id == ChunkRecord.workspace_id)
                        & (
                            SourceState.active_source_generation_id
                            == ChunkRecord.source_generation_id
                        ),
                    )
                    .where(
                        ChunkRecord.workspace_id == self.workspace_id,
                        ChunkRecord.document_id == source_id,
                        SourceState.status == "indexed",
                    )
                )
                owned_pointers = await session.execute(
                    select(VectorPointer.vector_kind, VectorPointer.logical_id)
                    .join(
                        SourceState,
                        (SourceState.workspace_id == VectorPointer.workspace_id)
                        & (
                            SourceState.active_source_generation_id
                            == VectorPointer.source_generation_id
                        ),
                    )
                    .where(
                        SourceState.workspace_id == self.workspace_id,
                        SourceState.source_id == source_id,
                        VectorPointer.vector_kind.in_(("entity", "relation")),
                    )
                )
                entity_set = set(entity_ids)
                relation_set = set(relation_ids)
                for kind, logical_id in owned_pointers:
                    if kind == "entity":
                        entity_set.add(logical_id)
                    else:
                        relation_set.add(logical_id)
                return entity_set, relation_set
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not resolve source graph IDs.") from error

    async def source_owned_chunk_ids(self, source_id: str) -> set[str]:
        """Return Chunk IDs from the source's active source generation."""
        try:
            async with self._sessions() as session:
                rows = await session.scalars(
                    select(ChunkRecord.chunk_id)
                    .join(
                        SourceState,
                        (SourceState.source_id == ChunkRecord.document_id)
                        & (SourceState.workspace_id == ChunkRecord.workspace_id)
                        & (
                            SourceState.active_source_generation_id
                            == ChunkRecord.source_generation_id
                        ),
                    )
                    .where(
                        ChunkRecord.workspace_id == self.workspace_id,
                        ChunkRecord.document_id == source_id,
                        SourceState.status == "indexed",
                    )
                )
                return set(rows)
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not resolve source Chunk IDs.") from error

    async def graph_pointer_baseline(
        self,
        *,
        entity_ids: Sequence[str],
        relation_ids: Sequence[str],
    ) -> tuple[GraphPointerBaseline, ...]:
        """Snapshot shared graph pointers before reading evidence for aggregation."""
        requested = (
            *(("entity", logical_id) for logical_id in sorted(set(entity_ids))),
            *(("relation", logical_id) for logical_id in sorted(set(relation_ids))),
        )
        if not requested:
            return ()
        try:
            async with self._sessions() as session:
                rows: dict[tuple[str, str], VectorPointer] = {}
                for kind, logical_ids in (
                    ("entity", tuple(key[1] for key in requested if key[0] == "entity")),
                    ("relation", tuple(key[1] for key in requested if key[0] == "relation")),
                ):
                    if not logical_ids:
                        continue
                    for row in await session.scalars(
                        select(VectorPointer).where(
                            VectorPointer.workspace_id == self.workspace_id,
                            VectorPointer.vector_kind == kind,
                            VectorPointer.logical_id.in_(logical_ids),
                        )
                    ):
                        rows[(kind, row.logical_id)] = row
                return tuple(
                    GraphPointerBaseline(
                        kind=cast(Literal["entity", "relation"], kind),
                        logical_id=logical_id,
                        physical_id=rows[(kind, logical_id)].physical_id
                        if (kind, logical_id) in rows
                        else None,
                        aggregate_revision=rows[(kind, logical_id)].aggregate_revision
                        if (kind, logical_id) in rows
                        else None,
                        generation_id=rows[(kind, logical_id)].generation_id
                        if (kind, logical_id) in rows
                        else None,
                        source_generation_id=rows[(kind, logical_id)].source_generation_id
                        if (kind, logical_id) in rows
                        else None,
                    )
                    for kind, logical_id in requested
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not snapshot graph pointers.") from error

    async def active_entity_evidence(
        self, *, logical_ids: Sequence[str], excluding_document_id: str
    ) -> tuple[EntityEvidence, ...]:
        if not logical_ids:
            return ()
        try:
            async with self._sessions() as session:
                statement = (
                    select(
                        EntityRecord.display_name,
                        EntityChunkEvidence.entity_type,
                        EntityChunkEvidence.description,
                        EntityChunkEvidence.evidence_text,
                        ChunkRecord.chunk_id,
                    )
                    .join(
                        EntityChunkEvidence,
                        EntityChunkEvidence.entity_pk == EntityRecord.entity_pk,
                    )
                    .join(ChunkRecord, ChunkRecord.chunk_pk == EntityChunkEvidence.chunk_pk)
                    .where(
                        EntityRecord.workspace_id == self.workspace_id,
                        EntityRecord.entity_id.in_(tuple(logical_ids)),
                        ChunkRecord.document_id != excluding_document_id,
                    )
                )
                legacy_statement, source_statement = _active_chunk_owner_statements(
                    statement,
                    workspace_id=self.workspace_id,
                )
                legacy_rows = tuple(await session.execute(legacy_statement))
                source_rows = tuple(await session.execute(source_statement))
                return tuple(
                    EntityEvidence(chunk_id, name, entity_type, description, evidence_text)
                    for name, entity_type, description, evidence_text, chunk_id in (
                        *legacy_rows,
                        *source_rows,
                    )
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not load active entity evidence.") from error

    async def active_relation_evidence(
        self, *, logical_ids: Sequence[str], excluding_document_id: str
    ) -> tuple[RelationEvidence, ...]:
        if not logical_ids:
            return ()
        try:
            async with self._sessions() as session:
                statement = (
                    select(
                        RelationRecord.canonical_source,
                        RelationRecord.canonical_target,
                        RelationChunkEvidence.description,
                        RelationChunkEvidence.keywords,
                        RelationChunkEvidence.evidence_text,
                        ChunkRecord.chunk_id,
                    )
                    .join(
                        RelationChunkEvidence,
                        RelationChunkEvidence.relation_pk == RelationRecord.relation_pk,
                    )
                    .join(ChunkRecord, ChunkRecord.chunk_pk == RelationChunkEvidence.chunk_pk)
                    .where(
                        RelationRecord.workspace_id == self.workspace_id,
                        RelationRecord.relation_id.in_(tuple(logical_ids)),
                        ChunkRecord.document_id != excluding_document_id,
                    )
                )
                legacy_statement, source_statement = _active_chunk_owner_statements(
                    statement,
                    workspace_id=self.workspace_id,
                )
                legacy_rows = tuple(await session.execute(legacy_statement))
                source_rows = tuple(await session.execute(source_statement))
                return tuple(
                    RelationEvidence(
                        chunk_id,
                        source,
                        target,
                        description,
                        tuple(keyword for keyword in keywords.split(",") if keyword),
                        1,
                        evidence_text,
                    )
                    for source, target, description, keywords, evidence_text, chunk_id in (
                        *legacy_rows,
                        *source_rows,
                    )
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not load active relation evidence.") from error

    async def active_physical_ids(
        self,
        *,
        kind: VectorKind,
        physical_ids: Sequence[str],
        pointer_domain: PointerDomain = "both",
    ) -> set[str]:
        if not physical_ids:
            return set()
        if pointer_domain not in ("legacy", "source", "both"):
            raise ValueError("Pointer domain must be legacy, source, or both.")
        try:
            async with self._sessions() as session:
                pointer_filter = (
                    VectorPointer.workspace_id == self.workspace_id,
                    VectorPointer.vector_kind == kind,
                    VectorPointer.physical_id.in_(tuple(physical_ids)),
                )
                if kind == "chunk":

                    def legacy_chunk_statement() -> Select[Any]:
                        return (
                            select(VectorPointer.physical_id)
                            .join(
                                ChunkRecord,
                                (ChunkRecord.workspace_id == VectorPointer.workspace_id)
                                & (ChunkRecord.chunk_id == VectorPointer.logical_id)
                                & (ChunkRecord.generation_id == VectorPointer.generation_id),
                            )
                            .join(
                                DocumentState,
                                (DocumentState.workspace_id == ChunkRecord.workspace_id)
                                & (DocumentState.document_id == ChunkRecord.document_id)
                                & (DocumentState.active_generation_id == ChunkRecord.generation_id),
                            )
                            .where(
                                *pointer_filter,
                                VectorPointer.generation_id.is_not(None),
                                VectorPointer.source_generation_id.is_(None),
                                DocumentState.status == "indexed",
                            )
                        )

                    def source_chunk_statement() -> Select[Any]:
                        return (
                            select(VectorPointer.physical_id)
                            .join(
                                ChunkRecord,
                                (ChunkRecord.workspace_id == VectorPointer.workspace_id)
                                & (ChunkRecord.chunk_id == VectorPointer.logical_id)
                                & (
                                    ChunkRecord.source_generation_id
                                    == VectorPointer.source_generation_id
                                ),
                            )
                            .join(
                                SourceState,
                                (SourceState.workspace_id == ChunkRecord.workspace_id)
                                & (SourceState.source_id == ChunkRecord.document_id)
                                & (
                                    SourceState.active_source_generation_id
                                    == ChunkRecord.source_generation_id
                                ),
                            )
                            .where(
                                *pointer_filter,
                                VectorPointer.generation_id.is_(None),
                                VectorPointer.source_generation_id.is_not(None),
                                SourceState.status == "indexed",
                            )
                        )

                    if pointer_domain == "legacy":
                        rows = await session.scalars(legacy_chunk_statement())
                    elif pointer_domain == "source":
                        rows = await session.scalars(source_chunk_statement())
                    else:
                        rows = await session.scalars(
                            legacy_chunk_statement().union_all(source_chunk_statement())
                        )
                    return set(rows)

                def legacy_graph_statement() -> Select[Any]:
                    return select(VectorPointer.physical_id).where(
                        *pointer_filter,
                        VectorPointer.generation_id.is_not(None),
                        VectorPointer.source_generation_id.is_(None),
                    )

                def source_graph_statement() -> Select[Any]:
                    return (
                        select(VectorPointer.physical_id)
                        .join(
                            SourceGeneration,
                            (
                                SourceGeneration.source_generation_id
                                == VectorPointer.source_generation_id
                            )
                            & (SourceGeneration.workspace_id == VectorPointer.workspace_id),
                        )
                        .join(
                            SourceState,
                            (SourceState.source_id == SourceGeneration.source_id)
                            & (SourceState.workspace_id == SourceGeneration.workspace_id)
                            & (
                                SourceState.active_source_generation_id
                                == SourceGeneration.source_generation_id
                            ),
                        )
                        .where(
                            *pointer_filter,
                            VectorPointer.generation_id.is_(None),
                            VectorPointer.source_generation_id.is_not(None),
                            SourceState.status.in_(("indexed", "deleted")),
                        )
                    )

                if pointer_domain == "legacy":
                    return set(await session.scalars(legacy_graph_statement()))
                if pointer_domain == "source":
                    return set(await session.scalars(source_graph_statement()))
                legacy_rows = await session.scalars(legacy_graph_statement())
                source_rows = await session.scalars(source_graph_statement())
                return set(legacy_rows) | set(source_rows)
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError(
                "SQL could not validate active vector pointers."
            ) from error

    async def source_chunk_ids(
        self, *, kind: Literal["entity", "relation"], logical_ids: Sequence[str]
    ) -> dict[str, tuple[str, ...]]:
        """Resolve graph hits through evidence attached to currently active generations."""
        if not logical_ids:
            return {}
        try:
            async with self._sessions() as session:
                if kind == "entity":
                    statement = (
                        select(EntityRecord.entity_id, ChunkRecord.chunk_id)
                        .join(
                            EntityChunkEvidence,
                            EntityChunkEvidence.entity_pk == EntityRecord.entity_pk,
                        )
                        .join(
                            ChunkRecord,
                            ChunkRecord.chunk_pk == EntityChunkEvidence.chunk_pk,
                        )
                        .where(
                            EntityRecord.workspace_id == self.workspace_id,
                            EntityRecord.entity_id.in_(tuple(logical_ids)),
                        )
                    )
                else:
                    statement = (
                        select(RelationRecord.relation_id, ChunkRecord.chunk_id)
                        .join(
                            RelationChunkEvidence,
                            RelationChunkEvidence.relation_pk == RelationRecord.relation_pk,
                        )
                        .join(
                            ChunkRecord,
                            ChunkRecord.chunk_pk == RelationChunkEvidence.chunk_pk,
                        )
                        .where(
                            RelationRecord.workspace_id == self.workspace_id,
                            RelationRecord.relation_id.in_(tuple(logical_ids)),
                        )
                    )
                legacy_statement, source_statement = _active_chunk_owner_statements(
                    statement,
                    workspace_id=self.workspace_id,
                )
                legacy_rows = tuple(await session.execute(legacy_statement))
                source_rows = tuple(await session.execute(source_statement))
                collected: dict[str, set[str]] = {}
                for logical_id, chunk_id in (*legacy_rows, *source_rows):
                    collected.setdefault(logical_id, set()).add(chunk_id)
                return {
                    logical_id: tuple(sorted(chunk_ids))
                    for logical_id, chunk_ids in collected.items()
                }
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not resolve graph source chunks.") from error

    async def graph_neighborhood(
        self,
        *,
        entity_ids: Sequence[str] = (),
        relation_ids: Sequence[str] = (),
    ) -> GraphNeighborhood:
        """Load evidence-backed seed records and exactly one graph-expansion hop."""
        ordered_entity_ids = tuple(dict.fromkeys(entity_ids))
        ordered_relation_ids = tuple(dict.fromkeys(relation_ids))

        def entity_statements(*criteria: ColumnElement[bool]) -> tuple[Select[Any], Select[Any]]:
            statement = (
                select(EntityRecord)
                .join(
                    EntityChunkEvidence,
                    EntityChunkEvidence.entity_pk == EntityRecord.entity_pk,
                )
                .join(ChunkRecord, ChunkRecord.chunk_pk == EntityChunkEvidence.chunk_pk)
                .where(
                    EntityRecord.workspace_id == self.workspace_id,
                    EntityRecord.tombstoned.is_(False),
                    *criteria,
                )
                .distinct()
            )
            return _active_chunk_owner_statements(
                statement,
                workspace_id=self.workspace_id,
            )

        def relation_statements(
            *criteria: ColumnElement[bool],
        ) -> tuple[Select[Any], Select[Any]]:
            statement = (
                select(RelationRecord)
                .join(
                    RelationChunkEvidence,
                    RelationChunkEvidence.relation_pk == RelationRecord.relation_pk,
                )
                .join(ChunkRecord, ChunkRecord.chunk_pk == RelationChunkEvidence.chunk_pk)
                .where(
                    RelationRecord.workspace_id == self.workspace_id,
                    RelationRecord.tombstoned.is_(False),
                    *criteria,
                )
                .distinct()
            )
            return _active_chunk_owner_statements(
                statement,
                workspace_id=self.workspace_id,
            )

        try:
            async with self._sessions() as session:

                async def load_entities(
                    *criteria: ColumnElement[bool],
                ) -> list[EntityRecord]:
                    rows: dict[str, EntityRecord] = {}
                    for statement in entity_statements(*criteria):
                        for row in await session.scalars(statement):
                            rows[row.entity_id] = row
                    return list(rows.values())

                async def load_relations(
                    *criteria: ColumnElement[bool],
                ) -> list[RelationRecord]:
                    rows: dict[str, RelationRecord] = {}
                    for statement in relation_statements(*criteria):
                        for row in await session.scalars(statement):
                            rows[row.relation_id] = row
                    return list(rows.values())

                seed_entity_rows = (
                    await load_entities(EntityRecord.entity_id.in_(ordered_entity_ids))
                    if ordered_entity_ids
                    else []
                )
                seed_relation_rows = (
                    await load_relations(RelationRecord.relation_id.in_(ordered_relation_ids))
                    if ordered_relation_ids
                    else []
                )

                seed_entities_by_id = {row.entity_id: row for row in seed_entity_rows}
                seed_relations_by_id = {row.relation_id: row for row in seed_relation_rows}
                seed_names = {row.normalized_name for row in seed_entity_rows}
                seed_names.update(
                    endpoint
                    for row in seed_relation_rows
                    for endpoint in (row.canonical_source, row.canonical_target)
                )

                first_relation_rows = (
                    await load_relations(
                        or_(
                            RelationRecord.canonical_source.in_(seed_names),
                            RelationRecord.canonical_target.in_(seed_names),
                        )
                    )
                    if seed_names
                    else []
                )
                endpoint_names = {
                    endpoint
                    for row in first_relation_rows
                    for endpoint in (row.canonical_source, row.canonical_target)
                }
                degree_relation_rows = (
                    await load_relations(
                        or_(
                            RelationRecord.canonical_source.in_(endpoint_names),
                            RelationRecord.canonical_target.in_(endpoint_names),
                        )
                    )
                    if endpoint_names
                    else []
                )
                endpoint_entity_rows = (
                    await load_entities(EntityRecord.normalized_name.in_(endpoint_names))
                    if endpoint_names
                    else []
                )

                degrees: dict[str, int] = {}
                seen_relations: set[str] = set()
                for row in degree_relation_rows:
                    if row.relation_id in seen_relations:
                        continue
                    seen_relations.add(row.relation_id)
                    degrees[row.canonical_source] = degrees.get(row.canonical_source, 0) + 1
                    degrees[row.canonical_target] = degrees.get(row.canonical_target, 0) + 1

                def project_entity(row: EntityRecord) -> ActiveGraphEntity:
                    return ActiveGraphEntity(
                        entity_id=row.entity_id,
                        normalized_name=row.normalized_name,
                        display_name=row.display_name,
                        entity_type=row.entity_type,
                        description=row.description,
                        degree=degrees.get(row.normalized_name, 0),
                    )

                def project_relation(row: RelationRecord) -> ActiveGraphRelation:
                    return ActiveGraphRelation(
                        relation_id=row.relation_id,
                        canonical_source=row.canonical_source,
                        canonical_target=row.canonical_target,
                        keywords=tuple(
                            keyword.strip()
                            for keyword in row.keywords.split(",")
                            if keyword.strip()
                        ),
                        description=row.description,
                        weight=row.weight,
                        endpoint_degree=(
                            degrees.get(row.canonical_source, 0)
                            + degrees.get(row.canonical_target, 0)
                        ),
                    )

                seed_entities = tuple(
                    project_entity(seed_entities_by_id[entity_id])
                    for entity_id in ordered_entity_ids
                    if entity_id in seed_entities_by_id
                )
                seed_relations = tuple(
                    project_relation(seed_relations_by_id[relation_id])
                    for relation_id in ordered_relation_ids
                    if relation_id in seed_relations_by_id
                )
                projected_relations = {
                    row.relation_id: project_relation(row) for row in first_relation_rows
                }
                incident_relations = {
                    entity.entity_id: tuple(
                        sorted(
                            (
                                relation
                                for relation in projected_relations.values()
                                if entity.normalized_name
                                in (relation.canonical_source, relation.canonical_target)
                            ),
                            key=lambda relation: (
                                -relation.endpoint_degree,
                                -relation.weight,
                                relation.relation_id,
                            ),
                        )
                    )
                    for entity in seed_entities
                }
                endpoint_entities_by_name = {
                    row.normalized_name: project_entity(row) for row in endpoint_entity_rows
                }
                endpoint_entities = {
                    relation.relation_id: tuple(
                        endpoint_entities_by_name[name]
                        for name in (relation.canonical_source, relation.canonical_target)
                        if name in endpoint_entities_by_name
                    )
                    for relation in seed_relations
                }
                return GraphNeighborhood(
                    seed_entities=seed_entities,
                    seed_relations=seed_relations,
                    incident_relations=incident_relations,
                    endpoint_entities=endpoint_entities,
                    missing_entity_ids=tuple(
                        entity_id
                        for entity_id in ordered_entity_ids
                        if entity_id not in seed_entities_by_id
                    ),
                    missing_relation_ids=tuple(
                        relation_id
                        for relation_id in ordered_relation_ids
                        if relation_id not in seed_relations_by_id
                    ),
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError(
                "SQL could not load the active graph neighborhood."
            ) from error

    async def _assert_lease(
        self, session: AsyncSession, grant: LeaseGrant, now: datetime
    ) -> DocumentLease:
        row = await session.scalar(
            select(DocumentLease)
            .where(
                DocumentLease.workspace_id == self.workspace_id,
                DocumentLease.document_id == grant.document_id,
            )
            .with_for_update()
        )
        if (
            row is None
            or row.owner_id != grant.owner_id
            or row.fencing_token != grant.fencing_token
            or _utc(row.expires_at) <= now
        ):
            raise StaleFencingTokenError("The document lease is absent, stale, or expired.")
        return row

    async def _assert_gc_lease(
        self, session: AsyncSession, grant: GcLeaseGrant, now: datetime
    ) -> GcLease:
        row = await session.scalar(
            select(GcLease)
            .where(
                GcLease.lease_name == grant.lease_name,
                GcLease.workspace_id == self.workspace_id,
            )
            .with_for_update()
        )
        if (
            row is None
            or row.owner_id != grant.owner_id
            or row.fencing_token != grant.fencing_token
            or _utc(row.expires_at) <= now
        ):
            raise StaleFencingTokenError("The GC lease is absent, stale, or expired.")
        return row

    async def _generation_for_update(
        self, session: AsyncSession, generation: GenerationSnapshot
    ) -> DocumentGeneration:
        row = await session.scalar(
            select(DocumentGeneration)
            .where(
                DocumentGeneration.workspace_id == self.workspace_id,
                DocumentGeneration.generation_id == generation.generation_id,
            )
            .with_for_update()
        )
        if row is None:
            raise GraphMetadataStoreError("The document generation does not exist.")
        if row.fencing_token != generation.fencing_token:
            raise StaleFencingTokenError("The generation fencing token is stale.")
        return row

    async def _publish_pointer(
        self,
        session: AsyncSession,
        *,
        pointer: VectorPointerUpdate,
        generation_id: str,
        now: datetime,
        gc_retention: timedelta,
    ) -> None:
        row = await session.scalar(
            select(VectorPointer)
            .where(
                VectorPointer.workspace_id == self.workspace_id,
                VectorPointer.vector_kind == pointer.kind,
                VectorPointer.logical_id == pointer.logical_id,
            )
            .with_for_update()
        )
        if row is not None and row.physical_id != pointer.physical_id:
            session.add(
                GcJob(
                    job_id=uuid4().hex,
                    workspace_id=self.workspace_id,
                    vector_kind=pointer.kind,
                    logical_id=pointer.logical_id,
                    physical_id=row.physical_id,
                    state="GC_PENDING",
                    retry_count=0,
                    next_retry_at=None,
                    error_code=None,
                    eligible_at=now + gc_retention,
                    rollback_protected=True,
                    created_at=now,
                    updated_at=now,
                )
            )
        if row is None:
            session.add(
                VectorPointer(
                    pointer_id=uuid4().hex,
                    workspace_id=self.workspace_id,
                    vector_kind=pointer.kind,
                    logical_id=pointer.logical_id,
                    physical_id=pointer.physical_id,
                    aggregate_revision=pointer.aggregate_revision,
                    generation_id=generation_id,
                    source_generation_id=None,
                    updated_at=now,
                )
            )
        else:
            row.physical_id = pointer.physical_id
            row.aggregate_revision = pointer.aggregate_revision
            row.generation_id = generation_id
            row.source_generation_id = None
            row.updated_at = now

    async def _claim_graph_pointer_baseline(
        self,
        session: AsyncSession,
        *,
        baseline: Sequence[GraphPointerBaseline],
        now: datetime,
    ) -> None:
        """CAS-claim shared graph pointers before mutating a source publication."""
        for expected in sorted(baseline, key=lambda item: (item.kind, item.logical_id)):
            row = await session.scalar(
                select(VectorPointer)
                .where(
                    VectorPointer.workspace_id == self.workspace_id,
                    VectorPointer.vector_kind == expected.kind,
                    VectorPointer.logical_id == expected.logical_id,
                )
                .with_for_update()
            )
            if row is None:
                if expected.physical_id is not None:
                    raise GraphPublicationConflictError(
                        "A shared graph pointer was removed during aggregation."
                    )
                continue
            actual = (
                row.physical_id,
                row.aggregate_revision,
                row.generation_id,
                row.source_generation_id,
            )
            recorded = (
                expected.physical_id,
                expected.aggregate_revision,
                expected.generation_id,
                expected.source_generation_id,
            )
            if actual != recorded:
                raise GraphPublicationConflictError(
                    "A shared graph pointer changed during aggregation."
                )
            conditions: list[ColumnElement[bool]] = [
                VectorPointer.pointer_id == row.pointer_id,
                VectorPointer.physical_id == expected.physical_id,
                VectorPointer.aggregate_revision == expected.aggregate_revision,
            ]
            conditions.append(
                VectorPointer.generation_id.is_(None)
                if expected.generation_id is None
                else VectorPointer.generation_id == expected.generation_id
            )
            conditions.append(
                VectorPointer.source_generation_id.is_(None)
                if expected.source_generation_id is None
                else VectorPointer.source_generation_id == expected.source_generation_id
            )
            result = await session.execute(
                update(VectorPointer).where(*conditions).values(updated_at=now)
            )
            if _rowcount(result) != 1:
                raise GraphPublicationConflictError(
                    "A shared graph pointer changed before publication claim."
                )

    async def _publish_source_pointer(
        self,
        session: AsyncSession,
        *,
        pointer: VectorPointerUpdate,
        source_generation_id: str,
        now: datetime,
        gc_retention: timedelta,
    ) -> None:
        """Source-domain variant of ``_publish_pointer`` (Q4, grill-me 2026-07-25).

        Structurally identical to ``_publish_pointer`` but writes
        ``VectorPointer.source_generation_id`` and clears ``generation_id``.
        The two other publication helpers
        (``_activate_aggregate_revision`` and ``_tombstone_logical_record``)
        are reused verbatim because they only touch
        ``(workspace, vector_kind, logical_id)`` keys and aggregate revisions,
        never ``generation_id``; source variants of those would be
        byte-for-byte duplicates (Q4).
        """
        row = await session.scalar(
            select(VectorPointer)
            .where(
                VectorPointer.workspace_id == self.workspace_id,
                VectorPointer.vector_kind == pointer.kind,
                VectorPointer.logical_id == pointer.logical_id,
            )
            .with_for_update()
        )
        if row is not None and row.physical_id != pointer.physical_id:
            session.add(
                GcJob(
                    job_id=uuid4().hex,
                    workspace_id=self.workspace_id,
                    vector_kind=pointer.kind,
                    logical_id=pointer.logical_id,
                    physical_id=row.physical_id,
                    state="GC_PENDING",
                    retry_count=0,
                    next_retry_at=None,
                    error_code=None,
                    eligible_at=now + gc_retention,
                    rollback_protected=True,
                    created_at=now,
                    updated_at=now,
                )
            )
        if row is None:
            session.add(
                VectorPointer(
                    pointer_id=uuid4().hex,
                    workspace_id=self.workspace_id,
                    vector_kind=pointer.kind,
                    logical_id=pointer.logical_id,
                    physical_id=pointer.physical_id,
                    aggregate_revision=pointer.aggregate_revision,
                    generation_id=None,
                    source_generation_id=source_generation_id,
                    updated_at=now,
                )
            )
        else:
            row.physical_id = pointer.physical_id
            row.aggregate_revision = pointer.aggregate_revision
            row.generation_id = None
            row.source_generation_id = source_generation_id
            row.updated_at = now

    async def _activate_aggregate_revision(
        self,
        session: AsyncSession,
        *,
        pointer: VectorPointerUpdate,
        now: datetime,
    ) -> None:
        if pointer.kind == "chunk":
            return
        if pointer.kind == "entity":
            entity_pk = stable_hash(f"{self.workspace_id}\0{pointer.logical_id}")
            entity = await session.get(EntityRecord, entity_pk)
            revision = await session.scalar(
                select(EntityRevision).where(
                    EntityRevision.workspace_id == self.workspace_id,
                    EntityRevision.entity_pk == entity_pk,
                    EntityRevision.aggregate_revision == pointer.aggregate_revision,
                    EntityRevision.physical_id == pointer.physical_id,
                )
            )
            if entity is None or revision is None:
                raise GraphMetadataStoreError("The entity revision is unavailable for publication.")
            entity.display_name = revision.display_name
            entity.entity_type = revision.entity_type
            entity.description = revision.description
            entity.aggregate_revision = revision.aggregate_revision
            entity.tombstoned = False
            entity.updated_at = now
            return
        relation_pk = stable_hash(f"{self.workspace_id}\0{pointer.logical_id}")
        relation = await session.get(RelationRecord, relation_pk)
        revision = await session.scalar(
            select(RelationRevision).where(
                RelationRevision.workspace_id == self.workspace_id,
                RelationRevision.relation_pk == relation_pk,
                RelationRevision.aggregate_revision == pointer.aggregate_revision,
                RelationRevision.physical_id == pointer.physical_id,
            )
        )
        if relation is None or revision is None:
            raise GraphMetadataStoreError("The relation revision is unavailable for publication.")
        relation.keywords = revision.keywords
        relation.description = revision.description
        relation.weight = revision.weight
        relation.aggregate_revision = revision.aggregate_revision
        relation.tombstoned = False
        relation.updated_at = now

    async def _tombstone_logical_record(
        self,
        session: AsyncSession,
        *,
        tombstone: VectorTombstone,
        now: datetime,
        gc_retention: timedelta,
    ) -> None:
        pointer = await session.scalar(
            select(VectorPointer)
            .where(
                VectorPointer.workspace_id == self.workspace_id,
                VectorPointer.vector_kind == tombstone.kind,
                VectorPointer.logical_id == tombstone.logical_id,
            )
            .with_for_update()
        )
        if pointer is not None:
            session.add(
                GcJob(
                    job_id=uuid4().hex,
                    workspace_id=self.workspace_id,
                    vector_kind=tombstone.kind,
                    logical_id=tombstone.logical_id,
                    physical_id=pointer.physical_id,
                    state="GC_PENDING",
                    retry_count=0,
                    next_retry_at=None,
                    error_code=None,
                    eligible_at=now + gc_retention,
                    rollback_protected=True,
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.delete(pointer)
        record_pk = stable_hash(f"{self.workspace_id}\0{tombstone.logical_id}")
        if tombstone.kind == "entity":
            entity_record = await session.get(EntityRecord, record_pk)
            if entity_record is not None:
                entity_record.tombstoned = True
                entity_record.updated_at = now
        elif tombstone.kind == "relation":
            relation_record = await session.get(RelationRecord, record_pk)
            if relation_record is not None:
                relation_record.tombstoned = True
                relation_record.updated_at = now
