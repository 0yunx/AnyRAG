"""RED tests pinning the target IngestionService.prepare / snapshot contract.

Pin the ``Workflow and Publication`` contract from
``.trellis/tasks/07-24-unified-parser-core/design.md``: prepare is the only
parse/validate/chunk entry, returns an immutable aggregate, runs load→resolve
→parse→chunk once, supports a synthetic two-document Parser, accepts zero
documents, and rejects duplicate logical keys.

Builders use the REAL domain types so a correct implementation must keep
every test passing. Field construction is aligned to the design.md field
tables; the chunker signature matches ``DocumentChunker.chunk`` (source-level
``source_path`` / ``source_version`` kwargs plus a ``policy_version`` property).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import pytest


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


def _text_block(block_index: int = 0, text: str = "body", block_id: str = "b0") -> object:
    _Ing, _Snap, _SourceFile, _Parsed, TextBlock, _Span = _types()
    return TextBlock(
        block_id=block_id,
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
    chunks: tuple | None = None
    calls: list = field(default_factory=list)
    policy_version: str = "fake-policy-v1"

    def chunk(self, parsed_document, *, source_path, source_version):  # type: ignore[no-untyped-def]
        from backend.core.documents import Chunk

        self.calls.append(parsed_document)
        if self.chunks is not None:
            return self.chunks
        text = "".join(block.text for block in parsed_document.blocks)
        if not text.strip():
            return ()
        return (
            Chunk(
                document_id=parsed_document.document_id,
                chunk_id=f"{parsed_document.document_id}:chunk-0",
                chunk_index=0,
                text=text,
                source_path=source_path,
                content_hash=parsed_document.content_hash,
                chunking_policy_version=self.policy_version,
                token_count=1,
                heading_path=parsed_document.blocks[0].heading_path,
                start_offset=0,
                end_offset=len(text),
                source_id=parsed_document.source_id,
                source_version=source_version,
                contributing_block_ids=tuple(block.block_id for block in parsed_document.blocks),
                spans=tuple(span for block in parsed_document.blocks for span in block.spans),
            ),
        )


@dataclass
class _FormatAwareChunker(_FakeChunker):
    def policy_version_for(self, parser_id: str) -> str:
        return f"{self.policy_version}:{parser_id}"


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


def _ingestion_service(parser, chunker, parser_cache=None):
    IngestionService, _Snap, _SourceFile, _Parsed, _Block, _Span = _types()
    loader = _RecordingLoader()
    registry = _SingleParserRegistry(parser)
    return (
        IngestionService(
            loader=loader,
            registry=registry,
            chunker=chunker,
            parser_cache=parser_cache,
        ),
        loader,
        registry,
    )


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


def test_policy_identity_resolver_matches_the_prepared_snapshot() -> None:
    parser = _FakeParser(documents=(_parsed_document("d1", "k1", blocks=(_text_block(),)),))
    chunker = _FormatAwareChunker()
    service, _loader, _registry = _ingestion_service(parser, chunker)

    snapshot = service.prepare("src-1")

    assert service.policy_identity_for("fake") == "fake-policy-v1:fake"
    assert snapshot.chunking_policy_identity == "fake-policy-v1:fake"


def test_prepare_two_logical_documents_preserve_parser_output_order() -> None:
    _Ing, _Snap, _SourceFile, _Parsed, _Block, _Span = _types()
    first = _parsed_document("d1", "k1", blocks=(_text_block(0, "a"),))
    second = _parsed_document("d2", "k2", blocks=(_text_block(0, "b", "b1"),))
    parser = _FakeParser(documents=(first, second))
    chunker = _FakeChunker()
    service, _loader, _registry = _ingestion_service(parser, chunker)
    snapshot = service.prepare("src-1")
    prepared = snapshot.prepared_documents
    assert [p.document.document_id for p in prepared] == ["d1", "d2"]


def test_prepare_zero_documents_is_valid() -> None:
    _Ing, _Snap, _SourceFile, _Parsed, _Block, _Span = _types()
    parser = _FakeParser(documents=())
    chunker = _FakeChunker()
    service, _loader, _registry = _ingestion_service(parser, chunker)
    snapshot = service.prepare("src-1")
    assert snapshot.prepared_documents == ()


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


@dataclass
class _ByteCache:
    values: dict[str, bytes] = field(default_factory=dict)
    puts: list[tuple[str, int]] = field(default_factory=list)

    def get(self, key: str) -> bytes | None:
        return self.values.get(key)

    def put(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        self.values[key] = value
        self.puts.append((key, ttl_seconds))

    def close(self) -> None:
        return None


def test_parser_cache_reuses_parse_output_but_runs_current_chunker() -> None:
    from backend.cache.parser_cache import ParserResultCache

    parser = _FakeParser(documents=(_parsed_document("d1", "k1", blocks=(_text_block(),)),))
    chunker = _FakeChunker()
    backend = _ByteCache()
    cache = ParserResultCache(backend, "parser-cache-v1", 600, 1024 * 1024)
    service, _loader, _registry = _ingestion_service(parser, chunker, cache)

    first = service.prepare("src-1")
    second = service.prepare("src-1")

    assert first == second
    assert len(parser.calls) == 1
    assert len(chunker.calls) == 2
    assert len(backend.puts) == 1 and backend.puts[0][1] == 600


def test_parser_cache_isolates_identical_content_from_different_sources() -> None:
    from backend.cache.parser_cache import ParserResultCache

    source = _source_file()
    parser = _FakeParser(documents=(_parsed_document("d1", "k1", blocks=(_text_block(),)),))
    backend = _ByteCache()
    cache = ParserResultCache(backend, "parser-cache-v1", 600, 1024 * 1024)
    cache.put(source, parser, parser.documents)  # type: ignore[arg-type]

    renamed_source = replace(
        source,
        source_id="src-2",
        file_name="copy.md",
        relative_path="copy.md",
    )

    assert cache.get(renamed_source, parser) is None  # type: ignore[arg-type]


def test_parser_cache_version_corruption_and_size_are_safe_misses() -> None:
    from backend.cache.parser_cache import ParserResultCache

    source = _source_file()
    parser = _FakeParser(documents=(_parsed_document("d1", "k1", blocks=(_text_block(),)),))
    backend = _ByteCache()
    cache = ParserResultCache(backend, "parser-cache-v1", 600, 1024 * 1024)
    cache.put(source, parser, parser.documents)  # type: ignore[arg-type]
    key = next(iter(backend.values))
    backend.values[key] = b"not-json"
    assert cache.get(source, parser) is None  # type: ignore[arg-type]

    backend.values[key] = b"x" * (1024 * 1024 + 1)
    assert cache.get(source, parser) is None  # type: ignore[arg-type]

    parser.parser_version = "2"
    assert cache.get(source, parser) is None  # type: ignore[arg-type]

    parser.parser_version = "1"
    assert cache.get(replace(source, workspace_id="other"), parser) is None  # type: ignore[arg-type]
    assert cache.get(replace(source, content_hash="d" * 64), parser) is None  # type: ignore[arg-type]
