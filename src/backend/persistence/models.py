"""Portable SQLAlchemy models for authoritative graph indexing state.

The existing document tables remain compatible with the first MVP migration.  The
additional tables deliberately keep state and enum-like values as strings so the
same metadata can be upgraded to a future MySQL deployment.
"""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from backend.core.graph import DEFAULT_WORKSPACE_ID


class Base(DeclarativeBase):
    """Schema metadata consumed by Alembic, never mutated at application startup."""


class DocumentState(Base):
    """Current safe state for one stable source document."""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("workspace_id", "source_path", name="uq_document_workspace_source"),
        Index("ix_documents_workspace", "workspace_id", "document_id"),
    )

    document_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    source_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    workspace_id: Mapped[str] = mapped_column(
        String(128), primary_key=True, default=DEFAULT_WORKSPACE_ID
    )
    active_generation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    current_content_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    chunking_policy_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    collection_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    embedding_dimension: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    last_error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SourceState(Base):
    """Current publication state for one source, keyed by workspace and source.

    Additive over the document-keyed ``DocumentState``; new visibility is
    determined by ``active_source_generation_id`` while legacy document
    generations remain for rollback compatibility.
    """

    __tablename__ = "sources"
    __table_args__ = (Index("ix_sources_status", "workspace_id", "status"),)

    workspace_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    relative_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    media_type: Mapped[str] = mapped_column(String(255), nullable=False)
    active_source_generation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    current_source_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    current_content_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    parser_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    parser_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    chunking_policy_identity: Mapped[str | None] = mapped_column(String(128), nullable=True)
    collection_identity: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    last_error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class IngestionAttempt(Base):
    """Immutable audit record for one indexing attempt."""

    __tablename__ = "ingestion_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "document_id"],
            ["documents.workspace_id", "documents.document_id"],
            name="fk_attempt_workspace_document",
        ),
    )

    attempt_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(
        String(128), nullable=False, default=DEFAULT_WORKSPACE_ID
    )
    document_id: Mapped[str] = mapped_column(String(255), nullable=False)
    requested_content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    chunking_policy_version: Mapped[str] = mapped_column(String(128), nullable=False)
    collection_name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    chunk_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Workspace(Base):
    __tablename__ = "workspaces"

    workspace_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    index_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DocumentGeneration(Base):
    __tablename__ = "document_generations"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "document_id", "generation_id", name="uq_generation_document"
        ),
        Index("ix_generation_state", "workspace_id", "state"),
        ForeignKeyConstraint(
            ["workspace_id", "document_id"],
            ["documents.workspace_id", "documents.document_id"],
            name="fk_generation_workspace_document",
        ),
    )

    generation_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    document_id: Mapped[str] = mapped_column(String(255), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    fencing_token: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    chunking_policy_version: Mapped[str] = mapped_column(String(128), nullable=False)
    collection_identity: Mapped[str] = mapped_column(String(1024), nullable=False)
    attempt_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    tombstone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    expected_chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expected_entity_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expected_relation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class SourceGeneration(Base):
    """One publication attempt of one source with fencing and expected counts.

    Mirrors ``DocumentGeneration`` but keyed by source, so one generation can
    own multiple logical documents produced from a single source snapshot.
    """

    __tablename__ = "source_generations"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "source_id", "source_generation_id", name="uq_source_generation"
        ),
        Index("ix_source_generation_state", "workspace_id", "state"),
        ForeignKeyConstraint(
            ["workspace_id", "source_id"],
            ["sources.workspace_id", "sources.source_id"],
            name="fk_source_generation_source",
        ),
    )

    source_generation_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_id: Mapped[str] = mapped_column(String(255), nullable=False)
    fencing_token: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    parser_id: Mapped[str] = mapped_column(String(255), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(128), nullable=False)
    chunking_policy_identity: Mapped[str] = mapped_column(String(128), nullable=False)
    collection_identity: Mapped[str] = mapped_column(String(1024), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    source_version: Mapped[str] = mapped_column(String(128), nullable=False)
    expected_document_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expected_chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expected_entity_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expected_relation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tombstone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    attempt_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SourceDocumentRecord(Base):
    """One logical document staged inside a source generation."""

    __tablename__ = "source_documents"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "source_generation_id",
            "document_id",
            name="uq_source_document_id",
        ),
        UniqueConstraint(
            "workspace_id",
            "source_generation_id",
            "logical_key",
            name="uq_source_document_logical_key",
        ),
        Index(
            "ix_source_documents_active",
            "workspace_id",
            "source_id",
            "source_generation_id",
        ),
    )

    source_document_pk: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_generation_id: Mapped[str] = mapped_column(
        ForeignKey("source_generations.source_generation_id"), nullable=False
    )
    source_id: Mapped[str] = mapped_column(String(255), nullable=False)
    document_id: Mapped[str] = mapped_column(String(255), nullable=False)
    document_index: Mapped[int] = mapped_column(Integer, nullable=False)
    logical_key: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    parser_id: Mapped[str] = mapped_column(String(255), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(128), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SourceBlockRecord(Base):
    """Typed provenance and optional table state for one parsed block."""

    __tablename__ = "source_blocks"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "source_generation_id",
            "block_id",
            name="uq_source_block_id",
        ),
        Index(
            "ix_source_blocks_document",
            "workspace_id",
            "source_generation_id",
            "document_id",
            "block_index",
        ),
    )

    source_block_pk: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_generation_id: Mapped[str] = mapped_column(String(255), nullable=False)
    source_document_pk: Mapped[str] = mapped_column(
        ForeignKey("source_documents.source_document_pk"), nullable=False
    )
    document_id: Mapped[str] = mapped_column(String(255), nullable=False)
    block_id: Mapped[str] = mapped_column(String(255), nullable=False)
    block_index: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    heading_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_spans: Mapped[str] = mapped_column(Text, nullable=False)
    table_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    table_headers: Mapped[str | None] = mapped_column(Text, nullable=True)
    table_rows: Mapped[str | None] = mapped_column(Text, nullable=True)
    table_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SourceGenerationVector(Base):
    """Physical-vector manifest used to recover failed source publications."""

    __tablename__ = "source_generation_vectors"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "source_generation_id",
            "vector_kind",
            "logical_id",
            name="uq_source_generation_vector",
        ),
        Index(
            "ix_source_generation_vectors",
            "workspace_id",
            "source_generation_id",
        ),
    )

    manifest_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_generation_id: Mapped[str] = mapped_column(
        ForeignKey("source_generations.source_generation_id"), nullable=False
    )
    vector_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    logical_id: Mapped[str] = mapped_column(String(255), nullable=False)
    physical_id: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SourceGenerationDiagnostic(Base):
    """One allowlisted diagnostic staged with a source generation."""

    __tablename__ = "source_generation_diagnostics"
    __table_args__ = (
        Index(
            "ix_source_diagnostics_active",
            "workspace_id",
            "source_generation_id",
            "severity",
        ),
    )

    workspace_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    source_generation_id: Mapped[str] = mapped_column(
        ForeignKey("source_generations.source_generation_id"), primary_key=True
    )
    diagnostic_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(128), nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    relative_locator: Mapped[str] = mapped_column(String(1024), nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    row_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ChunkRecord(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "generation_id", "chunk_id", name="uq_chunk_generation_id"
        ),
        UniqueConstraint(
            "workspace_id",
            "source_generation_id",
            "chunk_id",
            name="uq_chunk_source_generation",
        ),
        Index("ix_chunk_active_lookup", "workspace_id", "document_id", "generation_id"),
        Index(
            "ix_chunk_source_active_lookup",
            "workspace_id",
            "document_id",
            "source_generation_id",
        ),
        Index(
            "ix_chunks_logical_document",
            "workspace_id",
            "source_generation_id",
            "logical_document_id",
        ),
    )

    chunk_pk: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    generation_id: Mapped[str | None] = mapped_column(
        ForeignKey("document_generations.generation_id"), nullable=True
    )
    document_id: Mapped[str] = mapped_column(String(255), nullable=False)
    chunk_id: Mapped[str] = mapped_column(String(255), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    heading_path: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    start_offset: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    end_offset: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    source_generation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    logical_document_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contributing_block_ids: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_spans: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EntityRecord(Base):
    __tablename__ = "entities"
    __table_args__ = (UniqueConstraint("workspace_id", "entity_id", name="uq_entity_workspace_id"),)

    entity_pk: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(1024), nullable=False)
    display_name: Mapped[str] = mapped_column(String(1024), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    aggregate_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tombstoned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source_generation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RelationRecord(Base):
    __tablename__ = "relations"
    __table_args__ = (
        UniqueConstraint("workspace_id", "relation_id", name="uq_relation_workspace_id"),
        Index("ix_relation_endpoints", "workspace_id", "canonical_source", "canonical_target"),
    )

    relation_pk: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    relation_id: Mapped[str] = mapped_column(String(255), nullable=False)
    canonical_source: Mapped[str] = mapped_column(String(1024), nullable=False)
    canonical_target: Mapped[str] = mapped_column(String(1024), nullable=False)
    keywords: Mapped[str] = mapped_column(Text, nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    weight: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    aggregate_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tombstoned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source_generation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EntityRevision(Base):
    __tablename__ = "entity_revisions"
    __table_args__ = (
        UniqueConstraint("entity_pk", "aggregate_revision", name="uq_entity_revision"),
    )

    revision_pk: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    entity_pk: Mapped[str] = mapped_column(ForeignKey("entities.entity_pk"), nullable=False)
    aggregate_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    physical_id: Mapped[str] = mapped_column(String(512), nullable=False)
    display_name: Mapped[str] = mapped_column(String(1024), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    source_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RelationRevision(Base):
    __tablename__ = "relation_revisions"
    __table_args__ = (
        UniqueConstraint("relation_pk", "aggregate_revision", name="uq_relation_revision"),
    )

    revision_pk: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    relation_pk: Mapped[str] = mapped_column(ForeignKey("relations.relation_pk"), nullable=False)
    aggregate_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    physical_id: Mapped[str] = mapped_column(String(512), nullable=False)
    keywords: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    weight: Mapped[int] = mapped_column(Integer, nullable=False)
    source_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EntityChunkEvidence(Base):
    __tablename__ = "entity_chunks"
    __table_args__ = (
        UniqueConstraint("workspace_id", "entity_pk", "chunk_pk", name="uq_entity_chunk_evidence"),
    )

    evidence_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    entity_pk: Mapped[str] = mapped_column(ForeignKey("entities.entity_pk"), nullable=False)
    chunk_pk: Mapped[str] = mapped_column(ForeignKey("chunks.chunk_pk"), nullable=False)
    evidence_text: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    entity_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RelationChunkEvidence(Base):
    __tablename__ = "relation_chunks"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "relation_pk", "chunk_pk", name="uq_relation_chunk_evidence"
        ),
    )

    evidence_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    relation_pk: Mapped[str] = mapped_column(ForeignKey("relations.relation_pk"), nullable=False)
    chunk_pk: Mapped[str] = mapped_column(ForeignKey("chunks.chunk_pk"), nullable=False)
    evidence_text: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    keywords: Mapped[str] = mapped_column(Text, nullable=False, default="")
    weight_contribution: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VectorPointer(Base):
    __tablename__ = "vector_pointers"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "vector_kind", "logical_id", name="uq_active_vector_pointer"
        ),
    )

    pointer_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    vector_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    logical_id: Mapped[str] = mapped_column(String(255), nullable=False)
    physical_id: Mapped[str] = mapped_column(String(512), nullable=False)
    aggregate_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    generation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_generation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ExtractionCache(Base):
    __tablename__ = "extraction_cache"
    __table_args__ = (
        UniqueConstraint("workspace_id", "cache_key", name="uq_extraction_cache_key"),
    )

    cache_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    cache_key: Mapped[str] = mapped_column(String(512), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    validated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DocumentLease(Base):
    __tablename__ = "document_leases"
    __table_args__ = (UniqueConstraint("workspace_id", "document_id", name="uq_document_lease"),)

    lease_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    document_id: Mapped[str] = mapped_column(String(255), nullable=False)
    owner_id: Mapped[str] = mapped_column(String(255), nullable=False)
    fencing_token: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    renewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SourceLease(Base):
    """Per (workspace, source) publication concurrency boundary.

    Independent ``fencing_token`` counter mirroring ``DocumentLease``; does not
    share fencing state with the document lease. The lease owns publication
    ordering for one source while the document-keyed path remains additive.
    """

    __tablename__ = "source_leases"
    __table_args__ = (
        UniqueConstraint("workspace_id", "source_id", name="uq_source_lease"),
        ForeignKeyConstraint(
            ["workspace_id", "source_id"],
            ["sources.workspace_id", "sources.source_id"],
            name="fk_source_lease_source",
        ),
    )

    lease_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_id: Mapped[str] = mapped_column(String(255), nullable=False)
    owner_id: Mapped[str] = mapped_column(String(255), nullable=False)
    fencing_token: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    renewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GcLease(Base):
    __tablename__ = "gc_leases"

    lease_name: Mapped[str] = mapped_column(String(128), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(
        String(128), nullable=False, default=DEFAULT_WORKSPACE_ID
    )
    owner_id: Mapped[str] = mapped_column(String(255), nullable=False)
    fencing_token: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    renewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GcJob(Base):
    __tablename__ = "gc_jobs"
    __table_args__ = (Index("ix_gc_jobs_due", "state", "next_retry_at"),)

    job_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    vector_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    logical_id: Mapped[str] = mapped_column(String(255), nullable=False)
    physical_id: Mapped[str] = mapped_column(String(512), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    eligible_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rollback_protected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class WorkerStatus(Base):
    __tablename__ = "background_worker_status"

    worker_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(
        String(128), nullable=False, default=DEFAULT_WORKSPACE_ID
    )
    worker_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    last_heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)


class ReindexJob(Base):
    __tablename__ = "reindex_jobs"

    job_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    requested_by: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReindexJobItem(Base):
    __tablename__ = "reindex_job_items"
    __table_args__ = (
        UniqueConstraint("job_id", "document_id", name="uq_reindex_job_document"),
        Index("ix_reindex_item_source", "source_id", "state"),
    )

    item_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("reindex_jobs.job_id"), nullable=False)
    document_id: Mapped[str] = mapped_column(String(255), nullable=False)
    source_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VectorProfileMigration(Base):
    __tablename__ = "vector_profile_migrations"
    __table_args__ = (Index("ix_vector_profile_migration_state", "workspace_id", "state"),)

    migration_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    reindex_job_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    from_profile: Mapped[str] = mapped_column(String(1024), nullable=False)
    to_profile: Mapped[str] = mapped_column(String(1024), nullable=False)
    baseline_index_version: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expected_entity_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expected_relation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    actual_chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    actual_entity_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    actual_relation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    evaluation_acknowledged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    failure_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VectorProfileSourceBaseline(Base):
    __tablename__ = "vector_profile_source_baselines"

    migration_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    active_source_generation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    current_source_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    current_content_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    parser_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    parser_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    chunking_policy_identity: Mapped[str | None] = mapped_column(String(128), nullable=True)
    collection_identity: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    last_error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VectorProfileDocumentBaseline(Base):
    __tablename__ = "vector_profile_document_baselines"

    migration_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    document_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    active_generation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    current_content_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    chunking_policy_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    collection_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    embedding_dimension: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    last_error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VectorProfilePointerBaseline(Base):
    __tablename__ = "vector_profile_pointer_baselines"

    migration_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    vector_kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    logical_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    pointer_id: Mapped[str] = mapped_column(String(255), nullable=False)
    physical_id: Mapped[str] = mapped_column(String(512), nullable=False)
    aggregate_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    generation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_generation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"
    __table_args__ = (
        Index("ix_ingestion_jobs_status", "workspace_id", "status", "created_at"),
    )

    job_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), nullable=False)
    file_name: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
