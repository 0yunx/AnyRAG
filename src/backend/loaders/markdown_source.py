"""Safely load one Markdown document from the fixed MVP source directory."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from backend.loaders.document_source import (
    MARKDOWN_POLICY,
    DocumentEncodingError,
    DocumentNameError,
    DocumentNotFoundError,
    DocumentReadError,
    DocumentSizeError,
    UnsupportedDocumentTypeError,
    resolve_document_path,
)

MVP_DOCUMENT_DIRECTORY = Path("data/documents")
MAX_MARKDOWN_BYTES = MARKDOWN_POLICY.max_bytes

__all__ = [
    "DocumentEncodingError",
    "DocumentNameError",
    "DocumentNotFoundError",
    "DocumentReadError",
    "DocumentSizeError",
    "MAX_MARKDOWN_BYTES",
    "MVP_DOCUMENT_DIRECTORY",
    "MarkdownDocument",
    "UnsupportedDocumentTypeError",
    "read_markdown_document",
    "resolve_markdown_path",
    "validate_markdown_name",
]


@dataclass(frozen=True)
class MarkdownDocument:
    """Added loader output: exact raw text plus stable identities for chunking."""

    document_id: str
    file_name: str
    relative_path: str
    content_hash: str
    text: str


def validate_markdown_name(file_name: str) -> str:
    """Validate one browser-supplied filename without resolving a path."""
    if not file_name or not file_name.strip() or "/" in file_name or "\\" in file_name:
        raise DocumentNameError("A single Markdown filename is required.")
    supplied = Path(file_name)
    if supplied.is_absolute() or supplied.drive or file_name in {".", ".."}:
        raise DocumentNameError("A relative Markdown filename is required.")
    if supplied.suffix.lower() != ".md":
        raise UnsupportedDocumentTypeError("Only Markdown documents are supported in the MVP.")
    return file_name


def resolve_markdown_path(*, file_name: str, root: Path | None = None) -> Path:
    """Resolve one existing regular Markdown file under data/documents only."""
    validate_markdown_name(file_name)
    return resolve_document_path(file_name=file_name, root=root or MVP_DOCUMENT_DIRECTORY)


def read_markdown_document(
    *, file_name: str, root: Path | None = None
) -> MarkdownDocument:
    """Read raw UTF-8 text and derive path/content hashes without normalization."""
    path = resolve_markdown_path(file_name=file_name, root=root)
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise DocumentEncodingError("The document must be valid UTF-8.") from error
    except OSError as error:
        raise DocumentReadError("The document could not be read.") from error
    return MarkdownDocument(
        document_id=sha256(file_name.encode("utf-8")).hexdigest(),
        file_name=file_name,
        relative_path=file_name,
        content_hash=sha256(text.encode("utf-8")).hexdigest(),
        text=text,
    )
