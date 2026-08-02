"""Deterministic XLSX Parser backed by openpyxl read-only cached values.

Content logic is never altered: cells are read with ``data_only=True`` so a
formula cell contributes its last-saved cached value (or the formula text when
no cache exists). Every non-empty sheet becomes one logical document whose
rows are table Blocks with one-based physical row provenance, mirroring the
CSV Parser shape.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from backend.core.documents import (
    DocumentParseError,
    ParsedDocument,
    SourceFile,
    SourceSpan,
    TableData,
    TextBlock,
)
from backend.core.graph import DEFAULT_WORKSPACE_ID
from backend.loaders.document_source import XLSX_POLICY

XLSX_PARSER_ID = "openpyxl-xlsx"
XLSX_PARSER_VERSION = "openpyxl-xlsx-v1"
MAX_XLSX_SHEETS = 256
MAX_XLSX_ROWS = 100_000
MAX_XLSX_COLUMNS = 256
MAX_XLSX_CELL_BYTES = 64 * 1024


class XlsxParserError(DocumentParseError):
    """A safe XLSX Parser failure."""


def derive_sheet_document_id(*, workspace_id: str, file_name: str, sheet_name: str) -> str:
    """Stable per-sheet identity, preserving the legacy seed for single-document formats."""
    seed = (
        f"{file_name}\0{sheet_name}"
        if workspace_id == DEFAULT_WORKSPACE_ID
        else f"{workspace_id}\0{file_name}\0{sheet_name}"
    )
    return sha256(seed.encode("utf-8")).hexdigest()


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value)


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n")


def _faithful_row(headers: tuple[str, ...], row: tuple[str, ...]) -> str:
    return "".join(f"{header}: {_escape(value)}\n" for header, value in zip(headers, row))


def _row_cells(row: tuple[Any, ...], width: int) -> tuple[str, ...]:
    cells = tuple(_cell_text(value) for value in row[:width])
    if len(cells) < width:
        cells = cells + ("",) * (width - len(cells))
    if any(len(cell.encode("utf-8")) > MAX_XLSX_CELL_BYTES for cell in cells):
        raise XlsxParserError("SOURCE_LIMIT_EXCEEDED", "The XLSX cell limit was exceeded.")
    return cells


def _validate_headers(cells: tuple[str, ...]) -> tuple[str, ...]:
    normalized = tuple(cell.strip() for cell in cells)
    keys = tuple(header.casefold() for header in normalized)
    if any(not header for header in normalized) or len(set(keys)) != len(keys):
        raise XlsxParserError(
            "XLSX_HEADER_INVALID",
            "XLSX sheet headers must be non-empty and unique.",
        )
    return normalized


@dataclass(frozen=True)
class XlsxParser:
    parser_id: str = XLSX_PARSER_ID
    parser_version: str = XLSX_PARSER_VERSION
    supported_media_types: tuple[str, ...] = (XLSX_POLICY.media_type,)
    supported_extensions: tuple[str, ...] = (XLSX_POLICY.extension,)

    def parse(self, source: SourceFile) -> tuple[ParsedDocument, ...]:
        if len(source.content) > XLSX_POLICY.max_bytes:
            raise XlsxParserError("SOURCE_LIMIT_EXCEEDED", "The XLSX byte limit was exceeded.")
        try:
            workbook = load_workbook(
                BytesIO(source.content), read_only=True, data_only=True
            )
        except (BadZipFile, InvalidFileException, KeyError, ValueError, OSError) as error:
            raise XlsxParserError("XLSX_INVALID", "The XLSX document is malformed.") from error
        try:
            sheet_names = workbook.sheetnames
            if len(sheet_names) > MAX_XLSX_SHEETS:
                raise XlsxParserError(
                    "SOURCE_LIMIT_EXCEEDED", "The XLSX sheet limit was exceeded."
                )
            documents: list[ParsedDocument] = []
            for sheet_name in sheet_names:
                document = self._parse_sheet(source, workbook[sheet_name], sheet_name)
                if document is not None:
                    documents.append(document)
        finally:
            workbook.close()
        if not documents:
            raise XlsxParserError("EMPTY_DOCUMENT", "The XLSX document has no non-empty sheet.")
        return tuple(documents)

    def _parse_sheet(
        self, source: SourceFile, sheet: Any, sheet_name: str
    ) -> ParsedDocument | None:
        width: int | None = None
        headers: tuple[str, ...] | None = None
        blocks: list[TextBlock] = []
        cursor = 0
        row_count = 0
        document_id = derive_sheet_document_id(
            workspace_id=source.workspace_id,
            file_name=source.file_name,
            sheet_name=sheet_name,
        )
        for row_number, raw_row in enumerate(sheet.iter_rows(values_only=True), start=1):
            if row_number > MAX_XLSX_ROWS:
                raise XlsxParserError("SOURCE_LIMIT_EXCEEDED", "The XLSX row limit was exceeded.")
            if width is None:
                trailing = len(raw_row)
                while trailing > 0 and raw_row[trailing - 1] is None:
                    trailing -= 1
                if trailing == 0:
                    continue
                if trailing > MAX_XLSX_COLUMNS:
                    raise XlsxParserError(
                        "SOURCE_LIMIT_EXCEEDED", "The XLSX column limit was exceeded."
                    )
                width = trailing
                headers = _validate_headers(_row_cells(raw_row, width))
                continue
            row = _row_cells(raw_row, width)
            if not any(cell for cell in row):
                continue
            assert headers is not None
            faithful_text = _faithful_row(headers, row)
            end = cursor + len(faithful_text)
            blocks.append(
                TextBlock(
                    block_id=f"{document_id}:b{len(blocks)}",
                    block_index=len(blocks),
                    kind="table",
                    text=faithful_text,
                    heading_path=(),
                    spans=(
                        SourceSpan(
                            source_id=source.source_id,
                            relative_locator=source.relative_path,
                            row_number=row_number,
                            start_offset=cursor,
                            end_offset=end,
                            offset_basis="parsed_character",
                        ),
                    ),
                    table_data=TableData(
                        state="structured",
                        faithful_text=faithful_text,
                        headers=headers,
                        rows=(row,),
                    ),
                )
            )
            cursor = end
            row_count += 1
        if row_count == 0:
            return None
        return ParsedDocument(
            document_id=document_id,
            source_id=source.source_id,
            logical_key=sheet_name,
            parser_id=self.parser_id,
            parser_version=self.parser_version,
            content_hash=source.content_hash,
            blocks=tuple(blocks),
            source_boundaries=tuple(range(cursor + 1)),
            title=f"{Path(source.file_name).stem} - {sheet_name}",
        )
