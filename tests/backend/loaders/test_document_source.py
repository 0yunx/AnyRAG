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
