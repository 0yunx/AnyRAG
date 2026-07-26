"""Parity tests proving DocumentChunker reproduces the legacy Markdown projection.

The golden corpus (15 non-sensitive fixtures) is the byte-for-byte gate the
design requires before any production Markdown type is removed. For every
fixture the shared ``DocumentChunker`` (consuming ``ParsedDocument`` from
``MarkdownParser``) must emit ``Chunk`` values whose text, order, chunk_id,
token_count, heading_path and raw source offsets match the checked-in legacy
``MarkdownChunk`` projection byte-for-byte, plus additive source/block
provenance (``source_id``, ``source_version``, ``contributing_block_ids``,
``spans``) populated correctly.
"""

from __future__ import annotations

import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from backend.chunkers.document_chunker import (
    ChunkPolicy,
    DocumentChunker,
    TokenizedText,
)
from backend.core.documents import Chunk, PreparedSnapshotError, SourceFile
from backend.core.graph import DEFAULT_WORKSPACE_ID
from backend.parsers.csv_parser import CsvParser
from backend.parsers.markdown_parser import MarkdownParser
from backend.workflows.llamaindex_nodes import NodePublicationContext, chunk_to_text_node

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "markdown"
GOLDEN_DIR = FIXTURE_DIR / "golden"
MAX_TOKENS = 40
OVERLAP_TOKENS = 5
FIXTURES = sorted(p.name for p in FIXTURE_DIR.glob("*.md"))


class OffsetTokenizer:
    model_id = "test/offset"
    fingerprint = "offset-v1"

    def encode(self, text: str) -> TokenizedText:
        return TokenizedText(
            tuple(range(len(text))),
            tuple((index, index + 1) for index in range(len(text))),
        )


def _source(
    file_name: str,
    *,
    content: bytes,
    workspace_id: str = DEFAULT_WORKSPACE_ID,
) -> SourceFile:
    return SourceFile(
        workspace_id=workspace_id,
        source_id=sha256(f"{workspace_id}\0{file_name}".encode("utf-8")).hexdigest(),
        file_name=file_name,
        relative_path=file_name,
        media_type="text/markdown",
        content=content,
        content_hash=sha256(content).hexdigest(),
        source_version=sha256(content).hexdigest(),
    )


def _chunk_document(file_name: str, text: str) -> tuple[Chunk, ...]:
    source = _source(file_name, content=text.encode("utf-8"))
    parsed = MarkdownParser().parse(source)[0]
    chunker = DocumentChunker(OffsetTokenizer(), ChunkPolicy(MAX_TOKENS, OVERLAP_TOKENS))
    return chunker.chunk(
        parsed,
        source_path=source.relative_path,
        source_version=source.content_hash,
    )


@pytest.mark.parametrize("fixture_name", FIXTURES, ids=lambda name: name[:-3])
def test_document_chunker_matches_legacy_golden_projection(fixture_name: str) -> None:
    text = (FIXTURE_DIR / fixture_name).read_text(encoding="utf-8")
    golden_path = GOLDEN_DIR / f"{fixture_name}.json"
    expected = json.loads(golden_path.read_text(encoding="utf-8"))

    chunks = _chunk_document(fixture_name, text)

    assert len(chunks) == len(expected["chunks"])
    for chunk, expected_chunk in zip(chunks, expected["chunks"]):
        assert chunk.chunk_index == expected_chunk["chunk_index"]
        assert chunk.chunk_id == expected_chunk["chunk_id"]
        assert chunk.text == expected_chunk["text"]
        assert chunk.token_count == expected_chunk["token_count"]
        assert chunk.heading_path == tuple(expected_chunk["heading_path"])
        assert chunk.start_offset == expected_chunk["start_offset"]
        assert chunk.end_offset == expected_chunk["end_offset"]
        assert chunk.chunking_policy_version == expected_chunk["chunking_policy_version"]
        assert chunk.content_hash == expected_chunk["content_hash"]
        assert chunk.document_id == expected_chunk["document_id"]
        assert chunk.source_path == expected_chunk["source_path"]


@pytest.mark.parametrize("fixture_name", FIXTURES, ids=lambda name: name[:-3])
def test_document_chunker_additive_provenance_is_populated(fixture_name: str) -> None:
    text = (FIXTURE_DIR / fixture_name).read_text(encoding="utf-8")
    source = _source(fixture_name, content=text.encode("utf-8"))
    parsed = MarkdownParser().parse(source)[0]
    chunker = DocumentChunker(OffsetTokenizer(), ChunkPolicy(MAX_TOKENS, OVERLAP_TOKENS))
    chunks = chunker.chunk(
        parsed,
        source_path=source.relative_path,
        source_version=source.content_hash,
    )

    block_ids = {block.block_id for block in parsed.blocks}
    for chunk in chunks:
        assert chunk.source_id == source.source_id
        assert chunk.source_version == source.content_hash
        assert chunk.contributing_block_ids
        assert all(block_id in block_ids for block_id in chunk.contributing_block_ids)
        assert len(chunk.spans) == 1
        span = chunk.spans[0]
        assert span.source_id == source.source_id
        assert span.relative_locator == source.relative_path
        assert span.page_number is None
        assert span.start_offset == chunk.start_offset
        assert span.end_offset == chunk.end_offset


