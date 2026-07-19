"""SQLite metadata tests use the explicit Alembic migration, never create_all."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from backend.persistence.repository import DocumentBusyError, DocumentRepository
from backend.vector_store.chroma_store import CollectionIdentity


@pytest.fixture
def repository(tmp_path: Path) -> DocumentRepository:
    database_url = f"sqlite:///{tmp_path / 'metadata.sqlite3'}"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")
    return DocumentRepository(database_url)


def test_repository_records_retryable_failure_and_releases_document_lease(repository: DocumentRepository) -> None:
    attempt_id, state = repository.begin_attempt(
        document_id="doc", source_path="guide.md", content_hash="hash", identity=CollectionIdentity()
    )
    assert state.status is None
    with pytest.raises(DocumentBusyError):
        repository.begin_attempt(
            document_id="doc", source_path="guide.md", content_hash="hash", identity=CollectionIdentity()
        )
    repository.mark_failed(attempt_id=attempt_id, error_code="VectorStoreError")
    failed_state = repository.get("doc")
    assert failed_state is not None and failed_state.status == "failed"

    retry_id, _ = repository.begin_attempt(
        document_id="doc", source_path="guide.md", content_hash="hash", identity=CollectionIdentity()
    )
    repository.mark_indexed(attempt_id=retry_id, chunk_count=2)
    indexed_state = repository.get("doc")
    assert indexed_state is not None and indexed_state.status == "indexed"


def test_repository_lists_and_deletes_one_document(repository: DocumentRepository) -> None:
    attempt_id, _ = repository.begin_attempt(
        document_id="doc", source_path="guide.md", content_hash="hash", identity=CollectionIdentity()
    )
    repository.mark_indexed(attempt_id=attempt_id, chunk_count=2)

    assert [record.source_path for record in repository.list_documents()] == ["guide.md"]
    repository.delete_document("doc")
    assert repository.list_documents() == []


def test_repository_scopes_source_identity_and_delete_by_workspace(tmp_path: Path) -> None:
    database_url = f"sqlite:///{tmp_path / 'workspace.sqlite3'}"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")
    default = DocumentRepository(database_url, workspace_id="default")
    tenant = DocumentRepository(database_url, workspace_id="tenant")

    default_attempt, _ = default.begin_attempt(
        document_id="shared-doc",
        source_path="guide.md",
        content_hash="default-hash",
        identity=CollectionIdentity(),
    )
    default.mark_indexed(attempt_id=default_attempt, chunk_count=1)
    tenant_attempt, _ = tenant.begin_attempt(
        document_id="shared-doc",
        source_path="guide.md",
        content_hash="tenant-hash",
        identity=CollectionIdentity(),
    )
    tenant.mark_indexed(attempt_id=tenant_attempt, chunk_count=2)

    assert [record.document_id for record in default.list_documents()] == ["shared-doc"]
    assert [record.document_id for record in tenant.list_documents()] == ["shared-doc"]
    default.delete_document("shared-doc")
    assert [record.document_id for record in tenant.list_documents()] == ["shared-doc"]
