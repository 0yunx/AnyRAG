"""DOCX Parser backed by python-docx with optional vision image transcription.

Paragraphs become prose blocks (Heading styles feed ``heading_path``), tables
become conservative table blocks, and inline images are described by an
optional ``ImageDescriber`` in document order. Image understanding failures
degrade to placeholder text plus diagnostics; the document still parses.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from docx import Document as DocxDocument
from docx.document import Document as _DocxDocumentType
from docx.table import Table as DocxTable
from docx.text.paragraph import Paragraph

from backend.core.documents import (
    DocumentParseError,
    ParseDiagnostic,
    ParsedDocument,
    SourceFile,
    SourceSpan,
    TableData,
    TextBlock,
)
from backend.loaders.document_source import DOCX_POLICY
from backend.loaders.source_file import derive_document_id
from backend.vision.contracts import (
    IMAGE_FAILURE_PLACEHOLDER,
    IMAGE_TEXT_PREFIX,
    ImageDescriber,
)

DOCX_PARSER_ID = "python-docx"
DOCX_PARSER_VERSION = "python-docx-v1"
MAX_DOCX_PARAGRAPH_BYTES = 1024 * 1024
MAX_DOCX_TABLE_ROWS = 100_000
MAX_DOCX_TABLE_COLUMNS = 256
MAX_DOCX_CELL_BYTES = 64 * 1024
DEFAULT_VISION_BUDGET = 50

class DocxParserError(DocumentParseError):
    """A safe DOCX Parser failure."""


def _iter_block_items(document: _DocxDocumentType) -> list[Paragraph | DocxTable]:
    from docx.oxml.ns import qn

    body = document.element.body
    items: list[Paragraph | DocxTable] = []
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            items.append(Paragraph(child, document))
        elif child.tag == qn("w:tbl"):
            items.append(DocxTable(child, document))
    return items


def _heading_level(style_name: str) -> int | None:
    normalized = style_name.strip().casefold()
    for prefix in ("heading ", "heading", "标题 "):
        if normalized.startswith(prefix):
            tail = normalized[len(prefix) :].strip()
            if tail.isdigit() and 1 <= int(tail) <= 9:
                return int(tail)
    return None


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n")


def _image_blobs(item: Paragraph | DocxTable) -> list[tuple[bytes, str]]:
    from docx.oxml.ns import qn

    document = item._parent  # noqa: SLF001 - python-docx exposes parts only via parent
    blobs: list[tuple[bytes, str]] = []
    for blip in item._element.iter(qn("a:blip")):  # noqa: SLF001
        rel_id = blip.get(qn("r:embed"))
        if not rel_id:
            continue
        part = document.part.related_parts.get(rel_id)
        if part is None or not part.content_type.startswith("image/"):
            continue
        blobs.append((part.blob, part.content_type))
    return blobs


@dataclass(frozen=True)
class _PendingImage:
    image_bytes: bytes
    mime_type: str


@dataclass(frozen=True)
class _PendingBlock:
    kind: str
    text: str
    heading_path: tuple[str, ...]
    table_data: TableData | None = None
    pending_image: _PendingImage | None = None


class _DocxBlockCollector:
    """Collect ordered pending blocks; vision text is resolved after the scan."""

    def __init__(self) -> None:
        self.pending: list[_PendingBlock] = []
        self.headings: list[str] = []

    def add_paragraph(self, paragraph: Paragraph) -> None:
        style_name = paragraph.style.name if paragraph.style is not None else ""
        level = _heading_level(style_name)
        if level is not None:
            self.headings = self.headings[: level - 1]
        text = paragraph.text
        images = _image_blobs(paragraph)
        if not text.strip() and not images:
            return
        if level is not None:
            self.headings.append(" ".join(text.split()))
        if text.strip():
            if len(text.encode("utf-8")) > MAX_DOCX_PARAGRAPH_BYTES:
                raise DocxParserError(
                    "SOURCE_LIMIT_EXCEEDED", "The DOCX paragraph limit was exceeded."
                )
            self.pending.append(
                _PendingBlock(
                    kind="heading" if level is not None else "prose",
                    text=text + "\n",
                    heading_path=tuple(self.headings),
                )
            )
        for image_bytes, mime_type in images:
            self.pending.append(
                _PendingBlock(
                    kind="prose",
                    text="",
                    heading_path=tuple(self.headings),
                    pending_image=_PendingImage(image_bytes=image_bytes, mime_type=mime_type),
                )
            )

    def add_table(self, table: DocxTable) -> None:
        rows_raw = table.rows
        if len(rows_raw) > MAX_DOCX_TABLE_ROWS:
            raise DocxParserError(
                "SOURCE_LIMIT_EXCEEDED", "The DOCX table row limit was exceeded."
            )
        grid: list[list[str]] = []
        for row in rows_raw:
            cells: list[str] = []
            for cell in row.cells:
                if len(cells) >= MAX_DOCX_TABLE_COLUMNS:
                    raise DocxParserError(
                        "SOURCE_LIMIT_EXCEEDED", "The DOCX table column limit was exceeded."
                    )
                text = cell.text.strip()
                if len(text.encode("utf-8")) > MAX_DOCX_CELL_BYTES:
                    raise DocxParserError(
                        "SOURCE_LIMIT_EXCEEDED", "The DOCX cell limit was exceeded."
                    )
                cells.append(text)
            grid.append(cells)
        # python-docx repeats merged cells per grid position; drop exact
        # duplicate rows that horizontal merges produce.
        deduped = [cells for index, cells in enumerate(grid) if index == 0 or cells != grid[index - 1]]
        if not deduped or not any(any(cell for cell in row) for row in deduped):
            return
        width = len(deduped[0])
        faithful = "".join(" | ".join(_escape(cell) for cell in row) + "\n" for row in deduped)
        uniform = all(len(row) == width for row in deduped) and width > 0
        if uniform:
            table_data: TableData | None = TableData(
                state="structured",
                faithful_text=faithful,
                headers=tuple(deduped[0]),
                rows=tuple(tuple(row) for row in deduped[1:]),
            )
        else:
            table_data = TableData(state="text_only", faithful_text=faithful)
        self.pending.append(
            _PendingBlock(
                kind="table",
                text=faithful,
                heading_path=tuple(self.headings),
                table_data=table_data,
            )
        )


@dataclass(frozen=True)
class DocxParser:
    image_describer: ImageDescriber | None = None
    vision_budget: int = DEFAULT_VISION_BUDGET
    parser_id: str = DOCX_PARSER_ID
    parser_version: str = DOCX_PARSER_VERSION
    supported_media_types: tuple[str, ...] = (DOCX_POLICY.media_type,)
    supported_extensions: tuple[str, ...] = (DOCX_POLICY.extension,)

    def parse(self, source: SourceFile) -> tuple[ParsedDocument, ...]:
        if len(source.content) > DOCX_POLICY.max_bytes:
            raise DocxParserError("SOURCE_LIMIT_EXCEEDED", "The DOCX byte limit was exceeded.")
        try:
            document = DocxDocument(BytesIO(source.content))
        except Exception as error:
            raise DocxParserError("DOCX_INVALID", "The DOCX document is malformed.") from error

        collector = _DocxBlockCollector()
        for item in _iter_block_items(document):
            if isinstance(item, Paragraph):
                collector.add_paragraph(item)
            else:
                collector.add_table(item)

        document_id = derive_document_id(
            workspace_id=source.workspace_id,
            file_name=source.file_name,
        )
        blocks: list[TextBlock] = []
        diagnostics: list[ParseDiagnostic] = []
        cursor = 0
        used_images = 0

        def append_block(kind: str, text: str, heading_path: tuple[str, ...], table_data: TableData | None) -> None:
            nonlocal cursor
            end = cursor + len(text)
            blocks.append(
                TextBlock(
                    block_id=f"{document_id}:b{len(blocks)}",
                    block_index=len(blocks),
                    kind=kind,  # type: ignore[arg-type]
                    text=text,
                    heading_path=heading_path,
                    spans=(
                        SourceSpan(
                            source_id=source.source_id,
                            relative_locator=source.relative_path,
                            start_offset=cursor,
                            end_offset=end,
                            offset_basis="parsed_character",
                        ),
                    ),
                    table_data=table_data,
                )
            )
            cursor = end

        def diagnostic(code: str) -> None:
            diagnostics.append(
                ParseDiagnostic(
                    code=code,
                    severity="warning",
                    source_id=source.source_id,
                    relative_locator=source.relative_path,
                )
            )

        for pending in collector.pending:
            if pending.pending_image is None:
                append_block(pending.kind, pending.text, pending.heading_path, pending.table_data)
                continue
            image = pending.pending_image
            if self.image_describer is None or used_images >= self.vision_budget:
                diagnostic("VISION_IMAGE_SKIPPED")
                append_block("prose", IMAGE_TEXT_PREFIX.rstrip() + "\n", pending.heading_path, None)
                continue
            used_images += 1
            try:
                description = self.image_describer.describe(
                    image_bytes=image.image_bytes,
                    mime_type=image.mime_type,
                    hint=source.file_name,
                ).strip()
            except Exception:
                diagnostic("VISION_DESCRIBE_FAILED")
                append_block("prose", IMAGE_FAILURE_PLACEHOLDER + "\n", pending.heading_path, None)
                continue
            if not description:
                diagnostic("VISION_DESCRIBE_FAILED")
                append_block("prose", IMAGE_FAILURE_PLACEHOLDER + "\n", pending.heading_path, None)
                continue
            append_block("prose", IMAGE_TEXT_PREFIX + description + "\n", pending.heading_path, None)

        if not blocks:
            raise DocxParserError("EMPTY_DOCUMENT", "The DOCX document has no indexable content.")
        return (
            ParsedDocument(
                document_id=document_id,
                source_id=source.source_id,
                logical_key="root",
                parser_id=self.parser_id,
                parser_version=self.parser_version,
                content_hash=source.content_hash,
                blocks=tuple(blocks),
                source_boundaries=tuple(range(cursor + 1)),
                title=Path(source.file_name).stem,
                diagnostics=tuple(diagnostics),
            ),
        )
