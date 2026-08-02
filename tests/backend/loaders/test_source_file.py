"""Offline tests for the unified SourceFile loader.

Pins the contract from ``design.md`` SourceFile: safe path resolution and
bounded byte reading are split away from Markdown decoding while preserving
the existing unsafe-name / missing-file / non-Markdown / invalid-UTF-8 /
read-error mappings. Content is LF-normalized exactly like the legacy
``read_text`` pipeline so content_hash and offsets stay byte-for-byte stable.
"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest

from backend.core.graph import DEFAULT_WORKSPACE_ID
from backend.loaders import markdown_source
from backend.loaders.markdown_source import (
    DocumentEncodingError,
    DocumentNameError,
    DocumentNotFoundError,
    DocumentReadError,
    DocumentSizeError,
    MAX_MARKDOWN_BYTES,
    UnsupportedDocumentTypeError,
)
from backend.loaders.source_file import SourceFileLoader, load_source_file


@pytest.fixture
def document_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(markdown_source, "MVP_DOCUMENT_DIRECTORY", tmp_path)
    return tmp_path


def _write(root: Path, name: str, content: bytes | str) -> None:
    data = content.encode("utf-8") if isinstance(content, str) else content
    (root / name).write_bytes(data)


def test_load_returns_immutable_source_file_with_stable_derivation(document_root: Path) -> None:
    _write(document_root, "guide.md", "# Title\nbody\n")
    source = load_source_file(file_name="guide.md")
    expected_content = b"# Title\nbody\n"
    assert source.workspace_id == DEFAULT_WORKSPACE_ID
    assert source.media_type == "text/markdown"
    assert source.file_name == "guide.md"
    assert source.relative_path == "guide.md"
    assert source.content == expected_content
    assert source.content_hash == sha256(expected_content).hexdigest()
    assert source.source_version == source.content_hash
    expected_source_id = sha256(
        f"{DEFAULT_WORKSPACE_ID}\0guide.md".encode("utf-8")
    ).hexdigest()
    assert source.source_id == expected_source_id
    with pytest.raises(Exception):
        source.content = b"different"  # type: ignore[misc]


def test_source_id_is_independent_of_content_but_stable_per_locator(
    document_root: Path,
) -> None:
    _write(document_root, "guide.md", "first")
    first = load_source_file(file_name="guide.md")
    _write(document_root, "guide.md", "second content")
    second = load_source_file(file_name="guide.md")
    assert first.source_id == second.source_id
    assert first.content_hash != second.content_hash


def test_crlf_is_normalized_to_lf_matching_legacy_read_text(document_root: Path) -> None:
    _write(document_root, "crlf.md", "# Heading\r\nbody\r\n")
    source = load_source_file(file_name="crlf.md")
    assert b"\r" not in source.content
    assert source.content == b"# Heading\nbody\n"
    legacy_text = "# Heading\nbody\n"
    assert source.content_hash == sha256(legacy_text.encode("utf-8")).hexdigest()


def test_unsafe_filename_is_rejected_before_reading(document_root: Path) -> None:
    for name in ["", "../secret.md", "nested/guide.md", "C:\\guide.md"]:
        with pytest.raises(DocumentNameError):
            load_source_file(file_name=name)


def test_non_markdown_and_missing_file_map_to_typed_errors(document_root: Path) -> None:
    _write(document_root, "guide.doc", "text")
    with pytest.raises(UnsupportedDocumentTypeError):
        load_source_file(file_name="guide.doc")
    with pytest.raises(DocumentNotFoundError):
        load_source_file(file_name="missing.md")


def test_txt_source_loads_with_newline_normalization(document_root: Path) -> None:
    _write(document_root, "guide.txt", b"a\r\nb\rc\n")
    source = load_source_file(file_name="guide.txt", root=document_root)
    assert source.media_type == "text/plain"
    assert source.content == b"a\nb\nc\n"


def test_invalid_utf8_is_detected_at_load_time(document_root: Path) -> None:
    _write(document_root, "bad.md", b"\xff\xfe# not utf-8")
    with pytest.raises(DocumentEncodingError):
        load_source_file(file_name="bad.md")


def test_oversized_source_is_rejected_before_full_read(document_root: Path) -> None:
    _write(document_root, "large.md", b"x" * (MAX_MARKDOWN_BYTES + 1))
    with pytest.raises(DocumentSizeError, match="2 MiB"):
        load_source_file(file_name="large.md")


def test_read_failure_maps_to_document_read_error(
    document_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(document_root, "guide.md", "# x\n")

    def _raise_open(self: Path, *_: object, **__: object) -> None:
        raise OSError("simulated read failure")

    monkeypatch.setattr(Path, "open", _raise_open)
    with pytest.raises(DocumentReadError):
        load_source_file(file_name="guide.md")


def test_source_file_loader_load_produces_same_snapshot_as_function(
    document_root: Path,
) -> None:
    _write(document_root, "guide.md", "# Title\n")
    loader = SourceFileLoader(root=document_root)
    source = loader.load("guide.md")
    assert source == load_source_file(file_name="guide.md", root=document_root)
