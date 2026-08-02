from __future__ import annotations

from hashlib import sha256
from io import BytesIO

import pytest
from openpyxl import Workbook

from backend.core.documents import SourceFile
from backend.loaders.source_file import derive_source_id
from backend.parsers.xlsx_parser import (
    XlsxParser,
    XlsxParserError,
    derive_sheet_document_id,
)


def _workbook_bytes(builder) -> bytes:
    workbook = Workbook()
    builder(workbook)
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _source(content: bytes, file_name: str = "book.xlsx") -> SourceFile:
    source_id = derive_source_id(workspace_id="default", relative_path=file_name)
    digest = sha256(content).hexdigest()
    return SourceFile(
        workspace_id="default",
        source_id=source_id,
        file_name=file_name,
        relative_path=file_name,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        content=content,
        content_hash=digest,
        source_version=digest,
    )


def _build_two_sheets(workbook: Workbook) -> None:
    first = workbook.active
    first.title = "Orders"
    first.append(["name", "amount"])
    first.append(["apple", 3])
    first.append([None, None])
    first.append(["banana", 5])
    second = workbook.create_sheet("Notes")
    second.append(["key", "value"])
    second.append(["x", 1])


def test_xlsx_parser_emits_one_document_per_non_empty_sheet() -> None:
    source = _source(_workbook_bytes(_build_two_sheets))

    documents = XlsxParser().parse(source)

    assert [document.logical_key for document in documents] == ["Orders", "Notes"]
    orders = documents[0]
    assert orders.title == "book - Orders"
    assert orders.document_id == derive_sheet_document_id(
        workspace_id="default", file_name="book.xlsx", sheet_name="Orders"
    )
    # Physical row numbers: header row 1, data rows 2 and 4 (blank row 3 skipped).
    assert [block.spans[0].row_number for block in orders.blocks] == [2, 4]
    assert orders.blocks[0].text == "name: apple\namount: 3\n"
    assert orders.blocks[0].table_data is not None
    assert orders.blocks[0].table_data.headers == ("name", "amount")
    assert orders.blocks[0].table_data.rows == (("apple", "3"),)
    assert orders.source_boundaries[-1] == sum(len(b.text) for b in orders.blocks)


def test_xlsx_parser_reads_cached_formula_value_without_evaluation() -> None:
    def build(workbook: Workbook) -> None:
        sheet = workbook.active
        sheet.title = "Calc"
        sheet["A1"] = "n"
        sheet["B1"] = "total"
        sheet["A2"] = 1
        sheet["B2"] = 2

    source = _source(_workbook_bytes(build))
    document = XlsxParser().parse(source)[0]

    assert document.blocks[0].table_data is not None
    assert document.blocks[0].table_data.rows == (("1", "2"),)


def test_xlsx_parser_skips_empty_sheets_and_rejects_all_empty() -> None:
    def build_one_empty(workbook: Workbook) -> None:
        workbook.active.title = "Empty"
        data = workbook.create_sheet("Data")
        data.append(["h"])
        data.append(["v"])

    documents = XlsxParser().parse(_source(_workbook_bytes(build_one_empty)))
    assert [document.logical_key for document in documents] == ["Data"]

    def build_all_empty(workbook: Workbook) -> None:
        workbook.active.title = "Empty"

    with pytest.raises(XlsxParserError) as captured:
        XlsxParser().parse(_source(_workbook_bytes(build_all_empty)))
    assert captured.value.code == "EMPTY_DOCUMENT"


def test_xlsx_parser_rejects_malformed_zip_and_bad_headers() -> None:
    with pytest.raises(XlsxParserError) as captured:
        XlsxParser().parse(_source(b"PK\x03\x04not really xlsx"))
    assert captured.value.code == "XLSX_INVALID"

    def build_dup_headers(workbook: Workbook) -> None:
        sheet = workbook.active
        sheet.append(["name", "Name"])
        sheet.append(["a", "b"])

    with pytest.raises(XlsxParserError) as captured:
        XlsxParser().parse(_source(_workbook_bytes(build_dup_headers)))
    assert captured.value.code == "XLSX_HEADER_INVALID"
