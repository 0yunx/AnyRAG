"""Document-library deletion coordinates one validated source across stores."""

from pathlib import Path
from typing import cast

from llama_index.core import VectorStoreIndex
import pytest

from backend.loaders import markdown_source
from backend.chunkers.markdown_chunker import MarkdownChunker, TokenizedText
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

    def get_record(self, _: str) -> DocumentRecord | None:
        return None

    def delete_document(self, document_id: str) -> None:
        self.deleted.append(document_id)


class FakeVectorStore:
    def __init__(self) -> None:
        self.deleted: list[str] = []

    def delete_document(self, *, document_id: str) -> None:
        self.deleted.append(document_id)


class FakeTokenizer:
    model_id = "test/offset"
    fingerprint = "offset-v1"

    def encode(self, text: str) -> TokenizedText:
        return TokenizedText(
            tuple(range(len(text))), tuple((index, index + 1) for index in range(len(text)))
        )


def _chunker() -> MarkdownChunker:
    return MarkdownChunker(FakeTokenizer())


def test_document_ids_are_stable_and_workspace_scoped() -> None:
    default_id = DocumentLibrary._document_id("guide.md")

    assert default_id == DocumentLibrary._document_id("guide.md", "default")
    assert DocumentLibrary._document_id("guide.md", "tenant") != default_id
    assert DocumentLibrary._document_id("guide.md", "tenant") == DocumentLibrary._document_id(
        "guide.md", "tenant"
    )


def test_non_default_workspace_uses_an_isolated_source_directory(
    tmp_path: Path, monkeypatch,
) -> None:
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    library = DocumentLibrary(
        repository=cast(DocumentRepository, FakeRepository()),
        vector_store=cast(ChromaDocumentStore, FakeVectorStore()),
        identity=CollectionIdentity(),
        index=cast(VectorStoreIndex, object()),
        chunker=_chunker(),
        workspace_id="tenant",
    )

    library.upload(file_name="guide.md", content=b"# Tenant")

    assert not (tmp_path / "guide.md").exists()
    assert (library._document_root() / "guide.md").read_text(encoding="utf-8") == "# Tenant"


def test_upload_removes_temporary_file_when_atomic_replace_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    original_replace = Path.replace

    def fail_upload_replace(source: Path, target: Path) -> Path:
        if source.name == ".guide.md.upload":
            raise OSError("injected replace failure")
        return original_replace(source, target)

    monkeypatch.setattr(Path, "replace", fail_upload_replace)

    with pytest.raises(OSError, match="injected replace failure"):
        DocumentLibrary().upload(file_name="guide.md", content=b"# Guide")

    assert not (tmp_path / ".guide.md.upload").exists()
    assert not (tmp_path / "guide.md").exists()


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
        chunker=_chunker(),
    )
    document_id = DocumentLibrary._document_id("guide.md")

    library.delete(document_id)

    assert vector_store.deleted == [document_id]
    assert repository.deleted == [document_id]
    assert not source.exists()


def test_detail_exposes_chunk_policy_structure_and_raw_offsets(
    tmp_path: Path, monkeypatch,
) -> None:
    source = tmp_path / "guide.md"
    source.write_text("# Guide\nText\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    library = DocumentLibrary(
        repository=cast(DocumentRepository, FakeRepository()),
        vector_store=cast(ChromaDocumentStore, FakeVectorStore()),
        identity=CollectionIdentity(),
        index=cast(VectorStoreIndex, object()),
        chunker=_chunker(),
    )

    detail = library.detail(DocumentLibrary._document_id("guide.md"))

    assert detail.chunks[0]["heading_path"] == ["Guide"]
    assert detail.chunks[0]["start_offset"] == 0
    assert detail.chunks[0]["end_offset"] == len("# Guide\nText\n")
    assert str(detail.chunks[0]["chunking_policy_version"]).startswith(
        "markdown-clean-bge-v2:"
    )

class _FakeAsyncRepository:
    def __init__(self) -> None:
        self.enqueued: list[str] = []
        self.errors: dict[str, str] = {}

    async def enqueue_ingestion(self, *, file_name: str, job_id: str) -> str:
        self.enqueued.append(file_name)
        return job_id

    async def failed_ingestion_errors(self) -> dict[str, str]:
        return dict(self.errors)

    async def list_documents(self) -> list[object]:
        return []


def test_upload_async_enqueues_ingestion_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from backend.workflows.document_library import DocumentLibrary

    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    async_repository = _FakeAsyncRepository()
    library = DocumentLibrary(async_repository=async_repository)  # type: ignore[arg-type]

    summary = asyncio.run(
        library.upload_async(
            file_name="guide.md", content=b"# Guide", media_type="text/markdown"
        )
    )

    assert (tmp_path / "guide.md").exists()
    assert async_repository.enqueued == ["guide.md"]
    assert summary.status == "not_indexed"


def test_list_async_surfaces_failed_ingestion_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    (tmp_path / "bad.csv").write_text("a,b\n", encoding="utf-8")
    async_repository = _FakeAsyncRepository()
    async_repository.errors["bad.csv"] = "CSV_INVALID"
    library = DocumentLibrary(async_repository=async_repository)  # type: ignore[arg-type]

    summaries = asyncio.run(library.list_async())

    assert len(summaries) == 1
    assert summaries[0].status == "failed"
    assert summaries[0].error_code == "CSV_INVALID"
