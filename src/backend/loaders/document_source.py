"""Format-neutral local document source policy and safe path handling."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

MVP_DOCUMENT_DIRECTORY = Path("data/documents")
MIB = 1024 * 1024


class DocumentNameError(ValueError):
    """Raised for an unsafe source filename."""


class UnsupportedDocumentTypeError(DocumentNameError):
    """Raised when a source extension is not supported."""


class DocumentMediaMismatchError(DocumentNameError):
    """Raised when the declared media type disagrees with the extension."""


class DocumentNotFoundError(FileNotFoundError):
    """Raised for an absent fixed-root source file."""


class DocumentEncodingError(UnicodeError):
    """Raised when a text source is not valid UTF-8."""


class DocumentReadError(OSError):
    """Raised for safe non-encoding file-read failures."""


class DocumentSizeError(ValueError):
    """Raised when one source exceeds its format-specific byte limit."""


class DocumentContentError(ValueError):
    """Raised when bytes do not match the selected source format."""


@dataclass(frozen=True)
class DocumentFormatPolicy:
    extension: str
    media_type: str
    max_bytes: int
    text_encoding: str | None


MARKDOWN_POLICY = DocumentFormatPolicy(".md", "text/markdown", 2 * MIB, "utf-8")
TXT_POLICY = DocumentFormatPolicy(".txt", "text/plain", 2 * MIB, "utf-8")
PDF_POLICY = DocumentFormatPolicy(".pdf", "application/pdf", 50 * MIB, None)
CSV_POLICY = DocumentFormatPolicy(".csv", "text/csv", 20 * MIB, "utf-8")
XLSX_POLICY = DocumentFormatPolicy(
    ".xlsx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    20 * MIB,
    None,
)
DOCX_POLICY = DocumentFormatPolicy(
    ".docx",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    50 * MIB,
    None,
)
ZIP_POLICIES = (XLSX_POLICY, DOCX_POLICY)
DOCUMENT_FORMAT_POLICIES = (
    MARKDOWN_POLICY,
    TXT_POLICY,
    PDF_POLICY,
    CSV_POLICY,
    XLSX_POLICY,
    DOCX_POLICY,
)
_POLICY_BY_EXTENSION = {policy.extension: policy for policy in DOCUMENT_FORMAT_POLICIES}


def validate_document_name(file_name: str) -> str:
    """Validate one browser-supplied filename and supported extension."""
    if not file_name or not file_name.strip() or "/" in file_name or "\\" in file_name:
        raise DocumentNameError("A single document filename is required.")
    supplied = Path(file_name)
    if supplied.is_absolute() or supplied.drive or file_name in {".", ".."}:
        raise DocumentNameError("A relative document filename is required.")
    if supplied.suffix.casefold() not in _POLICY_BY_EXTENSION:
        raise UnsupportedDocumentTypeError(
            "Only Markdown, TXT, PDF, CSV, XLSX, and DOCX documents are supported."
        )
    return file_name


def policy_for_file_name(file_name: str) -> DocumentFormatPolicy:
    validate_document_name(file_name)
    return _POLICY_BY_EXTENSION[Path(file_name).suffix.casefold()]


def validate_media_type(file_name: str, media_type: str) -> DocumentFormatPolicy:
    policy = policy_for_file_name(file_name)
    declared = media_type.partition(";")[0].strip().casefold()
    if declared != policy.media_type:
        raise DocumentMediaMismatchError(
            "The document media type does not match its filename extension."
        )
    return policy


def resolve_document_path(*, file_name: str, root: Path | None = None) -> Path:
    """Resolve one existing regular supported document below the fixed root."""
    validate_document_name(file_name)
    resolved_root = (root or MVP_DOCUMENT_DIRECTORY).resolve()
    try:
        resolved = (resolved_root / file_name).resolve(strict=True)
    except FileNotFoundError as error:
        raise DocumentNotFoundError("The requested document does not exist.") from error
    if not resolved.is_relative_to(resolved_root) or not resolved.is_file():
        raise DocumentNameError("The requested document is not a safe source file.")
    return resolved


def validate_source_content(
    *, policy: DocumentFormatPolicy, content: bytes
) -> bytes:
    """Validate bounded source bytes before they enter storage or parsing."""
    if len(content) > policy.max_bytes:
        raise DocumentSizeError(
            f"The {policy.extension[1:].upper()} document exceeds the "
            f"{policy.max_bytes // MIB} MiB limit."
        )
    if policy is PDF_POLICY and not content.startswith(b"%PDF-"):
        raise DocumentContentError("The uploaded file is not a valid PDF document.")
    if policy in ZIP_POLICIES and not content.startswith(b"PK\x03\x04"):
        raise DocumentContentError(
            f"The uploaded file is not a valid {policy.extension[1:].upper()} document."
        )
    if policy.text_encoding is not None:
        try:
            content.decode(policy.text_encoding)
        except UnicodeDecodeError as error:
            raise DocumentEncodingError("The document must be valid UTF-8.") from error
    return content
