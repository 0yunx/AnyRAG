"""Document-library deletion coordinates one validated source across stores."""

from pathlib import Path
from typing import cast

from llama_index.core import VectorStoreIndex

from backend.loaders import markdown_source
from backend.persistence.repository import DocumentRecord, DocumentRepository
from backend.vector_store.chroma_store import (
    ChromaDocumentStore,
    CollectionIdentity,
)
from backend.workflows.document_library import DocumentLibrary


class FakeRepository:
    def __init__(self) -> None:
        self.deleted: list[str] = []

    def list_documents(self) -> list[DocumentRecord]:
        return []

    def delete_document(self, document_id: str) -> None:
        self.deleted.append(document_id)


class FakeVectorStore:
    def __init__(self) -> None:
        self.deleted: list[str] = []

    def delete_document(self, *, document_id: str) -> None:
        self.deleted.append(document_id)


def test_delete_removes_vector_metadata_and_one_markdown_file(
    tmp_path: Path, monkeypatch,
) -> None:
    source = tmp_path / "guide.md"
    source.write_text("# Guide", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    repository = FakeRepository()
    vector_store = FakeVectorStore()
    library = DocumentLibrary(
        repository=cast(DocumentRepository, repository),
        vector_store=cast(ChromaDocumentStore, vector_store),
        identity=CollectionIdentity(),
        index=cast(VectorStoreIndex, object()),
    )
    document_id = DocumentLibrary._document_id("guide.md")

    library.delete(document_id)

    assert vector_store.deleted == [document_id]
    assert repository.deleted == [document_id]
    assert not source.exists()
