"""Spy tests proving DocumentLibrary.detail routes through the shared prepare.

Pins implement.md step 5 item 3 (route document detail through the shared
prepare result) and item 5 (spies prove no Publisher reloads, reparses or
rechunks) for the detail path: when an ``IngestionService`` is injected,
``DocumentLibrary.detail`` must call ``prepare`` exactly once and emit chunk
instances taken straight from the snapshot, never re-loading, re-parsing or
re-chunking the source. The direct/graph publisher rewiring (item 4) remains
deferred to a later session.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

from llama_index.core import VectorStoreIndex

from backend.chunkers.document_chunker import ChunkPolicy, DocumentChunker, TokenizedText
from backend.core.contracts import MarkdownChunk
from backend.loaders import markdown_source
from backend.loaders.source_file import SourceFileLoader
from backend.parsers.markdown_parser import MarkdownParser
from backend.parsers.registry import ParserRegistry
from backend.persistence.repository import DocumentRecord, DocumentRepository
from backend.vector_store.chroma_store import ChromaDocumentStore, CollectionIdentity
from backend.workflows.document_library import DocumentLibrary
from backend.workflows.legacy_projection import to_markdown_chunk
from backend.workflows.source_ingestion import IngestionService


class OffsetTokenizer:
    model_id = "test/offset"
    fingerprint = "offset-v1"

    def encode(self, text: str) -> TokenizedText:
        return TokenizedText(
            tuple(range(len(text))),
            tuple((index, index + 1) for index in range(len(text))),
        )


class _RecordingLoader:
    def __init__(self, inner: SourceFileLoader) -> None:
        self._inner = inner
        self.load_calls: list[str] = []

    def load(self, source_locator: str):
        self.load_calls.append(source_locator)
        return self._inner.load(source_locator)


class _RecordingRegistry:
    def __init__(self, inner: ParserRegistry) -> None:
        self._inner = inner
        self.resolve_calls: list[object] = []

    def resolve(self, source):
        self.resolve_calls.append(source)
        return self._inner.resolve(source)

    @property
    def parsers(self):
        return self._inner.parsers


class _RecordingChunker:
    def __init__(self, inner: DocumentChunker) -> None:
        self._inner = inner
        self.chunk_calls: list[object] = []

    @property
    def policy_version(self) -> str:
        return self._inner.policy_version

    def chunk(self, parsed_document, *, source_path, source_version):
        self.chunk_calls.append(parsed_document)
        return self._inner.chunk(
            parsed_document, source_path=source_path, source_version=source_version
        )


class _RecordingMarkdownChunker:
    """Legacy chunker spy: asserts the new path does not fall back to it."""

    def __init__(self) -> None:
        self.chunk_calls: list[object] = []

    @property
    def policy_version(self) -> str:
        return "legacy-should-not-be-called"

    def chunk(self, document):
        self.chunk_calls.append(document)
        raise AssertionError("detail must not invoke the legacy MarkdownChunker")


class _FakeRepository:
    def list_documents(self) -> list[DocumentRecord]:
        return []

    def get_record(self, _: str) -> DocumentRecord | None:
        return None

    def delete_document(self, _document_id: str) -> None:
        pass


class _FakeVectorStore:
    def delete_document(self, *, document_id: str) -> None:
        pass


def _build_service(root: Path) -> tuple[IngestionService, _RecordingLoader, _RecordingRegistry, _RecordingChunker]:
    loader = _RecordingLoader(SourceFileLoader(workspace_id="default", root=root))
    registry = _RecordingRegistry(ParserRegistry((MarkdownParser(),)))
    chunker = _RecordingChunker(DocumentChunker(OffsetTokenizer(), ChunkPolicy()))
    return IngestionService(loader=loader, registry=registry, chunker=chunker), loader, registry, chunker


def test_detail_routes_through_prepare_once_and_reuses_snapshot_chunks(
    tmp_path: Path, monkeypatch,
) -> None:
    source = tmp_path / "guide.md"
    source.write_text("# Guide\nText\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, loader, registry, chunker = _build_service(tmp_path)
    library = DocumentLibrary(
        repository=cast(DocumentRepository, _FakeRepository()),
        vector_store=cast(ChromaDocumentStore, _FakeVectorStore()),
        identity=CollectionIdentity(),
        index=cast(VectorStoreIndex, object()),
        chunker=cast(object, _RecordingMarkdownChunker()),
        ingestion_service=service,
    )
    document_id = DocumentLibrary._document_id("guide.md")

    detail = library.detail(document_id)

    assert len(loader.load_calls) == 1
    assert loader.load_calls[0] == "guide.md"
    assert len(registry.resolve_calls) == 1
    assert len(chunker.chunk_calls) == 1
    assert len(detail.chunks) == 1
    chunk = detail.chunks[0]
    assert chunk["heading_path"] == ["Guide"]
    assert chunk["start_offset"] == 0
    assert chunk["end_offset"] == len("# Guide\nText\n")
    assert str(chunk["chunking_policy_version"]).startswith("markdown-clean-bge-v2:")


def test_detail_without_ingestion_service_keeps_legacy_path(tmp_path: Path, monkeypatch) -> None:
    """No injected service => legacy read+chunk path is untouched (staged migration)."""
    from backend.chunkers.markdown_chunker import MarkdownChunker

    source = tmp_path / "guide.md"
    source.write_text("# Guide\nText\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    legacy_spy = _RecordingMarkdownChunker()
    # Use a real legacy chunker here to confirm the fallback still works.
    real_chunker = MarkdownChunker(OffsetTokenizer())
    library = DocumentLibrary(
        repository=cast(DocumentRepository, _FakeRepository()),
        vector_store=cast(ChromaDocumentStore, _FakeVectorStore()),
        identity=CollectionIdentity(),
        index=cast(VectorStoreIndex, object()),
        chunker=real_chunker,
    )
    document_id = DocumentLibrary._document_id("guide.md")

    detail = library.detail(document_id)

    assert len(detail.chunks) == 1
    assert detail.chunks[0]["heading_path"] == ["Guide"]
    assert legacy_spy.chunk_calls == []  # spy unused; legacy path uses the real chunker


def test_to_markdown_chunk_projection_matches_detail_output(tmp_path: Path, monkeypatch) -> None:
    """The detail DTO emits the projected legacy shape field-for-field."""
    source = tmp_path / "guide.md"
    source.write_text("# Guide\nText\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, _loader, _registry, chunker = _build_service(tmp_path)
    library = DocumentLibrary(
        repository=cast(DocumentRepository, _FakeRepository()),
        vector_store=cast(ChromaDocumentStore, _FakeVectorStore()),
        identity=CollectionIdentity(),
        index=cast(VectorStoreIndex, object()),
        chunker=cast(object, _RecordingMarkdownChunker()),
        ingestion_service=service,
    )
    document_id = DocumentLibrary._document_id("guide.md")

    detail = library.detail(document_id)
    snapshot = service.prepare("guide.md")
    prepared = snapshot.prepared_documents[0]
    projected = to_markdown_chunk(prepared.chunks[0])
    assert isinstance(projected, MarkdownChunk)

    assert len(detail.chunks) == 1
    emitted = detail.chunks[0]
    assert emitted["chunk_id"] == projected.chunk_id
    assert emitted["chunk_index"] == projected.chunk_index
    assert emitted["text"] == projected.text
    assert emitted["token_count"] == projected.token_count
    assert emitted["heading_path"] == list(projected.heading_path)
    assert emitted["start_offset"] == projected.start_offset
    assert emitted["end_offset"] == projected.end_offset
    assert emitted["chunking_policy_version"] == projected.chunking_policy_version