@pytest.mark.parametrize("fixture_name", FIXTURES, ids=lambda name: name[:-3])
def test_document_chunker_nodes_carry_safe_metadata(fixture_name: str) -> None:
    text = (FIXTURE_DIR / fixture_name).read_text(encoding="utf-8")
    chunks = _chunk_document(fixture_name, text)
    for chunk in chunks:
        node = chunk_to_text_node(
            chunk,
            NodePublicationContext("default", "source-generation-1"),
        )
        assert node.node_id == chunk.chunk_id
        assert node.text == chunk.text
        metadata = dict(node.metadata)
        assert metadata["document_id"] == chunk.document_id
        assert metadata["source_path"] == chunk.source_path
        assert metadata["workspace_id"] == "default"
        assert metadata["source_generation_id"] == "source-generation-1"
        assert metadata["node_schema_version"] == "source-node-v1"
        assert metadata["heading_path"] == json.dumps(
            chunk.heading_path, ensure_ascii=False, separators=(",", ":")
        )
        assert json.loads(metadata["contributing_block_ids"]) == list(chunk.contributing_block_ids)
        spans_payload = json.loads(metadata["spans"])
        assert len(spans_payload) == 1
        assert spans_payload[0]["start_offset"] == chunk.start_offset
        assert spans_payload[0]["end_offset"] == chunk.end_offset


def test_document_chunker_empty_document_emits_no_chunks() -> None:
    source = _source("empty.md", content=b"")
    parsed = MarkdownParser().parse(source)[0]
    chunker = DocumentChunker(OffsetTokenizer(), ChunkPolicy(MAX_TOKENS, OVERLAP_TOKENS))
    assert (
        chunker.chunk(
            parsed,
            source_path=source.relative_path,
            source_version=source.content_hash,
        )
        == ()
    )


def test_document_chunker_rejects_unsafe_source_path() -> None:
    text = "# Title\nbody\n"
    source = _source("doc.md", content=text.encode("utf-8"))
    parsed = MarkdownParser().parse(source)[0]
    chunker = DocumentChunker(OffsetTokenizer(), ChunkPolicy(MAX_TOKENS, OVERLAP_TOKENS))
    with pytest.raises(PreparedSnapshotError, match="safe relative"):
        chunker.chunk(
            parsed,
            source_path="/etc/passwd",
            source_version=source.content_hash,
        )


def test_ordered_block_chunking_packs_csv_rows_and_preserves_row_spans() -> None:
    source = _source("rows.csv", content=b"name,value\nalpha,one\nbeta,two\n")
    source = replace(source, media_type="text/csv")
    parsed = CsvParser().parse(source)[0]
    chunker = DocumentChunker(OffsetTokenizer(), ChunkPolicy(100, 5))

    chunks = chunker.chunk(
        parsed,
        source_path=source.relative_path,
        source_version=source.source_version,
    )

    assert len(chunks) == 1
    assert chunks[0].contributing_block_ids == tuple(block.block_id for block in parsed.blocks)
    assert [span.row_number for span in chunks[0].spans] == [2, 3]
    assert all(span.offset_basis == "parsed_character" for span in chunks[0].spans)
    assert chunks[0].chunking_policy_version.startswith("document-block-v1:")


def test_ordered_block_chunking_windows_only_an_oversized_csv_row() -> None:
    source = _source("rows.csv", content=b"name,value\nalpha,12345678901234567890\n")
    source = replace(source, media_type="text/csv")
    parsed = CsvParser().parse(source)[0]
    chunker = DocumentChunker(OffsetTokenizer(), ChunkPolicy(10, 2))

    chunks = chunker.chunk(
        parsed,
        source_path=source.relative_path,
        source_version=source.source_version,
    )

    assert len(chunks) > 1
    assert all(chunk.token_count <= 10 for chunk in chunks)
    assert all(chunk.spans[0].row_number == 2 for chunk in chunks)


def test_text_node_serializes_row_and_offset_basis() -> None:
    source = _source("rows.csv", content=b"name,value\nalpha,one\n")
    source = replace(source, media_type="text/csv")
    parsed = CsvParser().parse(source)[0]
    chunk = DocumentChunker(OffsetTokenizer(), ChunkPolicy(100, 5)).chunk(
        parsed,
        source_path=source.relative_path,
        source_version=source.source_version,
    )[0]

    payload = json.loads(chunk_to_text_node(chunk).metadata["spans"])

    assert payload[0]["row_number"] == 2
    assert payload[0]["offset_basis"] == "parsed_character"
