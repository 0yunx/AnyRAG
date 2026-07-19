"""Async SQLAlchemy repository for fenced graph indexing and active reads."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal, cast
from uuid import uuid4

from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from backend.core.contracts import MarkdownChunk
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
    RelationChunkEvidence,
    RelationRecord,
    RelationRevision,
    VectorPointer,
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


class GraphMetadataStoreError(RuntimeError):
    """Raised when graph metadata cannot be read or committed safely."""


class DocumentLeaseConflictError(GraphMetadataStoreError):
    """Raised when another live worker owns a document lease."""


class GcLeaseConflictError(GraphMetadataStoreError):
    """Raised when another live worker owns the workspace GC lease."""


class StaleFencingTokenError(GraphMetadataStoreError):
    """Raised when a stale worker attempts a generation state mutation."""


class GenerationStateConflictError(GraphMetadataStoreError):
    """Raised when a generation is not in the expected state."""


@dataclass(frozen=True)
class LeaseGrant:
    document_id: str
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
class AuthoritativeChunk:
    document_id: str
    chunk_id: str
    chunk_index: int
    text: str
    source_path: str


@dataclass(frozen=True)
class ActiveDocumentState:
    content_hash: str | None
    chunking_policy_version: str | None
    collection_identity: str | None
    status: str | None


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
class VectorPointerUpdate:
    kind: VectorKind
    logical_id: str
    physical_id: str
    aggregate_revision: int


@dataclass(frozen=True)
class VectorTombstone:
    kind: VectorKind
    logical_id: str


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


def async_database_url(database_url: str) -> str:
    if database_url.startswith("sqlite+aiosqlite:///"):
        return database_url
    if database_url.startswith("sqlite:///"):
        return database_url.replace("sqlite:///", "sqlite+aiosqlite:///", 1)
    return database_url


def build_async_engine(database_url: str) -> AsyncEngine:
    return create_async_engine(async_database_url(database_url), pool_pre_ping=True)


def _rowcount(result: object) -> int:
    value = getattr(result, "rowcount", 0)
    return value if isinstance(value, int) else 0


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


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
                    session.add(Workspace(workspace_id=self.workspace_id, created_at=now))
        except IntegrityError:
            # A concurrent creator won the unique-key race; the workspace now exists.
            return
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not initialize the workspace.") from error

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
                    await session.execute(
                        select(DocumentState)
                        .where(DocumentState.workspace_id == self.workspace_id)
                        .order_by(DocumentState.updated_at.desc())
                    )
                ).scalars().all()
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
        chunks: Sequence[MarkdownChunk],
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
                chunk_rows = (
                    await session.execute(
                        select(ChunkRecord).where(
                            ChunkRecord.workspace_id == self.workspace_id,
                            ChunkRecord.generation_id == generation.generation_id,
                        )
                    )
                ).scalars()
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
                        f"{self.workspace_id}\0{entity_write.entity_id}\0"
                        f"{entity_write.aggregate_revision}"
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
                    relation_pk = stable_hash(
                        f"{self.workspace_id}\0{relation_write.relation_id}"
                    )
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
                    entity_id = entity_logical_id(entity_item.name)
                    entity = entity_rows.get(entity_id)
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
                    relation_id = relation_logical_id(
                        relation_item.source, relation_item.target
                    )
                    relation = relation_rows.get(relation_id)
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
                    await self._activate_aggregate_revision(
                        session, pointer=pointer, now=now
                    )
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
                ).scalars().all()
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
                    await session.execute(
                        select(GcJob)
                        .where(
                            GcJob.workspace_id == self.workspace_id,
                            GcJob.state.in_(("GC_PENDING", "GC_FAILED")),
                        )
                        .order_by(GcJob.created_at.desc())
                    )
                ).scalars().all()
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
                    keep_old = retention_versions - (1 if active_pointers[key] else 0)
                    for index, job in enumerate(jobs):
                        job.rollback_protected = index < keep_old
                claims: list[GcJobClaim] = []
                for job in sorted(candidates, key=lambda item: item.created_at):
                    if (
                        len(claims) >= limit
                        or job.rollback_protected
                        or _utc(job.eligible_at) > now
                        or (
                            job.next_retry_at is not None
                            and _utc(job.next_retry_at) > now
                        )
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

    async def gc_job_ready_for_delete(
        self, *, grant: GcLeaseGrant, job_id: str
    ) -> bool:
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

    async def mark_gc_job_succeeded(
        self, *, grant: GcLeaseGrant, job_id: str
    ) -> None:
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
                    .values(state="GC_COMPLETE", error_code=None, next_retry_at=None, updated_at=now)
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
                rows = (
                    await session.execute(
                        select(ChunkRecord)
                        .join(
                            DocumentState,
                            (DocumentState.document_id == ChunkRecord.document_id)
                            & (DocumentState.active_generation_id == ChunkRecord.generation_id),
                        )
                        .where(
                            ChunkRecord.workspace_id == self.workspace_id,
                            DocumentState.workspace_id == self.workspace_id,
                            DocumentState.status == "indexed",
                            ChunkRecord.chunk_id.in_(tuple(chunk_ids)),
                        )
                        .order_by(ChunkRecord.document_id, ChunkRecord.chunk_index)
                    )
                ).scalars()
                return tuple(
                    AuthoritativeChunk(
                        row.document_id,
                        row.chunk_id,
                        row.chunk_index,
                        row.text,
                        row.source_path,
                    )
                    for row in rows
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not load active authoritative chunks.") from error

    async def document_graph_ids(
        self, document_id: str
    ) -> tuple[set[str], set[str]]:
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

    async def active_entity_evidence(
        self, *, logical_ids: Sequence[str], excluding_document_id: str
    ) -> tuple[EntityEvidence, ...]:
        if not logical_ids:
            return ()
        try:
            async with self._sessions() as session:
                rows = await session.execute(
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
                    .join(
                        DocumentState,
                        (DocumentState.document_id == ChunkRecord.document_id)
                        & (DocumentState.active_generation_id == ChunkRecord.generation_id),
                    )
                    .where(
                        EntityRecord.workspace_id == self.workspace_id,
                        EntityRecord.entity_id.in_(tuple(logical_ids)),
                        ChunkRecord.document_id != excluding_document_id,
                        DocumentState.workspace_id == self.workspace_id,
                        DocumentState.status == "indexed",
                    )
                )
                return tuple(
                    EntityEvidence(
                        chunk_id, name, entity_type, description, evidence_text
                    )
                    for name, entity_type, description, evidence_text, chunk_id in rows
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
                rows = await session.execute(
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
                    .join(
                        DocumentState,
                        (DocumentState.document_id == ChunkRecord.document_id)
                        & (DocumentState.active_generation_id == ChunkRecord.generation_id),
                    )
                    .where(
                        RelationRecord.workspace_id == self.workspace_id,
                        RelationRecord.relation_id.in_(tuple(logical_ids)),
                        ChunkRecord.document_id != excluding_document_id,
                        DocumentState.workspace_id == self.workspace_id,
                        DocumentState.status == "indexed",
                    )
                )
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
                    for source, target, description, keywords, evidence_text, chunk_id in rows
                )
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not load active relation evidence.") from error

    async def active_physical_ids(
        self, *, kind: VectorKind, physical_ids: Sequence[str]
    ) -> set[str]:
        if not physical_ids:
            return set()
        try:
            async with self._sessions() as session:
                statement = select(VectorPointer.physical_id).where(
                    VectorPointer.workspace_id == self.workspace_id,
                    VectorPointer.vector_kind == kind,
                    VectorPointer.physical_id.in_(tuple(physical_ids)),
                )
                if kind == "chunk":
                    statement = (
                        statement.join(
                            ChunkRecord,
                            (ChunkRecord.chunk_id == VectorPointer.logical_id)
                            & (ChunkRecord.generation_id == VectorPointer.generation_id),
                        )
                        .join(
                            DocumentState,
                            (DocumentState.document_id == ChunkRecord.document_id)
                            & (DocumentState.active_generation_id == ChunkRecord.generation_id),
                        )
                        .where(
                            ChunkRecord.workspace_id == self.workspace_id,
                            DocumentState.workspace_id == self.workspace_id,
                            DocumentState.status == "indexed",
                        )
                    )
                rows = await session.scalars(statement)
                return set(rows)
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not validate active vector pointers.") from error

    async def source_chunk_ids(
        self, *, kind: Literal["entity", "relation"], logical_ids: Sequence[str]
    ) -> dict[str, tuple[str, ...]]:
        """Resolve graph hits through evidence attached to currently active generations."""
        if not logical_ids:
            return {}
        try:
            async with self._sessions() as session:
                if kind == "entity":
                    rows = await session.execute(
                        select(EntityRecord.entity_id, ChunkRecord.chunk_id)
                        .join(EntityChunkEvidence, EntityChunkEvidence.entity_pk == EntityRecord.entity_pk)
                        .join(ChunkRecord, ChunkRecord.chunk_pk == EntityChunkEvidence.chunk_pk)
                        .join(
                            DocumentState,
                            (DocumentState.document_id == ChunkRecord.document_id)
                            & (DocumentState.active_generation_id == ChunkRecord.generation_id),
                        )
                        .where(
                            EntityRecord.workspace_id == self.workspace_id,
                            EntityRecord.entity_id.in_(tuple(logical_ids)),
                            DocumentState.workspace_id == self.workspace_id,
                            DocumentState.status == "indexed",
                        )
                    )
                else:
                    rows = await session.execute(
                        select(RelationRecord.relation_id, ChunkRecord.chunk_id)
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
                            RelationRecord.relation_id.in_(tuple(logical_ids)),
                            DocumentState.workspace_id == self.workspace_id,
                            DocumentState.status == "indexed",
                        )
                    )
                collected: dict[str, set[str]] = {}
                for logical_id, chunk_id in rows:
                    collected.setdefault(logical_id, set()).add(chunk_id)
                return {
                    logical_id: tuple(sorted(chunk_ids))
                    for logical_id, chunk_ids in collected.items()
                }
        except SQLAlchemyError as error:
            raise GraphMetadataStoreError("SQL could not resolve graph source chunks.") from error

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
                    updated_at=now,
                )
            )
        else:
            row.physical_id = pointer.physical_id
            row.aggregate_revision = pointer.aggregate_revision
            row.generation_id = generation_id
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
