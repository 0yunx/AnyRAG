"""Spy tests proving the direct publisher consumes one PreparedSourceSnapshot.

Pins implement.md step 5 item 4 (direct publisher rewiring) for the direct
path: ``index_prepared_source`` must publish every prepared document in a
``PreparedSourceSnapshot`` by projecting its ``Chunk`` instances to the legacy
``MarkdownChunk`` shape and delegating to the legacy ``index_document`` helper,
without re-loading, re-parsing or re-chunking the source. The graph publisher
rewiring (item 4b) remains deferred to a later session.

These tests mirror the ``test_document_library_prepare.py`` spy pattern: a
recording ``IngestionService`` proves ``prepare`` runs load/resolve/chunk each
exactly once, and a recording node adapter proves the snapshot's projected
chunks reach the vector write path unchanged.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

from llama_index.core import VectorStoreIndex
from llama_index.core.embeddings.mock_embed_model import MockEmbedding
from llama_index.vector_stores.chroma import ChromaVectorStore

from backend.chunkers.document_chunker import ChunkPolicy, DocumentChunker, TokenizedText
from backend.core.contracts import MarkdownChunk
from backend.loaders import markdown_source
from backend.loaders.source_file import SourceFileLoader
from backend.parsers.markdown_parser import MarkdownParser
from backend.parsers.registry import ParserRegistry
from backend.persistence.repository import IndexState
from backend.vector_store.chroma_store import CollectionIdentity
from backend.workflows import document_indexing
from backend.workflows.document_indexing import index_prepared_source
from backend.workflows.legacy_projection import to_markdown_chunk
from backend.workflows.llamaindex_index import create_storage_context, create_vector_index
from backend.workflows.llamaindex_nodes import markdown_chunk_to_text_node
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


class _RecordingRepository:
    """Legacy repository spy: captures the document identity offered to begin_attempt."""

    def __init__(self, prior_state: IndexState | None = None) -> None:
        self._prior_state = prior_state if prior_state is not None else IndexState(document_id="doc", content_hash=None, chunking_policy_version=None, collection_name=None, embedding_model=None, embedding_dimension=None, status=None)
        self.begin_calls: list[tuple[str, str, str]] = []
        self.indexed_counts: list[int] = []

    def begin_attempt(self, **kwargs: object) -> tuple[str, IndexState]:
        document_id = cast(str, kwargs["document_id"])
        source_path = cast(str, kwargs["source_path"])
        content_hash = cast(str, kwargs["content_hash"])
        self.begin_calls.append((document_id, source_path, content_hash))
        return "attempt-1", self._prior_state

    def mark_indexed(self, *, chunk_count: int, **_: object) -> None:
        self.indexed_counts.append(chunk_count)

    def mark_unchanged(self, **_: object) -> None:  # pragma: no cover - unused in these tests
        pass

    def mark_failed(self, *, error_code: str, **_: object) -> None:  # pragma: no cover
        pass


class _RecordingStore:
    def __init__(self) -> None:
        self.deleted: list[str] = []

    def delete_document(self, *, document_id: str) -> None:
        self.deleted.append(document_id)

    def as_llamaindex_store(self) -> ChromaVectorStore:
        raise AssertionError("The indexing workflow must not reconstruct a Chroma adapter.")


def _build_service(root: Path) -> tuple[
    IngestionService, _RecordingLoader, _RecordingRegistry, _RecordingChunker
]:
    loader = _RecordingLoader(SourceFileLoader(workspace_id="default", root=root))
    registry = _RecordingRegistry(ParserRegistry((MarkdownParser(),)))
    chunker = _RecordingChunker(DocumentChunker(OffsetTokenizer(), ChunkPolicy()))
    return IngestionService(loader=loader, registry=registry, chunker=chunker), loader, registry, chunker


def _index():
    from llama_index.core.vector_stores.simple import SimpleVectorStore

    return create_vector_index(
        storage_context=create_storage_context(vector_store=SimpleVectorStore()),
        embed_model=MockEmbedding(embed_dim=1024),
    )


def test_index_prepared_source_publishes_snapshot_chunks_without_reload_or_rechunk(
    tmp_path: Path, monkeypatch,
) -> None:
    source = tmp_path / "guide.md"
    source.write_text("# Guide\nText\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, loader, registry, chunker = _build_service(tmp_path)

    snapshot = service.prepare("guide.md")
    assert len(loader.load_calls) == 1
    assert len(registry.resolve_calls) == 1
    assert len(chunker.chunk_calls) == 1

    captured: list[MarkdownChunk] = []
    real_adapter = markdown_chunk_to_text_node

    def spy_adapter(chunk: MarkdownChunk):
        captured.append(chunk)
        return real_adapter(chunk)

    monkeypatch.setattr(document_indexing, "markdown_chunk_to_text_node", spy_adapter)

    repository = _RecordingRepository()
    store = _RecordingStore()
    results = index_prepared_source(
        snapshot=snapshot,
        identity=CollectionIdentity(),
        repository=cast(object, repository),
        vector_store=cast(object, store),
        index=cast(VectorStoreIndex, _index()),
    )

    # prepare ran exactly once total; the publisher must not re-invoke it.
    assert len(loader.load_calls) == 1
    assert len(registry.resolve_calls) == 1
    assert len(chunker.chunk_calls) == 1
    # the snapshot's single prepared document was published.
    assert len(results) == 1
    assert results[0].status == "indexed"
    assert results[0].chunk_count == 1
    # the projected chunk reached the vector write path unchanged.
    prepared = snapshot.prepared_documents[0]
    projected = to_markdown_chunk(prepared.chunks[0])
    assert len(captured) == 1
    assert captured[0].chunk_id == projected.chunk_id
    assert captured[0].text == projected.text
    assert captured[0].token_count == projected.token_count
    # the repository saw the snapshot's document identity, not a re-derived one.
    doc_id, src_path, content_hash = repository.begin_calls[0]
    assert doc_id == prepared.document.document_id
    assert src_path == snapshot.source.relative_path
    assert content_hash == prepared.document.content_hash
    assert repository.indexed_counts == [1]
    assert store.deleted == [prepared.document.document_id]


def test_index_prepared_source_is_unchanged_when_repository_reports_compatible_state(
    tmp_path: Path, monkeypatch,
) -> None:
    source = tmp_path / "guide.md"
    source.write_text("# Guide\nText\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, _loader, _registry, _chunker = _build_service(tmp_path)

    snapshot = service.prepare("guide.md")
    identity = CollectionIdentity()
    compatible_state = IndexState(
        document_id=snapshot.prepared_documents[0].document.document_id,
        content_hash=snapshot.prepared_documents[0].document.content_hash,
        chunking_policy_version=identity.chunking_policy_version,
        collection_name=identity.name,
        embedding_model=identity.embedding_model,
        embedding_dimension=identity.embedding_dimension,
        status="indexed",
    )
    repository = _RecordingRepository(prior_state=compatible_state)
    store = _RecordingStore()

    results = index_prepared_source(
        snapshot=snapshot,
        identity=identity,
        repository=cast(object, repository),
        vector_store=cast(object, store),
        index=cast(VectorStoreIndex, _index()),
    )

    assert len(results) == 1
    assert results[0].status == "unchanged"
    assert store.deleted == []  # no delete-before-insert on the unchanged path
    assert repository.indexed_counts == []
