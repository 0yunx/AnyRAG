from __future__ import annotations

from hashlib import sha256
from io import BytesIO

import pytest
from docx import Document

from backend.core.documents import SourceFile
from backend.loaders.source_file import derive_source_id
from backend.parsers.docx_parser import DocxParser, DocxParserError
from backend.vision.contracts import IMAGE_FAILURE_PLACEHOLDER


def _docx_bytes(builder) -> bytes:
    document = Document()
    builder(document)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _source(content: bytes, file_name: str = "report.docx") -> SourceFile:
    source_id = derive_source_id(workspace_id="default", relative_path=file_name)
    digest = sha256(content).hexdigest()
    return SourceFile(
        workspace_id="default",
        source_id=source_id,
        file_name=file_name,
        relative_path=file_name,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        content=content,
        content_hash=digest,
        source_version=digest,
    )


def test_docx_parser_preserves_headings_paragraphs_and_tables() -> None:
    def build(document: Document) -> None:
        document.add_heading("Intro", level=1)
        document.add_paragraph("first body")
        document.add_heading("Details", level=2)
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "name"
        table.cell(0, 1).text = "value"
        table.cell(1, 0).text = "alpha"
        table.cell(1, 1).text = "1"

    parsed = DocxParser().parse(_source(_docx_bytes(build)))[0]

    kinds = [block.kind for block in parsed.blocks]
    assert kinds == ["heading", "prose", "heading", "table"]
    assert parsed.blocks[0].text == "Intro\n"
    assert parsed.blocks[0].heading_path == ("Intro",)
    assert parsed.blocks[1].heading_path == ("Intro",)
    assert parsed.blocks[2].heading_path == ("Intro", "Details")
    table_block = parsed.blocks[3]
    assert table_block.table_data is not None
    assert table_block.table_data.state == "structured"
    assert table_block.table_data.headers == ("name", "value")
    assert table_block.table_data.rows == (("alpha", "1"),)
    assert table_block.heading_path == ("Intro", "Details")
    assert parsed.source_boundaries[-1] == sum(len(b.text) for b in parsed.blocks)


def test_docx_parser_rejects_empty_and_malformed() -> None:
    with pytest.raises(DocxParserError) as captured:
        DocxParser().parse(_source(_docx_bytes(lambda document: None)))
    assert captured.value.code == "EMPTY_DOCUMENT"

    with pytest.raises(DocxParserError) as captured:
        DocxParser().parse(_source(b"PK\x03\x04not a docx"))
    assert captured.value.code == "DOCX_INVALID"


class _FakeDescriber:
    def __init__(self, result: str = "a chart of sales") -> None:
        self.calls: list[tuple[bytes, str]] = []
        self.result = result

    def describe(self, *, image_bytes: bytes, mime_type: str, hint: str) -> str:
        self.calls.append((image_bytes, mime_type))
        return self.result


def _png_bytes() -> bytes:
    # Minimal valid 1x1 transparent PNG.
    import base64

    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
        "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
    )


def test_docx_parser_transcribes_inline_image_in_order() -> None:
    image = _png_bytes()

    def build(document: Document) -> None:
        document.add_paragraph("before")
        run = document.add_paragraph().add_run()
        run.add_picture(BytesIO(image))
        document.add_paragraph("after")

    describer = _FakeDescriber()
    parsed = DocxParser(image_describer=describer).parse(_source(_docx_bytes(build)))[0]

    assert [block.text for block in parsed.blocks] == [
        "before\n",
        "[图片] a chart of sales\n",
        "after\n",
    ]
    assert len(describer.calls) == 1
    assert parsed.diagnostics == ()


def test_docx_parser_image_failure_degrades_with_diagnostic() -> None:
    image = _png_bytes()

    def build(document: Document) -> None:
        run = document.add_paragraph().add_run()
        run.add_picture(BytesIO(image))
        document.add_paragraph("body")

    class _FailingDescriber:
        def describe(self, *, image_bytes: bytes, mime_type: str, hint: str) -> str:
            raise RuntimeError("provider down")

    parsed = DocxParser(image_describer=_FailingDescriber()).parse(
        _source(_docx_bytes(build))
    )[0]

    assert [block.text for block in parsed.blocks] == [
        IMAGE_FAILURE_PLACEHOLDER + "\n",
        "body\n",
    ]
    assert [item.code for item in parsed.diagnostics] == ["VISION_DESCRIBE_FAILED"]


def test_docx_parser_without_describer_skips_image_with_diagnostic() -> None:
    image = _png_bytes()

    def build(document: Document) -> None:
        run = document.add_paragraph().add_run()
        run.add_picture(BytesIO(image))
        document.add_paragraph("body")

    parsed = DocxParser().parse(_source(_docx_bytes(build)))[0]

    assert [block.text for block in parsed.blocks] == ["[图片]\n", "body\n"]
    assert [item.code for item in parsed.diagnostics] == ["VISION_IMAGE_SKIPPED"]


def test_docx_parser_vision_budget_skips_extra_images() -> None:
    image = _png_bytes()

    def build(document: Document) -> None:
        for _ in range(2):
            run = document.add_paragraph().add_run()
            run.add_picture(BytesIO(image))
        document.add_paragraph("body")

    describer = _FakeDescriber()
    parsed = DocxParser(image_describer=describer, vision_budget=1).parse(
        _source(_docx_bytes(build))
    )[0]

    assert [block.text for block in parsed.blocks] == [
        "[图片] a chart of sales\n",
        "[图片]\n",
        "body\n",
    ]
    assert len(describer.calls) == 1
    assert [item.code for item in parsed.diagnostics] == ["VISION_IMAGE_SKIPPED"]
