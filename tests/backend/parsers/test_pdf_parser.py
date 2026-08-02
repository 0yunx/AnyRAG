from __future__ import annotations

import base64
from dataclasses import replace
from hashlib import sha256

import pymupdf
import pytest

from backend.core.documents import SourceFile
from backend.loaders.document_source import PDF_POLICY
from backend.loaders.source_file import derive_source_id
from backend.parsers.pdf_parser import PdfParser, PdfParserError

_ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUB"
    "AScY42YAAAAASUVORK5CYII="
)


def _source(content: bytes, file_name: str = "report.pdf") -> SourceFile:
    source_id = derive_source_id(workspace_id="default", relative_path=file_name)
    digest = sha256(content).hexdigest()
    return SourceFile(
        workspace_id="default",
        source_id=source_id,
        file_name=file_name,
        relative_path=file_name,
        media_type="application/pdf",
        content=content,
        content_hash=digest,
        source_version=digest,
    )


def _pdf(*pages: str, title: str | None = None, image_pages: tuple[int, ...] = ()) -> bytes:
    document = pymupdf.open()
    for index, text in enumerate(pages):
        page = document.new_page()
        if text:
            page.insert_text((72, 72), text)
        if index in image_pages:
            page.insert_image(pymupdf.Rect(100, 100, 120, 120), stream=_ONE_PIXEL_PNG)
    if title is not None:
        document.set_metadata({"title": title})
    payload = document.tobytes()
    document.close()
    return payload


def _draw_table(page: pymupdf.Page, *, rows: tuple[tuple[str, str], ...]) -> None:
    y_positions = tuple(40 + 40 * index for index in range(len(rows) + 2))
    x_positions = (40, 140, 240)
    for x_position in x_positions:
        page.draw_line((x_position, y_positions[0]), (x_position, y_positions[-1]))
    for y_position in y_positions:
        page.draw_line((x_positions[0], y_position), (x_positions[-1], y_position))
    for row_index, row in enumerate((("Name", "Value"), *rows)):
        for column_index, text in enumerate(row):
            page.insert_text(
                (55 + 100 * column_index, 65 + 40 * row_index),
                text,
            )


def _table_pdf() -> bytes:
    document = pymupdf.open()
    page = document.new_page(width=300, height=220)
    _draw_table(page, rows=(("A", "1"), ("B", "2")))
    payload = document.tobytes()
    document.close()
    return payload


def _captioned_table_pdf() -> bytes:
    document = pymupdf.open()
    page = document.new_page(width=300, height=260)
    _draw_table(page, rows=(("A", "1"), ("B", "2")))
    # The glyph bbox crosses the table's top border while its center remains
    # above the table. Any-overlap suppression used to discard this caption.
    page.insert_text((5, 42), "Caption above table")
    payload = document.tobytes()
    document.close()
    return payload


def _cross_page_table_pdf() -> bytes:
    document = pymupdf.open()
    for rows in ((("A", "1"),), (("B", "2"),)):
        page = document.new_page(width=300, height=220)
        _draw_table(page, rows=rows)
    payload = document.tobytes()
    document.close()
    return payload


def test_pdf_parser_preserves_page_order_and_metadata_title() -> None:
    document = PdfParser().parse(_source(_pdf("First page", "Second page", title=" Report ")))[0]

    assert document.title == "Report"
    assert [block.spans[0].page_number for block in document.blocks] == [1, 2]
    assert "First page" in document.blocks[0].text
    assert "Second page" in document.blocks[1].text


def test_pdf_parser_dependency_is_pinned_to_supported_minor() -> None:
    assert pymupdf.VersionBind.startswith("1.28.")


def test_pdf_parser_structures_reliable_table_without_duplicate_prose() -> None:
    document = PdfParser().parse(_source(_table_pdf(), "table.pdf"))[0]

    assert len(document.blocks) == 1
    block = document.blocks[0]
    assert block.kind == "table"
    assert block.table_data is not None
    assert block.table_data.state == "structured"
    assert block.table_data.headers == ("Name", "Value")
    assert block.table_data.rows == (("A", "1"), ("B", "2"))
    assert block.text.count("Name") == 1


def test_pdf_parser_preserves_caption_that_only_touches_table_boundary() -> None:
    document = PdfParser().parse(_source(_captioned_table_pdf(), "captioned.pdf"))[0]

    assert [block.kind for block in document.blocks] == ["prose", "table"]
    assert document.blocks[0].text == "Caption above table\n"
    assert sum(block.text.count("Name") for block in document.blocks) == 1


def test_pdf_parser_downgrades_cross_page_table_without_text_loss() -> None:
    document = PdfParser().parse(_source(_cross_page_table_pdf(), "continued.pdf"))[0]

    assert [block.spans[0].page_number for block in document.blocks] == [1, 2]
    assert all(block.table_data is not None for block in document.blocks)
    assert [block.table_data.state for block in document.blocks if block.table_data] == [
        "text_only",
        "text_only",
    ]
    assert "A | 1" in document.blocks[0].text
    assert "B | 2" in document.blocks[1].text


@pytest.mark.parametrize("title", [None, "", "bad\x00title", "x" * 257])
def test_pdf_parser_uses_safe_filename_title_fallback(title: str | None) -> None:
    document = PdfParser().parse(_source(_pdf("Body", title=title), "quarterly.pdf"))[0]

    assert document.title == "quarterly"


