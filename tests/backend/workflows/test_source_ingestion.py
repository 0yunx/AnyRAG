"""RED tests pinning the target IngestionService.prepare / snapshot contract.

Pin the ``Workflow and Publication`` contract from
``.trellis/tasks/07-24-unified-parser-core/design.md``: prepare is the only
parse/validate/chunk entry, returns an immutable aggregate, runs load→resolve
→parse→chunk once, supports a synthetic two-document Parser, accepts zero
documents, and rejects duplicate logical keys.

xfail(strict=True) + lazy imports keep collection green until the real domain
types (step 2 ``src/backend/core/documents.py``) and ``IngestionService.prepare``
(step 5 ``src/backend/workflows/source_ingestion.py``) land. Builders use the
REAL domain types so a correct implementation flips each test to
XPASS=FAILED and forces marker removal. Field construction is aligned to the
design.md field tables and may be retouched when step 2 makes signatures exact.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

RED_REASON = "RED: awaiting IngestionService.prepare implementation (implement.md step 5)"


def _types():
    from backend.core.documents import (
        ParsedDocument,
        PreparedSourceSnapshot,
        SourceFile,
        SourceSpan,
        TextBlock,
    )
    from backend.workflows.source_ingestion import IngestionService

    return (
        IngestionService,
        PreparedSourceSnapshot,
        SourceFile,
        ParsedDocument,
        TextBlock,
        SourceSpan,
    )


def _source_file(content: bytes = b"# Title\n\nbody\n") -> object:
    _Ing, _Snap, SourceFile, _Parsed, _Block, _Span = _types()
    return SourceFile(
        workspace_id="ws",
        source_id="src-1",
        file_name="doc.md",
        relative_path="doc.md",
        media_type="text/markdown",
        content=content,
        content_hash="c" * 64,
        source_version="c" * 64,
    )


def _span() -> object:
    _Ing, _Snap, _SourceFile, _Parsed, _Block, SourceSpan = _types()
    return SourceSpan(source_id="src-1", relative_locator="doc.md", start_offset=0, end_offset=1)


def _text_block(block_index: int = 0, text: str = "body") -> object:
    _Ing, _Snap, _SourceFile, _Parsed, TextBlock, _Span = _types()
    return TextBlock(
        block_id="b0",
        block_index=block_index,
        kind="prose",
        text=text,
        heading_path=(),
        spans=(_span(),),
    )


def _parsed_document(document_id: str, logical_key: str, blocks: tuple = ()) -> object:
    _Ing, _Snap, _SourceFile, ParsedDocument, _Block, _Span = _types()
    total = sum(len(b.text) for b in blocks)
    return ParsedDocument(
        document_id=document_id,
        source_id="src-1",
        logical_key=logical_key,
        title=None,
        parser_id="fake",
        parser_version="1",
        content_hash="c" * 64,
        blocks=blocks,
        source_boundaries=tuple(range(total + 1)),
    )


@dataclass
class _FakeChunker:
    chunks: tuple = ()
    calls: list = field(default_factory=list)

    def chunk(self, parsed_document):  # type: ignore[no-untyped-def]
        self.calls.append(parsed_document)
        return self.chunks


@dataclass
class _FakeParser:
    documents: tuple = ()
    calls: list = field(default_factory=list)
    parser_id: str = "fake"
    parser_version: str = "1"
    supported_media_types: tuple[str, ...] = ("text/markdown",)
    supported_extensions: tuple[str, ...] = (".md",)

    def parse(self, source):  # type: ignore[no-untyped-def]
        self.calls.append(source)
        return self.documents


@dataclass
class _RecordingLoader:
    calls: list = field(default_factory=list)

    def load(self, source_id):  # type: ignore[no-untyped-def]
        self.calls.append(source_id)
        return _source_file()


@dataclass
class _SingleParserRegistry:
    parser: object
    resolve_calls: list = field(default_factory=list)

    def resolve(self, source_file):  # type: ignore[no-untyped-def]
        self.resolve_calls.append(source_file)
        return self.parser


def _ingestion_service(parser, chunker):
    IngestionService, _Snap, _SourceFile, _Parsed, _Block, _Span = _types()
    loader = _RecordingLoader()
    registry = _SingleParserRegistry(parser)
    return IngestionService(loader=loader, registry=registry, chunker=chunker), loader, registry


@pytest.mark.xfail(strict=True, reason=RED_REASON)
def test_prepare_invokes_load_resolve_parse_chunk_exactly_once() -> None:
    _Ing, _Snap, _SourceFile, ParsedDocument, _Block, _Span = _types()
    parser = _FakeParser(documents=(_parsed_document("d1", "k1", blocks=(_text_block(),)),))
    chunker = _FakeChunker()
    service, loader, registry = _ingestion_service(parser, chunker)
    service.prepare("src-1")
    assert len(loader.calls) == 1
    assert len(registry.resolve_calls) == 1
    assert len(parser.calls) == 1
    assert len(chunker.calls) == 1


@pytest.mark.xfail(strict=True, reason=RED_REASON)
def test_prepare_returns_immutable_snapshot_bounded_to_the_source() -> None:
    IngestionService, PreparedSourceSnapshot, SourceFile, _Parsed, _Block, _Span = _types()
    parser = _FakeParser(documents=(_parsed_document("d1", "k1", blocks=(_text_block(),)),))
    chunker = _FakeChunker()
    service, _loader, _registry = _ingestion_service(parser, chunker)
    snapshot = service.prepare("src-1")
    assert isinstance(snapshot, PreparedSourceSnapshot)
    assert isinstance(snapshot.source, SourceFile)
    with pytest.raises(Exception):
        snapshot.source = _source_file(b"different")  # type: ignore[misc]


@pytest.mark.xfail(strict=True, reason=RED_REASON)
def test_prepare_two_logical_documents_preserve_parser_output_order() -> None:
    _Ing, _Snap, _SourceFile, _Parsed, _Block, _Span = _types()
    first = _parsed_document("d1", "k1", blocks=(_text_block(0, "a"),))
    second = _parsed_document("d2", "k2", blocks=(_text_block(0, "b"),))
    parser = _FakeParser(documents=(first, second))
    chunker = _FakeChunker()
    service, _loader, _registry = _ingestion_service(parser, chunker)
    snapshot = service.prepare("src-1")
    prepared = snapshot.prepared_documents
    assert [p.document.document_id for p in prepared] == ["d1", "d2"]


@pytest.mark.xfail(strict=True, reason=RED_REASON)
def test_prepare_zero_documents_is_valid() -> None:
    _Ing, _Snap, _SourceFile, _Parsed, _Block, _Span = _types()
    parser = _FakeParser(documents=())
    chunker = _FakeChunker()
    service, _loader, _registry = _ingestion_service(parser, chunker)
    snapshot = service.prepare("src-1")
    assert snapshot.prepared_documents == ()


@pytest.mark.xfail(strict=True, reason=RED_REASON)
def test_prepare_rejects_duplicate_logical_keys() -> None:
    _Ing, _Snap, _SourceFile, _Parsed, _Block, _Span = _types()
    parser = _FakeParser(
        documents=(
            _parsed_document("d1", "dup", blocks=(_text_block(0, "a"),)),
            _parsed_document("d2", "dup", blocks=(_text_block(0, "b"),)),
        )
    )
    chunker = _FakeChunker()
    service, _loader, _registry = _ingestion_service(parser, chunker)
    with pytest.raises(Exception):
        service.prepare("src-1")
