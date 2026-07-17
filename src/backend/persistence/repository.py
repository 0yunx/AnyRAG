"""SQLite document and attempt state used by retryable indexing workflows."""

from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Literal, Protocol, cast
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Integer, String, create_engine, delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from backend.vector_store.chroma_store import CollectionIdentity


class MetadataStoreError(RuntimeError):
    """Raised when SQLite cannot durably record indexing state."""


class DocumentBusyError(RuntimeError):
    """Raised when an active request already owns the document's local lease."""


class Base(DeclarativeBase):
    """Schema metadata consumed by the explicit Alembic migration."""


class DocumentState(Base):
    """Current safe state for one fixed-root Markdown source path."""

    __tablename__ = "documents"

    document_id: Mapped[str] = mapped_column(String, primary_key=True)
    source_path: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    current_content_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    chunking_policy_version: Mapped[str | None] = mapped_column(String, nullable=True)
    collection_name: Mapped[str | None] = mapped_column(String, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String, nullable=True)
    embedding_dimension: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String, nullable=False)
    last_error_code: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class IngestionAttempt(Base):
    """Immutable audit record for one synchronous indexing attempt."""

    __tablename__ = "ingestion_attempts"

    attempt_id: Mapped[str] = mapped_column(String, primary_key=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.document_id"), nullable=False)
    requested_content_hash: Mapped[str] = mapped_column(String, nullable=False)
    chunking_policy_version: Mapped[str] = mapped_column(String, nullable=False)
    collection_name: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    chunk_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


@dataclass(frozen=True)
class IndexState:
    """Snapshot captured before an attempt changes the document's current status."""

    document_id: str
    content_hash: str | None
    chunking_policy_version: str | None
    collection_name: str | None
    embedding_model: str | None
    embedding_dimension: int | None
    status: Literal["indexing", "indexed", "failed"] | None


@dataclass(frozen=True)
class DocumentRecord:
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


class IngestionRepository(Protocol):
    """Workflow-owned metadata port; it has no vector-store dependency."""

    def begin_attempt(
        self, *, document_id: str, source_path: str, content_hash: str, identity: CollectionIdentity
    ) -> tuple[str, IndexState]: ...

    def mark_unchanged(self, *, attempt_id: str) -> None: ...

    def mark_indexed(self, *, attempt_id: str, chunk_count: int) -> None: ...

    def mark_failed(self, *, attempt_id: str, error_code: str) -> None: ...


class DocumentRepository:
    """SQLAlchemy implementation with per-document process leases and durable attempt state."""

    def __init__(self, database_url: str) -> None:
        self._engine: Engine = create_engine(database_url)
        self._lock_guard = Lock()
        self._document_locks: dict[str, Lock] = {}
        self._attempt_locks: dict[str, Lock] = {}

    def _lock_for(self, document_id: str) -> Lock:
        with self._lock_guard:
            return self._document_locks.setdefault(document_id, Lock())

    @staticmethod
    def _snapshot(row: DocumentState | None, document_id: str) -> IndexState:
        if row is None:
            return IndexState(document_id, None, None, None, None, None, None)
        return IndexState(
            document_id=row.document_id,
            content_hash=row.current_content_hash,
            chunking_policy_version=row.chunking_policy_version,
            collection_name=row.collection_name,
            embedding_model=row.embedding_model,
            embedding_dimension=row.embedding_dimension,
            status=cast(Literal["indexing", "indexed", "failed"], row.status),
        )

    def begin_attempt(
        self, *, document_id: str, source_path: str, content_hash: str, identity: CollectionIdentity
    ) -> tuple[str, IndexState]:
        """Reserve one document before a non-atomic Chroma/SQLite operation begins."""
        lock = self._lock_for(document_id)
        if not lock.acquire(blocking=False):
            raise DocumentBusyError("Document indexing is already in progress.")
        attempt_id = uuid4().hex
        now = datetime.now(timezone.utc)
        try:
            with Session(self._engine) as session, session.begin():
                row = session.get(DocumentState, document_id)
                if row is not None and row.status == "indexing":
                    raise DocumentBusyError("Document indexing is already in progress.")
                previous = self._snapshot(row, document_id)
                if row is None:
                    row = DocumentState(
                        document_id=document_id,
                        source_path=source_path,
                        current_content_hash=content_hash,
                        chunking_policy_version=identity.chunking_policy_version,
                        collection_name=identity.name,
                        embedding_model=identity.embedding_model,
                        embedding_dimension=identity.embedding_dimension,
                        chunk_count=0,
                        status="indexing",
                        last_error_code=None,
                        updated_at=now,
                    )
                    session.add(row)
                else:
                    row.source_path = source_path
                    row.current_content_hash = content_hash
                    row.chunking_policy_version = identity.chunking_policy_version
                    row.collection_name = identity.name
                    row.embedding_model = identity.embedding_model
                    row.embedding_dimension = identity.embedding_dimension
                    row.status = "indexing"
                    row.last_error_code = None
                    row.updated_at = now
                session.add(
                    IngestionAttempt(
                        attempt_id=attempt_id,
                        document_id=document_id,
                        requested_content_hash=content_hash,
                        chunking_policy_version=identity.chunking_policy_version,
                        collection_name=identity.name,
                        status="started",
                        chunk_count=None,
                        error_code=None,
                        started_at=now,
                        finished_at=None,
                    )
                )
            self._attempt_locks[attempt_id] = lock
            return attempt_id, previous
        except DocumentBusyError:
            lock.release()
            raise
        except Exception as error:
            lock.release()
            raise MetadataStoreError("SQLite could not begin the indexing attempt.") from error

    def _complete(self, attempt_id: str, *, status: str, chunk_count: int | None, error_code: str | None) -> None:
        now = datetime.now(timezone.utc)
        try:
            with Session(self._engine) as session, session.begin():
                attempt = session.get(IngestionAttempt, attempt_id)
                if attempt is None:
                    raise MetadataStoreError("The indexing attempt does not exist.")
                document = session.get(DocumentState, attempt.document_id)
                if document is None:
                    raise MetadataStoreError("The indexing document does not exist.")
                attempt.status = status
                attempt.chunk_count = chunk_count
                attempt.error_code = error_code
                attempt.finished_at = now
                document.status = "indexed" if status in {"indexed", "unchanged"} else "failed"
                if chunk_count is not None:
                    document.chunk_count = chunk_count
                document.last_error_code = error_code
                document.updated_at = now
        except MetadataStoreError:
            raise
        except Exception as error:
            raise MetadataStoreError("SQLite could not complete the indexing attempt.") from error
        finally:
            lock = self._attempt_locks.pop(attempt_id, None)
            if lock is not None:
                lock.release()

    def mark_unchanged(self, *, attempt_id: str) -> None:
        self._complete(attempt_id, status="unchanged", chunk_count=None, error_code=None)

    def mark_indexed(self, *, attempt_id: str, chunk_count: int) -> None:
        self._complete(attempt_id, status="indexed", chunk_count=chunk_count, error_code=None)

    def mark_failed(self, *, attempt_id: str, error_code: str) -> None:
        self._complete(attempt_id, status="failed", chunk_count=0, error_code=error_code)

    def get(self, document_id: str) -> IndexState | None:
        """Return safe current state for tests and future API/read-model composition."""
        try:
            with Session(self._engine) as session:
                return self._snapshot(session.scalar(select(DocumentState).where(DocumentState.document_id == document_id)), document_id)
        except Exception as error:
            raise MetadataStoreError("SQLite could not read document state.") from error

    @staticmethod
    def _record(row: DocumentState) -> DocumentRecord:
        return DocumentRecord(
            row.document_id, row.source_path, row.current_content_hash,
            row.chunking_policy_version, row.collection_name, row.embedding_model,
            row.embedding_dimension, row.chunk_count, row.status,
            row.last_error_code, row.updated_at,
        )

    def list_documents(self) -> list[DocumentRecord]:
        try:
            with Session(self._engine) as session:
                rows = session.scalars(select(DocumentState).order_by(DocumentState.updated_at.desc())).all()
                return [self._record(row) for row in rows]
        except Exception as error:
            raise MetadataStoreError("SQLite could not list document state.") from error

    def get_record(self, document_id: str) -> DocumentRecord | None:
        try:
            with Session(self._engine) as session:
                row = session.get(DocumentState, document_id)
                return self._record(row) if row is not None else None
        except Exception as error:
            raise MetadataStoreError("SQLite could not read document metadata.") from error

    def delete_document(self, document_id: str) -> None:
        lock = self._lock_for(document_id)
        if not lock.acquire(blocking=False):
            raise DocumentBusyError("Document indexing is already in progress.")
        try:
            with Session(self._engine) as session, session.begin():
                session.execute(delete(IngestionAttempt).where(IngestionAttempt.document_id == document_id))
                session.execute(delete(DocumentState).where(DocumentState.document_id == document_id))
        except Exception as error:
            raise MetadataStoreError("SQLite could not delete document metadata.") from error
        finally:
            lock.release()
