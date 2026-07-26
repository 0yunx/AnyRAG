"""Deterministic UTF-8 CSV Parser for the unified document pipeline."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from io import StringIO
from pathlib import Path

from backend.core.documents import (
    DocumentParseError,
    ParsedDocument,
    SourceFile,
    SourceSpan,
    TableData,
    TextBlock,
)
from backend.loaders.document_source import CSV_POLICY
from backend.loaders.source_file import derive_document_id

CSV_PARSER_ID = "csv"
CSV_PARSER_VERSION = "csv-v1"
MAX_CSV_ROWS = 100_000
MAX_CSV_COLUMNS = 256
MAX_CSV_CELL_BYTES = 64 * 1024
_DELIMITERS = (",", ";", "\t", "|")


class CsvParserError(DocumentParseError):
    """A safe CSV Parser failure."""


def _records(text: str, delimiter: str) -> list[tuple[int, list[str]]]:
    stream = StringIO(text, newline="")
    reader = csv.reader(stream, delimiter=delimiter, strict=True)
    output: list[tuple[int, list[str]]] = []
    try:
        while True:
            start_line = reader.line_num + 1
            try:
                row = next(reader)
            except StopIteration:
                break
            if not row:
                continue
            output.append((start_line, row))
    except csv.Error as error:
        raise CsvParserError("CSV_INVALID", "The CSV document is malformed.") from error
    return output


def _detect_delimiter(text: str) -> str:
    candidates: list[str] = []
    for delimiter in _DELIMITERS:
        try:
            records = _records(text, delimiter)
        except CsvParserError:
            continue
        if not records:
            continue
        width = len(records[0][1])
        if width > 1:
            candidates.append(delimiter)
    if len(candidates) != 1:
        raise CsvParserError(
            "CSV_DIALECT_AMBIGUOUS",
            "The CSV delimiter could not be determined uniquely.",
        )
    return candidates[0]


def _validate_headers(headers: list[str]) -> tuple[str, ...]:
    if len(headers) > MAX_CSV_COLUMNS:
        raise CsvParserError("SOURCE_LIMIT_EXCEEDED", "The CSV column limit was exceeded.")
    if any(len(header.encode("utf-8")) > MAX_CSV_CELL_BYTES for header in headers):
        raise CsvParserError("SOURCE_LIMIT_EXCEEDED", "The CSV cell limit was exceeded.")
    normalized = tuple(header.strip() for header in headers)
    keys = tuple(header.casefold() for header in normalized)
    if any(not header for header in normalized) or len(set(keys)) != len(keys):
        raise CsvParserError(
            "CSV_HEADER_INVALID",
            "CSV headers must be non-empty and unique.",
        )
    return normalized


def _validate_cells(row: list[str], width: int) -> tuple[str, ...]:
    if len(row) != width:
        raise CsvParserError(
            "CSV_ROW_WIDTH_INVALID",
            "Every CSV row must match the header width.",
        )
    if any(len(cell.encode("utf-8")) > MAX_CSV_CELL_BYTES for cell in row):
        raise CsvParserError("SOURCE_LIMIT_EXCEEDED", "The CSV cell limit was exceeded.")
    return tuple(row)


def _faithful_row(headers: tuple[str, ...], row: tuple[str, ...]) -> str:
    def escape(value: str) -> str:
        return value.replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n")

    return "".join(f"{header}: {escape(value)}\n" for header, value in zip(headers, row))


@dataclass(frozen=True)
class CsvParser:
    parser_id: str = CSV_PARSER_ID
    parser_version: str = CSV_PARSER_VERSION
    supported_media_types: tuple[str, ...] = (CSV_POLICY.media_type,)
    supported_extensions: tuple[str, ...] = (CSV_POLICY.extension,)

    def parse(self, source: SourceFile) -> tuple[ParsedDocument, ...]:
        if len(source.content) > CSV_POLICY.max_bytes:
            raise CsvParserError("SOURCE_LIMIT_EXCEEDED", "The CSV byte limit was exceeded.")
        # Let the project-owned byte checks produce the stable limit error.
        csv.field_size_limit(max(csv.field_size_limit(), CSV_POLICY.max_bytes))
        try:
            text = source.content.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise CsvParserError("CSV_INVALID_ENCODING", "The CSV must be valid UTF-8.") from error
        delimiter = _detect_delimiter(text)
        records = _records(text, delimiter)
        if not records:
            raise CsvParserError("CSV_HEADER_INVALID", "The CSV requires a header row.")
        headers = _validate_headers(records[0][1])
        rows = records[1:]
        if len(rows) > MAX_CSV_ROWS:
            raise CsvParserError("SOURCE_LIMIT_EXCEEDED", "The CSV row limit was exceeded.")

        document_id = derive_document_id(
            workspace_id=source.workspace_id,
            file_name=source.file_name,
        )
        blocks: list[TextBlock] = []
        cursor = 0
        for row_number, raw_row in rows:
            row = _validate_cells(raw_row, len(headers))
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
            ),
        )
