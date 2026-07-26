"""Offline text-first PDF Parser backed by PyMuPDF."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pymupdf

from backend.core.documents import (
    DocumentParseError,
    ParseDiagnostic,
    ParsedDocument,
    SourceFile,
    SourceSpan,
    TableData,
    TextBlock,
)
from backend.loaders.document_source import PDF_POLICY
from backend.loaders.source_file import derive_document_id

PDF_PARSER_ID = "pymupdf"
PDF_PARSER_VERSION = f"pymupdf-{pymupdf.VersionBind}-v1"
MAX_PDF_PAGES = 500
MAX_PDF_EXTRACTED_TEXT_BYTES = 20 * 1024 * 1024

pymupdf.no_recommend_layout()


class PdfParserError(DocumentParseError):
    """A safe PDF Parser failure."""


@dataclass(frozen=True)
class _PageBlock:
    x: float
    y: float
    kind: str
    text: str
    table_data: TableData | None = None


def _safe_title(metadata: dict[str, Any], file_name: str) -> str:
    raw = metadata.get("title")
    if (
        isinstance(raw, str)
        # PyMuPDF projects embedded NUL metadata as a middle dot.
        and "·" not in raw
        and not any(unicodedata.category(character).startswith("C") for character in raw)
    ):
        normalized = " ".join(raw.split())
        if normalized and len(normalized) <= 256:
            return normalized
    return Path(file_name).stem


def _center_is_inside(
    block: tuple[float, float, float, float], table: tuple[float, ...]
) -> bool:
    center_x = (block[0] + block[2]) / 2
    center_y = (block[1] + block[3]) / 2
    return table[0] <= center_x <= table[2] and table[1] <= center_y <= table[3]


def _table_page_blocks(page: pymupdf.Page) -> tuple[list[_PageBlock], list[tuple[float, ...]]]:
    output: list[_PageBlock] = []
    rectangles: list[tuple[float, ...]] = []
    try:
        tables = page.find_tables().tables
    except Exception:
        return output, rectangles
    for table in tables:
        extracted = table.extract()
        rows = tuple(
            tuple("" if cell is None else str(cell).strip() for cell in row)
            for row in extracted
        )
        if not rows or not any(any(cell for cell in row) for row in rows):
            continue
        width = len(rows[0])
        rectangular = width > 0 and all(len(row) == width for row in rows)
        headers = rows[0] if rectangular else ()
        reliable = (
            rectangular
            and all(headers)
            and len(set(header.casefold() for header in headers)) == len(headers)
            and all(cell is not None for row in extracted for cell in row)
        )
        faithful = "\n".join(" | ".join(row) for row in rows) + "\n"
        data = (
            TableData(
                state="structured",
                faithful_text=faithful,
                headers=headers,
                rows=rows[1:],
            )
            if reliable
            else TableData(state="text_only", faithful_text=faithful)
        )
        bbox = tuple(float(value) for value in table.bbox)
        rectangles.append(bbox)
        output.append(_PageBlock(bbox[0], bbox[1], "table", faithful, data))
    return output, rectangles


def _page_blocks(page: pymupdf.Page) -> tuple[_PageBlock, ...]:
    table_blocks, table_rectangles = _table_page_blocks(page)
    output = list(table_blocks)
    for item in page.get_text("blocks", sort=True):
        if len(item) < 7 or int(item[6]) != 0:
            continue
        bbox = (
            float(item[0]),
            float(item[1]),
            float(item[2]),
            float(item[3]),
        )
        if any(_center_is_inside(bbox, table_bbox) for table_bbox in table_rectangles):
            continue
        normalized = str(item[4]).replace("\r\n", "\n").replace("\r", "\n").strip()
        if normalized:
            output.append(_PageBlock(bbox[0], bbox[1], "prose", normalized + "\n"))
    return tuple(sorted(output, key=lambda block: (block.y, block.x, block.kind)))


def _downgrade_cross_page_tables(
    pages: list[tuple[int, tuple[_PageBlock, ...], bool]],
) -> list[tuple[int, tuple[_PageBlock, ...], bool]]:
    page_blocks = [list(blocks) for _, blocks, _ in pages]
    for page_index in range(len(page_blocks) - 1):
        left_tables = [
            index for index, block in enumerate(page_blocks[page_index]) if block.kind == "table"
        ]
        right_tables = [
            index
            for index, block in enumerate(page_blocks[page_index + 1])
            if block.kind == "table"
        ]
        if not left_tables or not right_tables:
            continue
        left_index = left_tables[-1]
        right_index = right_tables[0]
        left = page_blocks[page_index][left_index]
        right = page_blocks[page_index + 1][right_index]
        left_data = left.table_data
        right_data = right.table_data
        if (
            left_data is None
            or right_data is None
            or left_data.state != "structured"
            or right_data.state != "structured"
            or tuple(header.casefold() for header in left_data.headers)
            != tuple(header.casefold() for header in right_data.headers)
        ):
            continue
        page_blocks[page_index][left_index] = replace(
            left,
            table_data=TableData(state="text_only", faithful_text=left_data.faithful_text),
        )
        page_blocks[page_index + 1][right_index] = replace(
            right,
            table_data=TableData(state="text_only", faithful_text=right_data.faithful_text),
        )
    return [
        (page_number, tuple(page_blocks[index]), has_image)
        for index, (page_number, _blocks, has_image) in enumerate(pages)
    ]


@dataclass(frozen=True)
class PdfParser:
    parser_id: str = PDF_PARSER_ID
    parser_version: str = PDF_PARSER_VERSION
    supported_media_types: tuple[str, ...] = (PDF_POLICY.media_type,)
    supported_extensions: tuple[str, ...] = (PDF_POLICY.extension,)

    def parse(self, source: SourceFile) -> tuple[ParsedDocument, ...]:
        if len(source.content) > PDF_POLICY.max_bytes:
            raise PdfParserError("SOURCE_LIMIT_EXCEEDED", "The PDF byte limit was exceeded.")
        try:
            document = pymupdf.open(stream=source.content, filetype="pdf")
        except Exception as error:
            raise PdfParserError("INVALID_PDF", "The PDF document is invalid.") from error
        try:
            if document.needs_pass:
                raise PdfParserError(
                    "PDF_PASSWORD_REQUIRED",
                    "The PDF requires a password and cannot be opened.",
                )
            if document.page_count > MAX_PDF_PAGES:
                raise PdfParserError("SOURCE_LIMIT_EXCEEDED", "The PDF page limit was exceeded.")
            title = _safe_title(document.metadata, source.file_name)
            page_results: list[tuple[int, tuple[_PageBlock, ...], bool]] = []
            any_image = False
            for page_index in range(document.page_count):
                page = document.load_page(page_index)
                parsed_page_blocks = _page_blocks(page)
                has_image = bool(page.get_images(full=True))
                any_image = any_image or has_image
                page_results.append((page_index + 1, parsed_page_blocks, has_image))
            page_results = _downgrade_cross_page_tables(page_results)
        except PdfParserError:
            raise
        except Exception as error:
            raise PdfParserError("INVALID_PDF", "The PDF document is invalid.") from error
        finally:
            document.close()

        if not any(blocks for _, blocks, _ in page_results):
            code = "OCR_REQUIRED" if any_image else "EMPTY_DOCUMENT"
            message = (
                "The PDF contains only raster content and requires OCR."
                if any_image
                else "The PDF contains no extractable content."
            )
            raise PdfParserError(code, message)

        document_id = derive_document_id(
            workspace_id=source.workspace_id,
            file_name=source.file_name,
        )
        output_blocks: list[TextBlock] = []
        diagnostics: list[ParseDiagnostic] = []
        cursor = 0
        extracted_bytes = 0
        for page_number, page_blocks, has_image in page_results:
            if not page_blocks:
                diagnostics.append(
                    ParseDiagnostic(
                        code="OCR_SKIPPED_PAGE" if has_image else "EMPTY_PAGE_SKIPPED",
                        severity="warning",
                        source_id=source.source_id,
                        relative_locator=source.relative_path,
                        page_number=page_number,
                    )
                )
                continue
            for parsed in page_blocks:
                extracted_bytes += len(parsed.text.encode("utf-8"))
                if extracted_bytes > MAX_PDF_EXTRACTED_TEXT_BYTES:
                    raise PdfParserError(
                        "SOURCE_LIMIT_EXCEEDED",
                        "The extracted PDF text limit was exceeded.",
                    )
                end = cursor + len(parsed.text)
                output_blocks.append(
                    TextBlock(
                        block_id=f"{document_id}:b{len(output_blocks)}",
                        block_index=len(output_blocks),
                        kind="table" if parsed.kind == "table" else "prose",
                        text=parsed.text,
                        heading_path=(),
                        spans=(
                            SourceSpan(
                                source_id=source.source_id,
                                relative_locator=source.relative_path,
                                page_number=page_number,
                                start_offset=cursor,
                                end_offset=end,
                                offset_basis="parsed_character",
                            ),
                        ),
                        table_data=parsed.table_data,
                    )
                )
                cursor = end
        return (
            ParsedDocument(
                document_id=document_id,
                source_id=source.source_id,
                logical_key="root",
                parser_id=self.parser_id,
                parser_version=self.parser_version,
                content_hash=source.content_hash,
                blocks=tuple(output_blocks),
                source_boundaries=tuple(range(cursor + 1)),
                title=title,
                diagnostics=tuple(diagnostics),
            ),
        )
