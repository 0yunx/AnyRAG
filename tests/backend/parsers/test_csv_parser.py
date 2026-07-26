from __future__ import annotations

from dataclasses import replace
from hashlib import sha256

import pytest

from backend.core.documents import SourceFile
from backend.loaders.document_source import CSV_POLICY
from backend.loaders.source_file import derive_source_id
from backend.parsers.csv_parser import CsvParser, CsvParserError


def _source(text: str, file_name: str = "rows.csv") -> SourceFile:
    content = text.encode("utf-8")
    source_id = derive_source_id(workspace_id="default", relative_path=file_name)
    digest = sha256(content).hexdigest()
    return SourceFile(
        workspace_id="default",
        source_id=source_id,
        file_name=file_name,
        relative_path=file_name,
        media_type="text/csv",
        content=content,
        content_hash=digest,
        source_version=digest,
    )


def _source_bytes(content: bytes, file_name: str = "rows.csv") -> SourceFile:
    source_id = derive_source_id(workspace_id="default", relative_path=file_name)
    digest = sha256(content).hexdigest()
    return SourceFile(
        workspace_id="default",
        source_id=source_id,
        file_name=file_name,
        relative_path=file_name,
        media_type="text/csv",
        content=content,
        content_hash=digest,
        source_version=digest,
    )


@pytest.mark.parametrize("delimiter", [",", ";", "\t", "|"])
def test_csv_parser_preserves_headers_rows_and_physical_row_numbers(delimiter: str) -> None:
    source = _source(
        f"name{delimiter}note\nAlice{delimiter}hello\n\nBob{delimiter}world\n"
    )

    document = CsvParser().parse(source)[0]

    assert document.title == "rows"
    assert [block.spans[0].row_number for block in document.blocks] == [2, 4]
    assert document.blocks[0].table_data is not None
    assert document.blocks[0].table_data.headers == ("name", "note")
    assert document.blocks[0].table_data.rows == (("Alice", "hello"),)
    assert document.blocks[0].text == "name: Alice\nnote: hello\n"


def test_csv_parser_accepts_bom_and_escapes_embedded_newlines() -> None:
    source = _source("\ufeffname,note\nAlice,\"line one\nline two\"\n")

    block = CsvParser().parse(source)[0].blocks[0]

    assert block.spans[0].row_number == 2
    assert block.table_data is not None
    assert block.table_data.rows == (("Alice", "line one\nline two"),)
    assert block.text == "name: Alice\nnote: line one\\nline two\n"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("a,a\n1,2\n", "CSV_HEADER_INVALID"),
        ("a,\n1,2\n", "CSV_HEADER_INVALID"),
        ("a,b\n1\n", "CSV_ROW_WIDTH_INVALID"),
        ("a\n1\n", "CSV_DIALECT_AMBIGUOUS"),
    ],
)
def test_csv_parser_returns_stable_validation_codes(text: str, code: str) -> None:
    with pytest.raises(CsvParserError) as caught:
        CsvParser().parse(_source(text))

    assert caught.value.code == code


def test_csv_parser_accepts_header_only_as_zero_block_document() -> None:
    document = CsvParser().parse(_source("a,b\n"))[0]

    assert document.blocks == ()
    assert document.source_boundaries == (0,)


def test_csv_parser_enforces_row_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("backend.parsers.csv_parser.MAX_CSV_ROWS", 1)

    assert len(CsvParser().parse(_source("a,b\n1,2\n"))[0].blocks) == 1

    with pytest.raises(CsvParserError) as caught:
        CsvParser().parse(_source("a,b\n1,2\n3,4\n"))

    assert caught.value.code == "SOURCE_LIMIT_EXCEEDED"


def test_csv_parser_rejects_invalid_utf8() -> None:
    with pytest.raises(CsvParserError) as caught:
        CsvParser().parse(_source_bytes(b"name,value\n\xff,one\n"))

    assert caught.value.code == "CSV_INVALID_ENCODING"


def test_csv_parser_enforces_column_and_cell_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("backend.parsers.csv_parser.MAX_CSV_COLUMNS", 2)
    assert CsvParser().parse(_source("a,b\n1,2\n"))[0].blocks

    monkeypatch.setattr("backend.parsers.csv_parser.MAX_CSV_COLUMNS", 1)
    with pytest.raises(CsvParserError) as columns:
        CsvParser().parse(_source("a,b\n1,2\n"))
    assert columns.value.code == "SOURCE_LIMIT_EXCEEDED"

    monkeypatch.setattr("backend.parsers.csv_parser.MAX_CSV_COLUMNS", 256)
    monkeypatch.setattr("backend.parsers.csv_parser.MAX_CSV_CELL_BYTES", 3)
    assert CsvParser().parse(_source("a,b\nabc,2\n"))[0].blocks

    monkeypatch.setattr("backend.parsers.csv_parser.MAX_CSV_CELL_BYTES", 2)
    with pytest.raises(CsvParserError) as cell:
        CsvParser().parse(_source("a,b\nabc,2\n"))
    assert cell.value.code == "SOURCE_LIMIT_EXCEEDED"

    with pytest.raises(CsvParserError) as header:
        CsvParser().parse(_source("abc,b\n1,2\n"))
    assert header.value.code == "SOURCE_LIMIT_EXCEEDED"


def test_csv_parser_maps_large_stdlib_fields_to_source_limit() -> None:
    oversized_cell = "x" * (128 * 1024 + 1)

    with pytest.raises(CsvParserError) as caught:
        CsvParser().parse(_source(f"name,value\n{oversized_cell},one\n"))

    assert caught.value.code == "SOURCE_LIMIT_EXCEEDED"


def test_csv_parser_enforces_byte_limit_at_exact_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source("a,b\n1,2\n")
    monkeypatch.setattr(
        "backend.parsers.csv_parser.CSV_POLICY",
        replace(CSV_POLICY, max_bytes=len(source.content)),
    )
    assert CsvParser().parse(source)[0].blocks

    monkeypatch.setattr(
        "backend.parsers.csv_parser.CSV_POLICY",
        replace(CSV_POLICY, max_bytes=len(source.content) - 1),
    )
    with pytest.raises(CsvParserError) as caught:
        CsvParser().parse(source)
    assert caught.value.code == "SOURCE_LIMIT_EXCEEDED"
