from __future__ import annotations

import pytest

from backend.loaders.document_source import (
    CSV_POLICY,
    MARKDOWN_POLICY,
    PDF_POLICY,
    DocumentContentError,
    DocumentFormatPolicy,
    DocumentMediaMismatchError,
    DocumentSizeError,
    policy_for_file_name,
    validate_media_type,
    validate_source_content,
)


@pytest.mark.parametrize(
    ("file_name", "expected"),
    [("a.md", MARKDOWN_POLICY), ("a.PDF", PDF_POLICY), ("a.csv", CSV_POLICY)],
)
def test_format_policy_is_selected_by_normalized_extension(
    file_name: str, expected: DocumentFormatPolicy
) -> None:
    assert policy_for_file_name(file_name) is expected


def test_declared_media_type_must_match_extension() -> None:
    assert validate_media_type("report.pdf", "application/pdf; charset=binary") is PDF_POLICY
    with pytest.raises(DocumentMediaMismatchError):
        validate_media_type("report.pdf", "text/csv")


def test_source_content_enforces_policy_limit_and_pdf_signature() -> None:
    tiny = DocumentFormatPolicy(".bin", "application/octet-stream", 3, None)
    with pytest.raises(DocumentSizeError):
        validate_source_content(policy=tiny, content=b"1234")
    with pytest.raises(DocumentContentError):
        validate_source_content(policy=PDF_POLICY, content=b"not a pdf")

def test_new_format_policies_selected_and_media_validated() -> None:
    from backend.loaders.document_source import DOCX_POLICY, TXT_POLICY, XLSX_POLICY

    assert policy_for_file_name("notes.TXT") is TXT_POLICY
    assert policy_for_file_name("book.xlsx") is XLSX_POLICY
    assert policy_for_file_name("report.docx") is DOCX_POLICY
    assert validate_media_type("notes.txt", "text/plain; charset=utf-8") is TXT_POLICY
    assert (
        validate_media_type(
            "book.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        is XLSX_POLICY
    )
    with pytest.raises(DocumentMediaMismatchError):
        validate_media_type("report.docx", "application/pdf")


def test_zip_policy_content_signature() -> None:
    from backend.loaders.document_source import DOCX_POLICY, XLSX_POLICY

    with pytest.raises(DocumentContentError):
        validate_source_content(policy=XLSX_POLICY, content=b"not a zip archive")
    with pytest.raises(DocumentContentError):
        validate_source_content(policy=DOCX_POLICY, content=b"%PDF-1.7 fake")
    assert (
        validate_source_content(policy=XLSX_POLICY, content=b"PK\x03\x04rest")
        == b"PK\x03\x04rest"
    )
