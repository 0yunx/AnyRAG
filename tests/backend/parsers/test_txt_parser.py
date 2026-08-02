from __future__ import annotations

from hashlib import sha256

import pytest

from backend.core.documents import SourceFile
from backend.loaders.source_file import derive_source_id
from backend.parsers.txt_parser import TxtParser, TxtParserError


def _source(text: str, file_name: str = "notes.txt") -> SourceFile:
    content = text.encode("utf-8")
    source_id = derive_source_id(workspace_id="default", relative_path=file_name)
    digest = sha256(content).hexdigest()
    return SourceFile(
        workspace_id="default",
        source_id=source_id,
        file_name=file_name,
        relative_path=file_name,
        media_type="text/plain",
        content=content,
        content_hash=digest,
        source_version=digest,
    )


def test_txt_parser_splits_blank_line_paragraphs() -> None:
    document = TxtParser().parse(_source("first line\nsecond line\n\nthird\n"))[0]

    assert document.title == "notes"
    assert document.logical_key == "root"
    assert [block.text for block in document.blocks] == [
        "first line\nsecond line\n",
        "third\n",
    ]
    assert all(block.kind == "prose" for block in document.blocks)
    assert document.source_boundaries[-1] == sum(len(b.text) for b in document.blocks)


def test_txt_parser_normalizes_crlf_and_bom() -> None:
    document = TxtParser().parse(_source("\ufeffa\r\nb\r\n\r\nc\r\n"))[0]

    assert [block.text for block in document.blocks] == ["a\nb\n", "c\n"]


def test_txt_parser_rejects_invalid_encoding_and_oversize() -> None:
    content = b"\xff\xfe\x00"
    source_id = derive_source_id(workspace_id="default", relative_path="bad.txt")
    digest = sha256(content).hexdigest()
    bad = SourceFile(
        workspace_id="default",
        source_id=source_id,
        file_name="bad.txt",
        relative_path="bad.txt",
        media_type="text/plain",
        content=content,
        content_hash=digest,
        source_version=digest,
    )
    with pytest.raises(TxtParserError) as captured:
        TxtParser().parse(bad)
    assert captured.value.code == "TXT_INVALID_ENCODING"

    empty = TxtParser().parse(_source(""))[0]
    assert empty.blocks == ()
    assert empty.source_boundaries == (0,)
