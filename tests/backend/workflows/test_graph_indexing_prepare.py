"""Spy tests proving the graph publisher consumes one PreparedSourceSnapshot.

Pins implement.md step 5 item 4b (graph publisher rewiring) for the graph path:
`index_prepared_source` in `graph_indexing` must publish every prepared
document in a `PreparedSourceSnapshot` by projecting its `Chunk` instances
to the legacy `MarkdownChunk` shape and delegating to the legacy
`index_graph_document` helper, without re-loading, re-parsing or re-chunking
the source. Production composition wiring of `IngestionService` into
`build_graph_dependencies` remains deferred to a later session, mirroring how
the direct publisher rewiring (item 4a) landed without composition wiring.

These tests combine the `test_document_indexing_prepare.py` recording-service
pattern (a recording `IngestionService` proves `prepare` runs
load/resolve/chunk each exactly once) with the `test_graph_indexing.py` fake
repository/stores/embedding/extractor pattern (the projected chunks reach the
extraction, embedding and vector-write paths with the snapshot's identities).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import cast

from backend.chunkers.document_chunker import ChunkPolicy, DocumentChunker, TokenizedText
from backend.loaders import markdown_source
from backend.loaders.source_file import SourceFileLoader
from backend.parsers.markdown_parser import MarkdownParser
from backend.parsers.registry import ParserRegistry
from backend.persistence.graph_repository import (
    ActiveDocumentState,
    GenerationSnapshot,
    LeaseGrant,
)
from backend.vector_store.contracts import (
    VectorCollectionIdentity,
    VectorRecord,
    VectorSearchResult,
)
from backend.workflows.graph_extraction import ChunkGraphExtraction
from backend.workflows.graph_indexing import index_prepared_source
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


class _RecordingGraphRepository:
    """Graph repository spy: captures the document identity offered to the
    generation lifecycle so the test can prove the snapshot's identity (not a
    re-derived one) reaches the SQL boundary."""

    workspace_id = "default"

    def __init__(self) -> None:
        self.current_state_calls: list[str] = []
        self.begin_kwargs: dict[str, object] = {}
        self.events: list[str] = []

    async def current_document_state(self, document_id: str) -> ActiveDocumentState:
        self.current_state_calls.append(document_id)
        return ActiveDocumentState(None, None, None, None)

    async def acquire_document_lease(self, **_: object) -> LeaseGrant:
        self.events.append("lease")
        from datetime import datetime, timezone

        return LeaseGrant("doc", "worker", 1, datetime.now(timezone.utc))

    async def begin_generation(self, **kwargs: object) -> GenerationSnapshot:
        self.events.append("begin")
        self.begin_kwargs = kwargs
        return GenerationSnapshot("generation", "doc", "PREPARING", 1, False)

    async def store_chunks(self, **_: object) -> None:
        self.events.append("chunks")

    async def document_graph_ids(self, _: str) -> tuple[set[str], set[str]]:
        return set(), set()

    async def document_chunk_ids(self, _: str) -> set[str]:
        return set()

    async def active_entity_evidence(self, **_: object) -> tuple[()]:
        return ()

    async def active_relation_evidence(self, **_: object) -> tuple[()]:
        return ()

    async def stage_graph_data(self, **_: object) -> None:
        self.events.append("graph")

    async def transition_generation(
        self, *, generation: GenerationSnapshot, **_: object
    ) -> GenerationSnapshot:
        self.events.append("vector_written")
        from dataclasses import replace

        return replace(generation, state="VECTOR_WRITTEN")

    async def publish_generation(
        self, *, generation: GenerationSnapshot, pointers: object, **_: object
    ) -> GenerationSnapshot:
        self.events.append("published")
        from dataclasses import replace

        return replace(generation, state="COMMITTED")

    async def mark_generation_failed(self, *, error_code: str, **_: object) -> None:  # pragma: no cover
        pass

    async def release_document_lease(self, _: LeaseGrant) -> bool:
        self.events.append("released")
        return True


class _FakeStore:
    def __init__(self, kind: str) -> None:
        self.identity = VectorCollectionIdentity(f"{kind}-v1", kind)  # type: ignore[arg-type]
        self.records: list[VectorRecord] = []
        self.events: list[str] = []

    async def upsert(self, records) -> None:
        self.records.extend(records)
        self.events.append("upsert")

    async def get_by_ids(self, **_: object):
        return tuple(
            VectorSearchResult(record.record_id, record.physical_id, 1.0, {})
            for record in self.records
        )

    async def flush(self) -> None:
        self.events.append("flush")


class _FakeEmbedding:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    async def embed_texts(self, *, texts):
        self.calls.append(tuple(texts))
        return tuple([0.0] * 1024 for _ in texts)


class _RecordingExtractor:
    """Extractor spy: records the chunk_id/text offered to extraction so the
    test can prove the snapshot's projected chunks (not re-derived ones) reach
    the extraction path."""

    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []

    async def extract(self, *, chunk_id: str, text: str) -> ChunkGraphExtraction:
        self.calls.append({"chunk_id": chunk_id, "text": text})
        return ChunkGraphExtraction.model_validate(
            {
                "entities": [
                    {"name": "Azure", "entity_type": "platform", "description": "Cloud", "evidence": "Azure"},
                ],
                "relations": [],
            }
        )


def _build_service(root: Path) -> tuple[
    IngestionService, _RecordingLoader, _RecordingRegistry, _RecordingChunker
]:
    loader = _RecordingLoader(SourceFileLoader(workspace_id="default", root=root))
    registry = _RecordingRegistry(ParserRegistry((MarkdownParser(),)))
    chunker = _RecordingChunker(DocumentChunker(OffsetTokenizer(), ChunkPolicy()))
    return IngestionService(loader=loader, registry=registry, chunker=chunker), loader, registry, chunker


def test_index_prepared_source_publishes_snapshot_through_graph_publisher_without_reload_or_rechunk(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "guide.md"
    source.write_text("# Guide\nText\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, loader, registry, chunker = _build_service(tmp_path)

    snapshot = service.prepare("guide.md")
    assert len(loader.load_calls) == 1
    assert len(registry.resolve_calls) == 1
    assert len(chunker.chunk_calls) == 1

    repository = _RecordingGraphRepository()
    chunk_store, entity_store, relation_store = (
        _FakeStore("chunk"),
        _FakeStore("entity"),
        _FakeStore("relation"),
    )
    embedding = _FakeEmbedding()
    extractor = _RecordingExtractor()

    async def summarize(_: str, __: str, values) -> str:
        return "\n".join(values)

    async def scenario() -> tuple:
        return await index_prepared_source(
            snapshot=snapshot,
            repository=cast(object, repository),
            chunk_store=cast(object, chunk_store),
            entity_store=cast(object, entity_store),
            relation_store=cast(object, relation_store),
            embedding=embedding,
            extractor=extractor,
            summarize=summarize,
            owner_id="worker",
        )

    results = asyncio.run(scenario())

    # prepare not re-invoked by the graph publisher.
    assert len(loader.load_calls) == 1
    assert len(registry.resolve_calls) == 1
    assert len(chunker.chunk_calls) == 1

    prepared = snapshot.prepared_documents[0]
    projected_chunks = [to_markdown_chunk(chunk) for chunk in prepared.chunks]
    assert len(projected_chunks) == 1

    # the extractor saw the projected chunk identity/text, not a re-derived one.
    assert len(extractor.calls) == len(projected_chunks)
    for call, projected in zip(extractor.calls, projected_chunks, strict=True):
        assert call["chunk_id"] == projected.chunk_id
        assert call["text"] == projected.text

    # the embedding batch included the projected chunk text.
    assert embedding.calls
    embedded_texts = [text for batch in embedding.calls for text in batch]
    assert projected_chunks[0].text in embedded_texts

    # the chunk vector write received the projected chunk record.
    assert [len(store.records) for store in (chunk_store, entity_store, relation_store)] == [1, 1, 0]
    written_chunk = chunk_store.records[0]
    assert isinstance(written_chunk, VectorRecord)
    assert written_chunk.record_id == projected_chunks[0].chunk_id
    assert written_chunk.workspace_id == repository.workspace_id

    # the repository saw the snapshot's document identity, not a re-derived one.
    assert repository.current_state_calls == [prepared.document.document_id]
    assert repository.begin_kwargs["source_path"] == snapshot.source.relative_path
    assert repository.begin_kwargs["content_hash"] == prepared.document.content_hash
    assert repository.begin_kwargs["chunking_policy_version"] == snapshot.chunking_policy_identity
    assert repository.begin_kwargs["collection_identity"]  # derived from the three stores

    assert len(results) == 1
    assert results[0].status == "indexed"
    assert results[0].chunk_count == len(projected_chunks)
    assert results[0].entity_count == 1
    assert results[0].relation_count == 0
    assert repository.events == [
        "lease",
        "begin",
        "chunks",
        "graph",
        "vector_written",
        "published",
        "released",
    ]


def test_index_prepared_source_routes_empty_snapshot_through_graph_publisher_without_extraction(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "empty.md"
    source.write_text("   \n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, loader, registry, chunker = _build_service(tmp_path)

    snapshot = service.prepare("empty.md")
    assert len(loader.load_calls) == 1
    assert len(registry.resolve_calls) == 1
    assert len(chunker.chunk_calls) == 1
    assert len(snapshot.prepared_documents) == 1
    assert snapshot.prepared_documents[0].chunks == ()

    repository = _RecordingGraphRepository()
    chunk_store, entity_store, relation_store = (
        _FakeStore("chunk"),
        _FakeStore("entity"),
        _FakeStore("relation"),
    )
    embedding = _FakeEmbedding()
    extractor = _RecordingExtractor()

    async def summarize(_: str, __: str, values) -> str:
        return "\n".join(values)

    async def scenario() -> tuple:
        return await index_prepared_source(
            snapshot=snapshot,
            repository=cast(object, repository),
            chunk_store=cast(object, chunk_store),
            entity_store=cast(object, entity_store),
            relation_store=cast(object, relation_store),
            embedding=embedding,
            extractor=extractor,
            summarize=summarize,
            owner_id="worker",
        )

    results = asyncio.run(scenario())

    # no chunks means no extraction, no embedding, no vector writes.
    assert extractor.calls == []
    assert embedding.calls == []
    assert chunk_store.records == []
    assert entity_store.records == []
    assert relation_store.records == []

    assert len(results) == 1
    assert results[0].status == "indexed"
    assert results[0].chunk_count == 0
    assert results[0].entity_count == 0
    assert results[0].relation_count == 0
    assert repository.begin_kwargs["chunking_policy_version"] == snapshot.chunking_policy_identity
