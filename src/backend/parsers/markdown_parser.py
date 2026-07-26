"""The first production Parser: faithful Markdown -> ``ParsedDocument``.

The Parser decodes the exact source bytes as UTF-8 and maps the existing line
scanner into typed, offset-mapped ``TextBlock`` values. It reuses
``scan_markdown_lines`` and ``clean_markdown`` without semantic edits so the
shared ``DocumentChunker`` (step 4) can reproduce the legacy Chunk projection
byte-for-byte. Table structure is additive: ``TableData`` never rewrites the
faithful block text that feeds cleaning/chunking/embedding.

Block granularity mirrors ``markdown_chunker._section_blocks``: each block is a
maximal run of same-kind non-blank lines (blanks are interior, never emitted as
their own block), and each ATX heading starts its own block. ``heading_path``
follows the chunker's ancestor-stack algorithm so the step-4 chunker can recover
sections and same-kind runs from blocks alone.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.core.documents import (
    BlockKind,
    ParsedDocument,
    SourceFile,
    SourceSpan,
    TableData,
    TextBlock,
)
from backend.loaders.source_file import derive_document_id
from backend.parsers.markdown_blocks import MarkdownLine, _is_table_separator, scan_markdown_lines
from backend.preprocess.markdown_cleaner import CleanedMarkdown, clean_markdown

MARKDOWN_PARSER_ID = "markdown"
MARKDOWN_PARSER_VERSION = "markdown-parser-v1"
MARKDOWN_LOGICAL_KEY = "markdown"
MARKDOWN_MEDIA_TYPE = "text/markdown"

_LINE_KIND_TO_BLOCK_KIND: dict[str, BlockKind] = {
    "prose": "prose",
    "heading": "heading",
    "fenced_code": "fenced_code",
    "indented_code": "indented_code",
    "list": "list",
    "quote": "quote",
    "table": "table",
    "html": "html",
    "blank": "blank",
}


class MarkdownParseError(ValueError):
    """Raised when Markdown source bytes cannot be decoded or structured."""


def _decode(source: SourceFile) -> str:
    try:
        return source.content.decode("utf-8")
    except UnicodeDecodeError as error:
        # The loader validates UTF-8, so this is defensive against future
        # connectors that bypass the local loader. Preserve the stage code.
        raise MarkdownParseError("Markdown source bytes must be valid UTF-8.") from error


def _push_heading(headings: list[str | None], line: MarkdownLine) -> tuple[str, ...]:
    level = line.heading_level
    if level is None:
        return tuple(h for h in headings if h is not None)
    headings[level - 1] = line.heading_title
    for index in range(level, len(headings)):
        headings[index] = None
    return tuple(h for h in headings[:level] if h is not None)


@dataclass(frozen=True)
class _OpenBlock:
    start: int
    kind: BlockKind


def _split_table_row(line: str) -> tuple[str, ...] | None:
    """Strict GFM cell split: returns stripped cells or None on interference.

    Interference (downgrade to ``text_only``): an escaped pipe ``\\|`` or a
    backtick span, because either can hide a pipe and make cell counting unsafe.
    Mixed leading/trailing pipe style is also refused so cell counts stay safe.
    """
    if "\\|" in line or "`" in line:
        return None
    stripped = line.strip()
    has_leading_pipe = stripped.startswith("|")
    has_trailing_pipe = stripped.endswith("|")
    if has_leading_pipe and has_trailing_pipe:
        body = stripped[1:-1] if len(stripped) >= 2 else ""
    elif not has_leading_pipe and not has_trailing_pipe:
        body = stripped
    else:
        # Mixed edge style is not strict GFM; refuse to guess cells.
        return None
    return tuple(cell.strip() for cell in body.split("|"))


def _build_table_data(block_text: str) -> TableData:
    """Strict GFM table structure with an explicit text-only fallback."""
    lines = block_text.split("\n")
    # Drop a single trailing empty produced by a trailing newline, if present.
    if lines and lines[-1] == "":
        lines = lines[:-1]
    if len(lines) < 2:
        return TableData(state="text_only", faithful_text=block_text)

    header_cells = _split_table_row(lines[0])
    if header_cells is None:
        return TableData(state="text_only", faithful_text=block_text)
    separator_cells = _split_table_row(lines[1])
    if (
        separator_cells is None
        or len(separator_cells) != len(header_cells)
        or not _is_table_separator(lines[1])
    ):
        return TableData(state="text_only", faithful_text=block_text)

    data_lines = lines[2:]
    rows: list[tuple[str, ...]] = []
    for raw_row in data_lines:
        if raw_row.strip() == "":
            # Interior blank lines inside a table run are not data rows; skip.
            continue
        cells = _split_table_row(raw_row)
        if cells is None or len(cells) != len(header_cells):
            return TableData(state="text_only", faithful_text=block_text)
        rows.append(cells)

    return TableData(
        state="structured",
        faithful_text=block_text,
        headers=header_cells,
        rows=tuple(rows),
    )


def _emit_block(
    *,
    document_id: str,
    block_index: int,
    start: int,
    end: int,
    kind: BlockKind,
    text: str,
    heading_path: tuple[str, ...],
    source: SourceFile,
    cleaned: CleanedMarkdown,
) -> TextBlock:
    raw_start, raw_end = cleaned.source_span(start, end)
    span = SourceSpan(
        source_id=source.source_id,
        relative_locator=source.relative_path,
        start_offset=raw_start,
        end_offset=raw_end,
    )
    table_data = _build_table_data(text) if kind == "table" else None
    return TextBlock(
        block_id=f"{document_id}:b{block_index}",
        block_index=block_index,
        kind=kind,
        text=text,
        heading_path=heading_path,
        spans=(span,),
        table_data=table_data,
    )


def _build_blocks(
    *,
    document_id: str,
    source: SourceFile,
    cleaned: CleanedMarkdown,
    lines: tuple[MarkdownLine, ...],
) -> tuple[TextBlock, ...]:
    blocks: list[TextBlock] = []
    headings: list[str | None] = [None] * 6
    heading_path: tuple[str, ...] = ()
    current: _OpenBlock | None = None

    def close(end: int) -> None:
        nonlocal current, blocks
        if current is None or current.start >= end:
            current = None
            return
        text = cleaned.text[current.start:end]
        if text:
            blocks.append(
                _emit_block(
                    document_id=document_id,
                    block_index=len(blocks),
                    start=current.start,
                    end=end,
                    kind=current.kind,
                    text=text,
                    heading_path=heading_path,
                    source=source,
                    cleaned=cleaned,
                )
            )
        current = None

    for line in lines:
        if line.kind == "heading" and line.heading_level is not None:
            close(line.start)
            heading_path = _push_heading(headings, line)
            current = _OpenBlock(start=line.start, kind="heading")
            continue
        if line.kind == "blank":
            if current is None:
                current = _OpenBlock(start=line.start, kind="blank")
            # else: blank is interior to the current block; extend by skipping.
            continue
        block_kind = _LINE_KIND_TO_BLOCK_KIND.get(line.kind)
        if block_kind is None:  # pragma: no cover - scan only emits mapped kinds
            close(line.start)
            current = _OpenBlock(start=line.start, kind="prose")
            continue
        if current is None:
            current = _OpenBlock(start=line.start, kind=block_kind)
            continue
        if current.kind == "blank":
            # Absorb leading/interior blanks into the first non-blank run.
            current = _OpenBlock(start=current.start, kind=block_kind)
            continue
        if current.kind == block_kind:
            continue
        close(line.start)
        current = _OpenBlock(start=line.start, kind=block_kind)

    if current is not None:
        close(len(cleaned.text))
    return tuple(blocks)


def _first_h1_title(lines: tuple[MarkdownLine, ...]) -> str | None:
    for line in lines:
        if line.kind == "heading" and line.heading_level == 1:
            return line.heading_title
    return None


@dataclass(frozen=True)
class MarkdownParser:
    """Convert one Markdown ``SourceFile`` into exactly one ``ParsedDocument``."""

    parser_id: str = MARKDOWN_PARSER_ID
    parser_version: str = MARKDOWN_PARSER_VERSION
    supported_media_types: tuple[str, ...] = (MARKDOWN_MEDIA_TYPE,)
    supported_extensions: tuple[str, ...] = (".md",)

    def parse(self, source: SourceFile) -> tuple[ParsedDocument, ...]:
        text = _decode(source)
        cleaned = clean_markdown(text)
        lines = scan_markdown_lines(cleaned.text)
        document_id = derive_document_id(
            workspace_id=source.workspace_id,
            file_name=source.file_name,
        )
        blocks = _build_blocks(
            document_id=document_id,
            source=source,
            cleaned=cleaned,
            lines=lines,
        )
        document = ParsedDocument(
            document_id=document_id,
            source_id=source.source_id,
            logical_key=MARKDOWN_LOGICAL_KEY,
            parser_id=self.parser_id,
            parser_version=self.parser_version,
            content_hash=source.content_hash,
            blocks=blocks,
            source_boundaries=cleaned.source_boundaries,
            title=_first_h1_title(lines),
        )
        return (document,)


