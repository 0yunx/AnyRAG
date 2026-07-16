"""Offline tests for fixed-directory Markdown loading."""

from hashlib import sha256
from pathlib import Path

import pytest

from backend.loaders import markdown_source
from backend.loaders.markdown_source import (
    DocumentNameError,
    DocumentNotFoundError,
    UnsupportedDocumentTypeError,
    read_markdown_document,
    resolve_markdown_path,
)


@pytest.fixture
def document_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Added isolated root: validates source policy without using real project files.
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    return tmp_path


def test_read_markdown_derives_stable_ids(document_root: Path) -> None:
    text = "# AnyRAG\n"
    (document_root / "guide.md").write_text(text, encoding="utf-8")
    document = read_markdown_document(file_name="guide.md")
    assert document.document_id == sha256(b"guide.md").hexdigest()
    assert document.content_hash == sha256(text.encode()).hexdigest()
    assert document.text == text


@pytest.mark.parametrize("file_name", ["", "../secret.md", "nested/guide.md", "C:\\guide.md"])
def test_unsafe_filename_is_rejected(file_name: str) -> None:
    with pytest.raises(DocumentNameError):
        resolve_markdown_path(file_name=file_name)


def test_non_markdown_and_missing_file_are_typed(document_root: Path) -> None:
    (document_root / "guide.txt").write_text("text", encoding="utf-8")
    with pytest.raises(UnsupportedDocumentTypeError):
        resolve_markdown_path(file_name="guide.txt")
    with pytest.raises(DocumentNotFoundError):
        resolve_markdown_path(file_name="missing.md")
