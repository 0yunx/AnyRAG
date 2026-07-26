"""Offline tests for the MarkdownParser -> ParsedDocument contract.

Pins the ``prd.md`` R2/R3 and ``design.md`` Markdown Migration rules: Parser
identity, ``ParsedDocument.title`` = first H1 else None, strict-GFM table
structure with text-only fallback, and the byte-for-byte block/provenance
parity over the golden corpus that gates the step-4 chunker refactor.
"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest

from backend.core.documents import SourceFile
from backend.core.graph import DEFAULT_WORKSPACE_ID
from backend.loaders.source_file import load_source_file
from backend.parsers.markdown_parser import (
    MARKDOWN_PARSER_ID,
    MARKDOWN_PARSER_VERSION,
    MarkdownParser,
)
from backend.parsers.registry import ParserRegistry
from backend.preprocess.markdown_cleaner import clean_markdown

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "markdown"
FIXTURES = sorted(p.name for p in FIXTURE_DIR.glob("*.md"))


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


def _source_from_text(file_name: str, text: str) -> SourceFile:
    content = text.encode("utf-8")
    return _source(file_name, content=content)


def test_parser_identity_and_selector_fields() -> None:
    parser = MarkdownParser()
    assert parser.parser_id == MARKDOWN_PARSER_ID == "markdown"
    assert parser.parser_version == MARKDOWN_PARSER_VERSION
    assert parser.supported_media_types == ("text/markdown",)
    assert parser.supported_extensions == (".md",)


def test_parse_returns_exactly_one_document_with_legacy_identity() -> None:
    source = _source_from_text("guide.md", "# Title\nbody\n")
    documents = MarkdownParser().parse(source)
    assert len(documents) == 1
    document = documents[0]
    assert document.document_id == sha256(b"guide.md").hexdigest()
    assert document.source_id == source.source_id
    assert document.logical_key == "markdown"
    assert document.parser_id == "markdown"
    assert document.parser_version == MARKDOWN_PARSER_VERSION
    assert document.content_hash == source.content_hash


def test_non_default_workspace_document_identity_matches_library_scope() -> None:
    source = _source(
        "guide.md",
        content=b"# Workspace guide\n",
        workspace_id="tenant-a",
    )

    document = MarkdownParser().parse(source)[0]

    assert document.document_id == sha256(b"tenant-a\0guide.md").hexdigest()


@pytest.mark.parametrize(
    ("text", "expected_title"),
    [
        ("# Solo\n", "Solo"),
        ("Intro.\n# Guide\nBody.\n", "Guide"),
        ("---\ntitle: My Doc\n---\n# Real H1\nBody.\n", "Real H1"),
        ("# First\nbody\n# Second\nbody\n", "First"),
        ("no heading here\n", None),
        ("## H2 only\n", None),
    ],
)
def test_title_is_first_h1_else_none(text: str, expected_title: str | None) -> None:
    document = MarkdownParser().parse(_source_from_text("doc.md", text))[0]
    assert document.title == expected_title


def test_front_matter_yaml_title_is_not_used() -> None:
    text = "---\ntitle: YAML Title\n---\nbody\n"
    document = MarkdownParser().parse(_source_from_text("doc.md", text))[0]
    assert document.title is None


def test_empty_markdown_yields_one_document_with_zero_blocks() -> None:
    document = MarkdownParser().parse(_source_from_text("empty.md", ""))[0]
    assert document.blocks == ()
    assert document.title is None


def test_structured_table_edge_pipes_parses_headers_and_rows() -> None:
    text = "| Col A | Col B |\n| --- | --- |\n| 1 | 2 |\n| 3 | 4 |\n"
    document = MarkdownParser().parse(_source_from_text("t.md", text))[0]
    block = document.blocks[0]
    assert block.kind == "table"
    assert block.table_data is not None
    assert block.table_data.state == "structured"
    assert block.table_data.headers == ("Col A", "Col B")
    assert block.table_data.rows == (("1", "2"), ("3", "4"))


def test_structured_table_without_edge_pipes_parses_consistently() -> None:
    text = "Col A | Col B\n--- | ---\n1 | 2\n3 | 4\n"
    document = MarkdownParser().parse(_source_from_text("t.md", text))[0]
    table = document.blocks[0].table_data
    assert table is not None
    assert table.state == "structured"
    assert table.headers == ("Col A", "Col B")
    assert table.rows == (("1", "2"), ("3", "4"))


def test_escaped_pipe_downgrades_to_text_only_without_losing_text() -> None:
    text = "| a \\| b |\n| --- |\n| 1 |\n"
    document = MarkdownParser().parse(_source_from_text("t.md", text))[0]
    table = document.blocks[0].table_data
    assert table is not None
    assert table.state == "text_only"
    assert table.headers == ()
    assert table.rows == ()
    assert document.blocks[0].text == text


def test_inline_code_in_table_downgrades_to_text_only() -> None:
    text = "| name |\n| --- |\n| `code` |\n"
    document = MarkdownParser().parse(_source_from_text("t.md", text))[0]
    table = document.blocks[0].table_data
    assert table is not None
    assert table.state == "text_only"


def test_inconsistent_cell_count_downgrades_to_text_only() -> None:
    text = "| a | b |\n| --- | --- |\n| 1 | 2 | 3 |\n"
    document = MarkdownParser().parse(_source_from_text("t.md", text))[0]
    table = document.blocks[0].table_data
    assert table is not None
    assert table.state == "text_only"


def test_separator_width_mismatch_downgrades_to_text_only() -> None:
    text = "| a | b |\n| --- | --- | --- |\n| 1 | 2 |\n"
    document = MarkdownParser().parse(_source_from_text("t.md", text))[0]
    table = document.blocks[0].table_data
    assert table is not None
    assert table.state == "text_only"
    assert table.faithful_text == text


def test_markdown_parser_is_registerable_and_resolves_for_markdown_source(
    tmp_path: Path,
) -> None:
    (tmp_path / "doc.md").write_text("# x\n", encoding="utf-8")
    source = load_source_file(file_name="doc.md", root=tmp_path)
    registry = ParserRegistry([MarkdownParser()])
    resolved = registry.resolve(source)
    assert isinstance(resolved, MarkdownParser)


@pytest.mark.parametrize("fixture_name", FIXTURES, ids=lambda name: name[:-3])
def test_golden_block_provenance_parity(fixture_name: str, tmp_path: Path) -> None:
    """Block text concatenation == cleaned.text and raw spans match source_span.

    This is the gate the design requires before the step-4 chunker refactor:
    the unified parser must partition the legacy cleaned-text/source-span
    projection losslessly so the shared DocumentChunker can reproduce every
    Chunk byte-for-byte.
    """
    text = (FIXTURE_DIR / fixture_name).read_text(encoding="utf-8")
    source = _source(fixture_name, content=text.encode("utf-8"))
    document = MarkdownParser().parse(source)[0]
    cleaned = clean_markdown(text)

    assert document.document_id == sha256(fixture_name.encode("utf-8")).hexdigest()
    # Markdown content_hash preserves the legacy identity: SHA-256 of the exact
    # LF-normalized source bytes (NOT the cleaned text, which may be shorter).
    assert document.content_hash == source.content_hash
    assert source.content_hash == sha256(source.content).hexdigest()

    concat = "".join(block.text for block in document.blocks)
    assert concat == cleaned.text, f"block text drifted from cleaned text for {fixture_name}"

    cursor = 0
    for block in document.blocks:
        want = cleaned.source_span(cursor, cursor + len(block.text))
        got = (block.spans[0].start_offset, block.spans[0].end_offset)
        assert want == got, f"span drift for {fixture_name} block {block.block_index}"
        assert block.spans[0].source_id == source.source_id
        assert block.spans[0].relative_locator == source.relative_path
        assert block.spans[0].page_number is None
        cursor += len(block.text)
    assert cursor == len(cleaned.text)
    assert [b.block_index for b in document.blocks] == list(range(len(document.blocks)))
    block_ids = [b.block_id for b in document.blocks]
    assert len(set(block_ids)) == len(block_ids)