def test_pdf_title_does_not_change_document_identity() -> None:
    first = PdfParser().parse(_source(_pdf("Body", title="First")))[0]
    second = PdfParser().parse(_source(_pdf("Body", title="Second")))[0]

    assert first.document_id == second.document_id


def test_mixed_pdf_records_skipped_image_page_diagnostic() -> None:
    document = PdfParser().parse(_source(_pdf("Text page", "", image_pages=(1,))))[0]

    assert [(item.code, item.page_number) for item in document.diagnostics] == [
        ("OCR_SKIPPED_PAGE", 2)
    ]


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (_pdf("", image_pages=(0,)), "OCR_REQUIRED"),
        (_pdf(""), "EMPTY_DOCUMENT"),
        (b"%PDF-not-valid", "INVALID_PDF"),
    ],
)
def test_pdf_parser_returns_stable_empty_and_invalid_codes(content: bytes, code: str) -> None:
    with pytest.raises(PdfParserError) as caught:
        PdfParser().parse(_source(content))

    assert caught.value.code == code


def test_pdf_parser_rejects_password_protected_input() -> None:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Secret")
    content = document.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner",
        user_pw="secret",
    )
    document.close()

    with pytest.raises(PdfParserError) as caught:
        PdfParser().parse(_source(content))

    assert caught.value.code == "PDF_PASSWORD_REQUIRED"


def test_pdf_parser_enforces_page_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("backend.parsers.pdf_parser.MAX_PDF_PAGES", 1)

    assert PdfParser().parse(_source(_pdf("one")))[0].blocks

    with pytest.raises(PdfParserError) as caught:
        PdfParser().parse(_source(_pdf("one", "two")))

    assert caught.value.code == "SOURCE_LIMIT_EXCEEDED"


def test_pdf_parser_enforces_extracted_text_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("backend.parsers.pdf_parser.MAX_PDF_EXTRACTED_TEXT_BYTES", 4)

    assert PdfParser().parse(_source(_pdf("abc")))[0].blocks

    with pytest.raises(PdfParserError) as caught:
        PdfParser().parse(_source(_pdf("more than four bytes")))

    assert caught.value.code == "SOURCE_LIMIT_EXCEEDED"


def test_pdf_parser_enforces_byte_limit_at_exact_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source(_pdf("Body"))
    monkeypatch.setattr(
        "backend.parsers.pdf_parser.PDF_POLICY",
        replace(PDF_POLICY, max_bytes=len(source.content)),
    )
    assert PdfParser().parse(source)[0].blocks

    monkeypatch.setattr(
        "backend.parsers.pdf_parser.PDF_POLICY",
        replace(PDF_POLICY, max_bytes=len(source.content) - 1),
    )
    with pytest.raises(PdfParserError) as caught:
        PdfParser().parse(source)
    assert caught.value.code == "SOURCE_LIMIT_EXCEEDED"


class _FakeDescriber:
    def __init__(self, result: str = " scanned page text ") -> None:
        self.calls: list[tuple[bytes, str]] = []
        self.result = result

    def describe(self, *, image_bytes: bytes, mime_type: str, hint: str) -> str:
        self.calls.append((image_bytes, mime_type))
        return self.result


def test_vision_describer_transcribes_raster_page() -> None:
    source = _source(_pdf("", image_pages=(0,)))
    describer = _FakeDescriber()

    document = PdfParser(image_describer=describer).parse(source)[0]

    assert [block.text for block in document.blocks] == ["[图片] scanned page text\n"]
    assert document.blocks[0].spans[0].page_number == 1
    assert document.diagnostics == ()
    assert len(describer.calls) == 1
    assert describer.calls[0][1] == "image/png"


def test_vision_describer_failure_degrades_to_placeholder_and_diagnostic() -> None:
    class _Failing:
        def describe(self, *, image_bytes: bytes, mime_type: str, hint: str) -> str:
            raise RuntimeError("down")

    source = _source(_pdf("", image_pages=(0,)))
    document = PdfParser(image_describer=_Failing()).parse(source)[0]

    assert [block.text for block in document.blocks] == ["[图片理解失败]\n"]
    assert [item.code for item in document.diagnostics] == ["VISION_DESCRIBE_FAILED"]
    assert document.diagnostics[0].page_number == 1


def test_vision_budget_skips_extra_images_with_diagnostic() -> None:
    source = _source(_pdf("body text", image_pages=(0,)))
    describer = _FakeDescriber()

    document = PdfParser(image_describer=describer, vision_budget=0).parse(source)[0]

    assert [block.text for block in document.blocks] == ["body text\n"]
    assert [item.code for item in document.diagnostics] == ["VISION_IMAGE_SKIPPED"]
    assert describer.calls == []


def test_vision_keeps_text_blocks_and_appends_image_text_after() -> None:
    source = _source(_pdf("body text", image_pages=(0,)))
    describer = _FakeDescriber("chart")

    document = PdfParser(image_describer=describer).parse(source)[0]

    assert [block.text for block in document.blocks] == ["body text\n", "[图片] chart\n"]
    assert all(block.spans[0].page_number == 1 for block in document.blocks)


def test_without_describer_raster_behavior_is_unchanged() -> None:
    raster_only = _source(_pdf("", image_pages=(0,)))
    with pytest.raises(PdfParserError) as captured:
        PdfParser().parse(raster_only)
    assert captured.value.code == "OCR_REQUIRED"

    mixed = PdfParser().parse(_source(_pdf("", "text", image_pages=(0,))))[0]
    assert [item.code for item in mixed.diagnostics] == ["OCR_SKIPPED_PAGE"]
