"""Prepared-source graph publication tests.

The publisher consumes the shared snapshot without reloading or rechunking and
commits all prepared documents through one source generation.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import cast

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import select

from backend.chunkers.document_chunker import ChunkPolicy, DocumentChunker, TokenizedText
from backend.core.documents import (
    Chunk,
    ParsedDocument,
    PreparedDocument,
    PreparedSourceSnapshot,
    SourceFile,
    SourceSpan,
    TextBlock,
)
from backend.core.graph import entity_logical_id, stable_hash
from backend.loaders import markdown_source
from backend.loaders.source_file import SourceFileLoader
from backend.parsers.markdown_parser import MarkdownParser
from backend.parsers.registry import ParserRegistry
from backend.persistence.graph_repository import (
    ActiveSourceState,
    AsyncGraphRepository,
    GraphPointerBaseline,
    SourceLeaseConflictError,
    SourceGenerationSnapshot,
    SourceLeaseGrant,
)
from backend.persistence.models import EntityRevision, VectorPointer
from backend.vector_store.contracts import (
    VectorCollectionIdentity,
    VectorRecord,
    VectorSearchResult,
)
from backend.workflows.graph_extraction import ChunkGraphExtraction
from backend.workflows.graph_indexing import GraphIndexingResult, index_prepared_source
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
    """Capture the source identity offered to the generation lifecycle."""

    workspace_id = "default"

    def __init__(self) -> None:
        self.current_state_calls: list[str] = []
        self.begin_kwargs: dict[str, object] = {}
        self.events: list[str] = []
        self.failure_codes: list[str] = []
        self.release_error: Exception | None = None
        self.renewals = 0

    async def current_source_state(self, source_id: str) -> ActiveSourceState:
        self.current_state_calls.append(source_id)
        return ActiveSourceState(None, None, None, None, None, None, None)

    async def acquire_source_lease(self, **kwargs: object) -> SourceLeaseGrant:
        self.events.append("lease")
        ttl = cast(timedelta, kwargs["ttl"])
        return SourceLeaseGrant(
            str(kwargs["source_id"]),
            "worker",
            1,
            datetime.now(timezone.utc) + ttl,
        )

    async def renew_source_lease(
        self, grant: SourceLeaseGrant, *, ttl: timedelta
    ) -> SourceLeaseGrant:
        self.renewals += 1
        self.events.append("renewed")
        return replace(grant, expires_at=datetime.now(timezone.utc) + ttl)

    async def begin_source_generation(self, **kwargs: object) -> SourceGenerationSnapshot:
        self.events.append("begin")
        self.begin_kwargs = kwargs
        grant = cast(SourceLeaseGrant, kwargs["grant"])
        return SourceGenerationSnapshot("source-generation", grant.source_id, "PREPARING", 1, False)

    async def stage_source_chunks(self, **_: object) -> None:
        self.events.append("chunks")

    async def stage_source_documents(self, **_: object) -> None:
        self.events.append("documents")

    async def source_owned_graph_ids(self, _: str) -> tuple[set[str], set[str]]:
        return set(), set()

    async def source_owned_chunk_ids(self, _: str) -> set[str]:
        return set()

    async def active_entity_evidence(self, **_: object) -> tuple[()]:
        return ()

    async def active_relation_evidence(self, **_: object) -> tuple[()]:
        return ()

    async def graph_pointer_baseline(
        self, *, entity_ids: tuple[str, ...], relation_ids: tuple[str, ...]
    ) -> tuple[GraphPointerBaseline, ...]:
        return (
            *(
                GraphPointerBaseline("entity", logical_id, None, None, None, None)
                for logical_id in sorted(entity_ids)
            ),
            *(
                GraphPointerBaseline("relation", logical_id, None, None, None, None)
                for logical_id in sorted(relation_ids)
            ),
        )

    async def stage_source_graph_data(self, **_: object) -> None:
        self.events.append("graph")

    async def stage_source_vector_manifest(self, **_: object) -> None:
        self.events.append("manifest")

    async def transition_source_generation(
        self, *, generation: SourceGenerationSnapshot, **_: object
    ) -> SourceGenerationSnapshot:
        self.events.append("vector_written")
        from dataclasses import replace

        return replace(generation, state="VECTOR_WRITTEN")

    async def publish_source_generation(
        self, *, generation: SourceGenerationSnapshot, pointers: object, **_: object
    ) -> SourceGenerationSnapshot:
        self.events.append("published")
        from dataclasses import replace

        return replace(generation, state="COMMITTED")

    async def mark_source_generation_failed(self, *, error_code: str, **_: object) -> None:
        self.failure_codes.append(error_code)

    async def release_source_lease(self, _: SourceLeaseGrant) -> bool:
        self.events.append("released")
        if self.release_error is not None:
            raise self.release_error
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


class _InjectedCrash(BaseException):
    pass


class _CrashingStore(_FakeStore):
    crash_on_upsert = False

    async def upsert(self, records) -> None:
        if self.crash_on_upsert:
            raise _InjectedCrash
        await super().upsert(records)


class _FakeEmbedding:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    async def embed_texts(self, *, texts):
        self.calls.append(tuple(texts))
        return tuple([0.0] * 1024 for _ in texts)


class _CancellingEmbedding:
    async def embed_texts(self, *, texts):
        raise asyncio.CancelledError


class _StaticSourceLoader:
    def __init__(self, source: SourceFile) -> None:
        self.source = source
        self.calls: list[str] = []

    def load(self, source_locator: str) -> SourceFile:
        self.calls.append(source_locator)
        return self.source


class _PdfParser:
    parser_id = "fake-pdf"
    parser_version = "fake-pdf-v1"
    supported_media_types = ("application/pdf",)
    supported_extensions = (".pdf",)

    def parse(self, source: SourceFile) -> tuple[ParsedDocument, ...]:
        text = "Page one text."
        span = SourceSpan(
            source_id=source.source_id,
            relative_locator=source.relative_path,
            page_number=1,
        )
        block = TextBlock("pdf-block", 0, "prose", text, (), (span,))
        return (
            ParsedDocument(
                document_id="pdf-document",
                source_id=source.source_id,
                logical_key="page-document",
                parser_id=self.parser_id,
                parser_version=self.parser_version,
                content_hash=source.content_hash,
                blocks=(block,),
                source_boundaries=tuple(range(len(text) + 1)),
                title="PDF title",
            ),
        )


class _PdfChunker:
    policy_version = "fake-pdf-chunker-v1"

    def chunk(
        self,
        parsed_document: ParsedDocument,
        *,
        source_path: str,
        source_version: str,
    ) -> tuple[Chunk, ...]:
        block = parsed_document.blocks[0]
        return (
            Chunk(
                document_id=parsed_document.document_id,
                chunk_id="pdf-chunk",
                chunk_index=0,
                text=block.text,
                source_path=source_path,
                content_hash=parsed_document.content_hash,
                chunking_policy_version=self.policy_version,
                token_count=3,
                heading_path=(),
                start_offset=0,
                end_offset=len(block.text),
                source_id=parsed_document.source_id,
                source_version=source_version,
                contributing_block_ids=(block.block_id,),
                spans=block.spans,
            ),
        )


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
                    {
                        "name": "Azure",
                        "entity_type": "platform",
                        "description": "Cloud",
                        "evidence": "Azure",
                    },
                ],
                "relations": [],
            }
        )


class _EmptyExtractor:
    async def extract(self, *, chunk_id: str, text: str) -> ChunkGraphExtraction:
        return ChunkGraphExtraction()


class _BlockingEmbedding(_FakeEmbedding):
    def __init__(self, expected_calls: int) -> None:
        super().__init__()
        self._expected_calls = expected_calls
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def embed_texts(self, *, texts):
        self.calls.append(tuple(texts))
        if len(self.calls) >= self._expected_calls:
            self.started.set()
        await self.release.wait()
        return tuple([0.0] * 1024 for _ in texts)


def _upgrade(database_url: str) -> None:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


def _build_service(
    root: Path,
) -> tuple[IngestionService, _RecordingLoader, _RecordingRegistry, _RecordingChunker]:
    loader = _RecordingLoader(SourceFileLoader(workspace_id="default", root=root))
    registry = _RecordingRegistry(ParserRegistry((MarkdownParser(),)))
    chunker = _RecordingChunker(DocumentChunker(OffsetTokenizer(), ChunkPolicy()))
    return (
        IngestionService(loader=loader, registry=registry, chunker=chunker),
        loader,
        registry,
        chunker,
    )


def _as_two_document_snapshot(
    snapshot: PreparedSourceSnapshot,
) -> PreparedSourceSnapshot:
    first = snapshot.prepared_documents[0]
    second_document_id = f"{first.document.document_id}:secondary"
    block_ids = {block.block_id: f"{block.block_id}:secondary" for block in first.document.blocks}
    second = PreparedDocument(
        document=replace(
            first.document,
            document_id=second_document_id,
            logical_key=f"{first.document.logical_key}:secondary",
            blocks=tuple(
                replace(block, block_id=block_ids[block.block_id])
                for block in first.document.blocks
            ),
        ),
        chunks=tuple(
            replace(
                chunk,
                document_id=second_document_id,
                chunk_id=f"{chunk.chunk_id}:secondary",
                contributing_block_ids=tuple(
                    block_ids[block_id] for block_id in chunk.contributing_block_ids
                ),
            )
            for chunk in first.chunks
        ),
    )
    return replace(snapshot, prepared_documents=(first, second))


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
    shared_chunks = prepared.chunks
    assert len(shared_chunks) == 1

    # The extractor saw the shared chunk identity/text, not a re-derived one.
    assert len(extractor.calls) == len(shared_chunks)
    for call, shared in zip(extractor.calls, shared_chunks, strict=True):
        assert call["chunk_id"] == shared.chunk_id
        assert call["text"] == shared.text

    # The embedding batch included the shared chunk text.
    assert embedding.calls
    embedded_texts = [text for batch in embedding.calls for text in batch]
    assert shared_chunks[0].text in embedded_texts

    # The chunk vector write received the shared chunk record.
    assert [len(store.records) for store in (chunk_store, entity_store, relation_store)] == [
        1,
        1,
        0,
    ]
    written_chunk = chunk_store.records[0]
    assert isinstance(written_chunk, VectorRecord)
    assert written_chunk.record_id == shared_chunks[0].chunk_id
    assert written_chunk.workspace_id == repository.workspace_id
    assert written_chunk.metadata["source_generation_id"] == "source-generation"

    # The repository saw the snapshot's source identity and exact parser policy.
    assert repository.current_state_calls == [snapshot.source.source_id]
    assert repository.begin_kwargs["relative_path"] == snapshot.source.relative_path
    assert repository.begin_kwargs["content_hash"] == snapshot.source.content_hash
    assert repository.begin_kwargs["chunking_policy_identity"] == snapshot.chunking_policy_identity
    assert repository.begin_kwargs["collection_identity"]  # derived from the three stores

    assert len(results) == 1
    assert results[0].status == "indexed"
    assert results[0].chunk_count == len(shared_chunks)
    assert results[0].entity_count == 1
    assert results[0].relation_count == 0
    assert repository.events == [
        "lease",
        "begin",
        "documents",
        "chunks",
        "graph",
        "manifest",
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
    assert repository.begin_kwargs["chunking_policy_identity"] == snapshot.chunking_policy_identity


def test_non_markdown_parser_reaches_shared_publisher_without_legacy_projection() -> None:
    source = SourceFile(
        workspace_id="default",
        source_id="pdf-source",
        file_name="report.pdf",
        relative_path="report.pdf",
        media_type="application/pdf",
        content=b"%PDF-fake",
        content_hash="pdf-content-hash",
        source_version="pdf-version-1",
    )
    loader = _StaticSourceLoader(source)
    service = IngestionService(
        loader=loader,
        registry=ParserRegistry((_PdfParser(),)),
        chunker=_PdfChunker(),
    )
    snapshot = service.prepare("report.pdf")
    repository = _RecordingGraphRepository()
    stores = (_FakeStore("chunk"), _FakeStore("entity"), _FakeStore("relation"))

    async def summarize(_: str, __: str, values) -> str:
        return "\n".join(values)

    async def scenario() -> tuple[GraphIndexingResult, ...]:
        return await index_prepared_source(
            snapshot=snapshot,
            repository=cast(object, repository),
            chunk_store=cast(object, stores[0]),
            entity_store=cast(object, stores[1]),
            relation_store=cast(object, stores[2]),
            embedding=_FakeEmbedding(),
            extractor=_EmptyExtractor(),
            summarize=summarize,
            owner_id="pdf-worker",
        )

    results = asyncio.run(scenario())

    assert loader.calls == ["report.pdf"]
    assert results[0].document_id == "pdf-document"
    assert stores[0].records[0].metadata["document_id"] == "pdf-document"
    assert '"page_number":1' in str(stores[0].records[0].metadata["spans"])
    assert repository.begin_kwargs["parser_id"] == "fake-pdf"
    assert repository.begin_kwargs["media_type"] == "application/pdf"


def test_source_publication_cancellation_records_failure_and_releases_lease(
    tmp_path: Path,
    monkeypatch,
) -> None:
    (tmp_path / "cancel.md").write_text("# Cancel\nText.\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, _loader, _registry, _chunker = _build_service(tmp_path)
    snapshot = service.prepare("cancel.md")
    repository = _RecordingGraphRepository()
    stores = (_FakeStore("chunk"), _FakeStore("entity"), _FakeStore("relation"))

    async def summarize(_: str, __: str, values) -> str:
        return "\n".join(values)

    async def scenario() -> None:
        with pytest.raises(asyncio.CancelledError):
            await index_prepared_source(
                snapshot=snapshot,
                repository=cast(object, repository),
                chunk_store=cast(object, stores[0]),
                entity_store=cast(object, stores[1]),
                relation_store=cast(object, stores[2]),
                embedding=cast(object, _CancellingEmbedding()),
                extractor=_EmptyExtractor(),
                summarize=summarize,
                owner_id="cancel-worker",
            )

    asyncio.run(scenario())

    assert repository.failure_codes == ["CancelledError"]
    assert repository.events[-1] == "released"


def test_source_publication_renews_lease_during_long_vector_work(
    tmp_path: Path,
    monkeypatch,
) -> None:
    (tmp_path / "renew.md").write_text("# Renew\nText.\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, _loader, _registry, _chunker = _build_service(tmp_path)
    snapshot = service.prepare("renew.md")
    repository = _RecordingGraphRepository()
    stores = (_FakeStore("chunk"), _FakeStore("entity"), _FakeStore("relation"))
    embedding = _BlockingEmbedding(expected_calls=1)

    async def summarize(_: str, __: str, values) -> str:
        return "\n".join(values)

    async def scenario() -> tuple[GraphIndexingResult, ...]:
        task = asyncio.create_task(
            index_prepared_source(
                snapshot=snapshot,
                repository=cast(object, repository),
                chunk_store=cast(object, stores[0]),
                entity_store=cast(object, stores[1]),
                relation_store=cast(object, stores[2]),
                embedding=embedding,
                extractor=_EmptyExtractor(),
                summarize=summarize,
                owner_id="renew-worker",
                source_lease_ttl=timedelta(milliseconds=100),
                source_lease_renew_interval_seconds=0.01,
            )
        )
        await asyncio.wait_for(embedding.started.wait(), timeout=1)
        for _ in range(20):
            if repository.renewals:
                break
            await asyncio.sleep(0.01)
        embedding.release.set()
        return await task

    results = asyncio.run(scenario())

    assert results[0].status == "indexed"
    assert repository.renewals >= 1
    assert repository.events[-1] == "released"


def test_committed_publication_survives_source_lease_release_failure(
    tmp_path: Path,
    monkeypatch,
) -> None:
    (tmp_path / "release.md").write_text("# Release\nText.\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, _loader, _registry, _chunker = _build_service(tmp_path)
    snapshot = service.prepare("release.md")
    repository = _RecordingGraphRepository()
    repository.release_error = RuntimeError("release unavailable")
    stores = (_FakeStore("chunk"), _FakeStore("entity"), _FakeStore("relation"))

    async def summarize(_: str, __: str, values) -> str:
        return "\n".join(values)

    async def scenario() -> tuple[GraphIndexingResult, ...]:
        return await index_prepared_source(
            snapshot=snapshot,
            repository=cast(object, repository),
            chunk_store=cast(object, stores[0]),
            entity_store=cast(object, stores[1]),
            relation_store=cast(object, stores[2]),
            embedding=_FakeEmbedding(),
            extractor=_EmptyExtractor(),
            summarize=summarize,
            owner_id="release-worker",
        )

    results = asyncio.run(scenario())

    assert results[0].status == "indexed"
    assert "published" in repository.events
    assert repository.events[-1] == "released"


def test_index_prepared_source_commits_one_active_source_generation(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "source.md"
    source.write_text("# Source\nAzure uses OAuth.\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, _loader, _registry, _chunker = _build_service(tmp_path)
    snapshot = service.prepare("source.md")

    database_url = f"sqlite:///{tmp_path / 'source_graph.sqlite3'}"
    _upgrade(database_url)
    repository = AsyncGraphRepository(database_url)
    chunk_store, entity_store, relation_store = (
        _FakeStore("chunk"),
        _FakeStore("entity"),
        _FakeStore("relation"),
    )
    embedding = _FakeEmbedding()
    extractor = _RecordingExtractor()

    async def summarize(_: str, __: str, values) -> str:
        return "\n".join(values)

    async def scenario() -> None:
        try:
            results = await index_prepared_source(
                snapshot=snapshot,
                repository=repository,
                chunk_store=cast(object, chunk_store),
                entity_store=cast(object, entity_store),
                relation_store=cast(object, relation_store),
                embedding=embedding,
                extractor=extractor,
                summarize=summarize,
                owner_id="source-worker",
            )
            assert len(results) == 1
            assert results[0].status == "indexed"
            state = await repository.current_source_state(snapshot.source.source_id)
            assert state.status == "indexed"
            assert state.source_version == snapshot.source.source_version
            summary = await repository.get_source_summary(snapshot.source.source_id)
            assert summary is not None
            assert summary.relative_path == snapshot.source.relative_path
            assert summary.chunk_count == sum(
                len(prepared.chunks) for prepared in snapshot.prepared_documents
            )
            assert await repository.list_sources() == (summary,)
            active = await repository.get_active_chunks(
                tuple(
                    chunk.chunk_id
                    for prepared in snapshot.prepared_documents
                    for chunk in prepared.chunks
                )
            )
            assert [chunk.text for chunk in active] == [
                chunk.text for prepared in snapshot.prepared_documents for chunk in prepared.chunks
            ]
            assert chunk_store.records
            source_generation_ids = {
                record.metadata.get("source_generation_id") for record in chunk_store.records
            }
            assert len(source_generation_ids) == 1
            assert None not in source_generation_ids

            record_counts = tuple(
                len(store.records) for store in (chunk_store, entity_store, relation_store)
            )
            embedding_call_count = len(embedding.calls)
            extraction_call_count = len(extractor.calls)
            unchanged = await index_prepared_source(
                snapshot=snapshot,
                repository=repository,
                chunk_store=cast(object, chunk_store),
                entity_store=cast(object, entity_store),
                relation_store=cast(object, relation_store),
                embedding=embedding,
                extractor=extractor,
                summarize=summarize,
                owner_id="source-worker-unchanged",
            )
            assert [result.status for result in unchanged] == ["unchanged"]
            assert [result.generation_id for result in unchanged] == [None]
            assert (
                tuple(len(store.records) for store in (chunk_store, entity_store, relation_store))
                == record_counts
            )
            assert len(embedding.calls) == embedding_call_count
            assert len(extractor.calls) == extraction_call_count

            chunk_ids = tuple(
                chunk.chunk_id
                for prepared in snapshot.prepared_documents
                for chunk in prepared.chunks
            )
            deleted = await index_prepared_source(
                snapshot=snapshot,
                repository=repository,
                chunk_store=cast(object, chunk_store),
                entity_store=cast(object, entity_store),
                relation_store=cast(object, relation_store),
                embedding=embedding,
                extractor=extractor,
                summarize=summarize,
                owner_id="source-worker-delete",
                tombstone=True,
            )
            assert [result.status for result in deleted] == ["deleted"]
            assert [result.chunk_count for result in deleted] == [0]
            assert (await repository.current_source_state(snapshot.source.source_id)).status == (
                "deleted"
            )
            assert await repository.get_active_chunks(chunk_ids) == ()
            deleted_summary = await repository.get_source_summary(snapshot.source.source_id)
            assert deleted_summary is not None
            assert deleted_summary.chunk_count == 0
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_two_document_source_crash_keeps_prior_generation_and_cursor(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "multi.md"
    source.write_text("# Baseline\nAzure uses OAuth.\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, _loader, _registry, _chunker = _build_service(tmp_path)
    baseline = _as_two_document_snapshot(service.prepare("multi.md"))

    database_url = f"sqlite:///{tmp_path / 'source_graph_crash.sqlite3'}"
    _upgrade(database_url)
    chunk_store = _FakeStore("chunk")
    entity_store = _CrashingStore("entity")
    relation_store = _FakeStore("relation")
    embedding = _FakeEmbedding()
    extractor = _RecordingExtractor()

    async def summarize(_: str, __: str, values) -> str:
        return "\n".join(values)

    async def scenario() -> None:
        repository = AsyncGraphRepository(database_url)
        try:
            baseline_results = await index_prepared_source(
                snapshot=baseline,
                repository=repository,
                chunk_store=cast(object, chunk_store),
                entity_store=cast(object, entity_store),
                relation_store=cast(object, relation_store),
                embedding=embedding,
                extractor=extractor,
                summarize=summarize,
                owner_id="source-worker-baseline",
            )
            assert len(baseline_results) == 2
            assert len({result.generation_id for result in baseline_results}) == 1
            baseline_chunk_ids = tuple(
                chunk.chunk_id
                for prepared in baseline.prepared_documents
                for chunk in prepared.chunks
            )
            baseline_active = await repository.get_active_chunks(baseline_chunk_ids)
            assert {chunk.chunk_id for chunk in baseline_active} == set(baseline_chunk_ids)

            source.write_text("# Replacement\nAzure uses OIDC.\n", encoding="utf-8")
            replacement = _as_two_document_snapshot(service.prepare("multi.md"))
            replacement_chunk_ids = tuple(
                chunk.chunk_id
                for prepared in replacement.prepared_documents
                for chunk in prepared.chunks
            )
            assert set(replacement_chunk_ids).isdisjoint(baseline_chunk_ids)

            entity_store.crash_on_upsert = True
            try:
                await index_prepared_source(
                    snapshot=replacement,
                    repository=repository,
                    chunk_store=cast(object, chunk_store),
                    entity_store=cast(object, entity_store),
                    relation_store=cast(object, relation_store),
                    embedding=embedding,
                    extractor=extractor,
                    summarize=summarize,
                    owner_id="source-worker-replacement",
                )
            except _InjectedCrash:
                pass
            else:  # pragma: no cover - protects the failure injection itself
                raise AssertionError("The simulated process crash did not occur.")
        finally:
            await repository.close()

        restarted = AsyncGraphRepository(database_url)
        try:
            assert await restarted.recover_abandoned_source_generations() == 1
            state = await restarted.current_source_state(baseline.source.source_id)
            assert state.status == "indexed"
            assert state.source_version == baseline.source.source_version
            assert {
                chunk.chunk_id for chunk in await restarted.get_active_chunks(baseline_chunk_ids)
            } == set(baseline_chunk_ids)
            assert await restarted.get_active_chunks(replacement_chunk_ids) == ()
        finally:
            await restarted.close()

    asyncio.run(scenario())


def test_source_publication_serializes_same_source_but_allows_distinct_sources(
    tmp_path: Path, monkeypatch
) -> None:
    (tmp_path / "one.md").write_text("# One\nText.\n", encoding="utf-8")
    (tmp_path / "two.md").write_text("# Two\nText.\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, _loader, _registry, _chunker = _build_service(tmp_path)
    first_snapshot = service.prepare("one.md")
    second_snapshot = service.prepare("two.md")
    database_url = f"sqlite:///{tmp_path / 'source_graph_concurrency.sqlite3'}"
    _upgrade(database_url)
    repository = AsyncGraphRepository(database_url)
    stores = (_FakeStore("chunk"), _FakeStore("entity"), _FakeStore("relation"))
    extractor = _RecordingExtractor()

    async def summarize(_: str, __: str, values) -> str:
        return "\n".join(values)

    async def publish(snapshot, embedding, owner_id: str):
        return await index_prepared_source(
            snapshot=snapshot,
            repository=repository,
            chunk_store=cast(object, stores[0]),
            entity_store=cast(object, stores[1]),
            relation_store=cast(object, stores[2]),
            embedding=embedding,
            extractor=extractor,
            summarize=summarize,
            owner_id=owner_id,
        )

    async def scenario() -> None:
        try:
            same_source_embedding = _BlockingEmbedding(expected_calls=1)
            first = asyncio.create_task(
                publish(first_snapshot, same_source_embedding, "same-source-a")
            )
            await asyncio.wait_for(same_source_embedding.started.wait(), timeout=2)
            with pytest.raises(SourceLeaseConflictError):
                await publish(
                    first_snapshot,
                    _FakeEmbedding(),
                    "same-source-b",
                )
            same_source_embedding.release.set()
            await first

            (tmp_path / "one.md").write_text(
                "# One replacement\nNew text.\n",
                encoding="utf-8",
            )
            replacement_snapshot = service.prepare("one.md")
            distinct_embedding = _BlockingEmbedding(expected_calls=2)
            distinct_first = asyncio.create_task(
                publish(
                    replacement_snapshot,
                    distinct_embedding,
                    "distinct-source-a",
                )
            )
            distinct_second = asyncio.create_task(
                publish(second_snapshot, distinct_embedding, "distinct-source-b")
            )
            await asyncio.wait_for(distinct_embedding.started.wait(), timeout=2)
            distinct_embedding.release.set()
            first_result, second_result = await asyncio.gather(
                distinct_first,
                distinct_second,
            )
            assert len(distinct_embedding.calls) == 3
            assert len(extractor.calls) == 3
            assert first_result[0].status == "indexed"
            assert second_result[0].status == "indexed"
            assert (
                await repository.current_source_state(first_snapshot.source.source_id)
            ).status == "indexed"
            assert (
                await repository.current_source_state(second_snapshot.source.source_id)
            ).status == "indexed"
            azure_id = entity_logical_id("Azure")
            async with repository._sessions() as session:
                pointer = await session.scalar(
                    select(VectorPointer).where(
                        VectorPointer.workspace_id == repository.workspace_id,
                        VectorPointer.vector_kind == "entity",
                        VectorPointer.logical_id == azure_id,
                    )
                )
                assert pointer is not None
                revision = await session.scalar(
                    select(EntityRevision).where(
                        EntityRevision.workspace_id == repository.workspace_id,
                        EntityRevision.entity_pk
                        == stable_hash(f"{repository.workspace_id}\0{azure_id}"),
                        EntityRevision.aggregate_revision == pointer.aggregate_revision,
                    )
                )
                assert revision is not None
                assert revision.source_count == 2
        finally:
            same_source_embedding.release.set()
            await repository.close()

    asyncio.run(scenario())


def test_source_tombstone_republishes_graph_aggregate_from_remaining_source(
    tmp_path: Path, monkeypatch
) -> None:
    (tmp_path / "alpha.md").write_text("Azure alpha.\n", encoding="utf-8")
    (tmp_path / "beta.md").write_text("Azure beta.\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, _loader, _registry, _chunker = _build_service(tmp_path)
    alpha = service.prepare("alpha.md")
    beta = service.prepare("beta.md")
    database_url = f"sqlite:///{tmp_path / 'source_graph_shared_delete.sqlite3'}"
    _upgrade(database_url)
    repository = AsyncGraphRepository(database_url)
    stores = (_FakeStore("chunk"), _FakeStore("entity"), _FakeStore("relation"))
    embedding = _FakeEmbedding()

    async def summarize(_: str, __: str, values) -> str:
        return "\n".join(values)

    async def publish(snapshot, owner_id: str, *, tombstone: bool = False):
        return await index_prepared_source(
            snapshot=snapshot,
            repository=repository,
            chunk_store=cast(object, stores[0]),
            entity_store=cast(object, stores[1]),
            relation_store=cast(object, stores[2]),
            embedding=embedding,
            extractor=_RecordingExtractor(),
            summarize=summarize,
            owner_id=owner_id,
            tombstone=tombstone,
        )

    async def scenario() -> None:
        try:
            await publish(alpha, "alpha-index")
            await publish(beta, "beta-index")
            deleted = await publish(beta, "beta-delete", tombstone=True)
            assert deleted[0].status == "deleted"

            entity_id = entity_logical_id("Azure")
            alpha_chunk_id = alpha.prepared_documents[0].chunks[0].chunk_id
            assert await repository.source_chunk_ids(
                kind="entity",
                logical_ids=(entity_id,),
            ) == {entity_id: (alpha_chunk_id,)}
            latest_entity = stores[1].records[-1]
            assert latest_entity.record_id == entity_id
            assert await repository.active_physical_ids(
                kind="entity",
                physical_ids=(latest_entity.physical_id,),
            ) == {latest_entity.physical_id}

            deleted_alpha = await publish(alpha, "alpha-delete", tombstone=True)
            assert deleted_alpha[0].status == "deleted"
            assert (
                await repository.source_chunk_ids(
                    kind="entity",
                    logical_ids=(entity_id,),
                )
                == {}
            )
            assert (
                await repository.active_physical_ids(
                    kind="entity",
                    physical_ids=(latest_entity.physical_id,),
                )
                == set()
            )
        finally:
            await repository.close()

    asyncio.run(scenario())


def test_source_update_carries_shared_pointer_until_final_evidence_is_deleted(
    tmp_path: Path, monkeypatch
) -> None:
    (tmp_path / "alpha.md").write_text("Azure alpha.\n", encoding="utf-8")
    (tmp_path / "beta.md").write_text("Azure beta.\n", encoding="utf-8")
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    service, _loader, _registry, _chunker = _build_service(tmp_path)
    alpha = service.prepare("alpha.md")
    beta = service.prepare("beta.md")
    database_url = f"sqlite:///{tmp_path / 'source_graph_pointer_carry.sqlite3'}"
    _upgrade(database_url)
    repository = AsyncGraphRepository(database_url)
    stores = (_FakeStore("chunk"), _FakeStore("entity"), _FakeStore("relation"))
    embedding = _FakeEmbedding()

    async def summarize(_: str, __: str, values) -> str:
        return "\n".join(values)

    async def publish(snapshot, owner_id: str, *, extractor, tombstone: bool = False):
        return await index_prepared_source(
            snapshot=snapshot,
            repository=repository,
            chunk_store=cast(object, stores[0]),
            entity_store=cast(object, stores[1]),
            relation_store=cast(object, stores[2]),
            embedding=embedding,
            extractor=extractor,
            summarize=summarize,
            owner_id=owner_id,
            tombstone=tombstone,
        )

    async def scenario() -> None:
        try:
            await publish(alpha, "alpha-index", extractor=_RecordingExtractor())
            await publish(beta, "beta-index", extractor=_RecordingExtractor())

            (tmp_path / "beta.md").write_text("No graph beta v1.\n", encoding="utf-8")
            beta_without_entity_v1 = service.prepare("beta.md")
            await publish(
                beta_without_entity_v1,
                "beta-update-1",
                extractor=_EmptyExtractor(),
            )

            (tmp_path / "beta.md").write_text("No graph beta v2.\n", encoding="utf-8")
            beta_without_entity_v2 = service.prepare("beta.md")
            await publish(
                beta_without_entity_v2,
                "beta-update-2",
                extractor=_EmptyExtractor(),
            )

            entity_id = entity_logical_id("Azure")
            alpha_chunk_id = alpha.prepared_documents[0].chunks[0].chunk_id
            assert await repository.source_chunk_ids(
                kind="entity",
                logical_ids=(entity_id,),
            ) == {entity_id: (alpha_chunk_id,)}

            deleted_alpha = await publish(
                alpha,
                "alpha-delete",
                extractor=_EmptyExtractor(),
                tombstone=True,
            )
            assert deleted_alpha[0].status == "deleted"
            assert await repository.source_chunk_ids(
                kind="entity",
                logical_ids=(entity_id,),
            ) == {}
        finally:
            await repository.close()

    asyncio.run(scenario())
