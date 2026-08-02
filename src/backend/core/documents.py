"""Framework-neutral domain values for the unified parser core.

These values cross the parser -> chunker -> publisher boundary without
LlamaIndex or any provider SDK. They are intentionally additive: the existing
``MarkdownChunk`` / ``CollectionIdentity`` in ``contracts.py`` stay canonical
for the current pipeline until the staged migration swaps them out.

Field contracts live in ``.trellis/tasks/07-24-unified-parser-core/design.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

BlockKind = Literal[
    "prose",
    "heading",
    "fenced_code",
    "indented_code",
    "list",
    "quote",
    "table",
    "html",
    "blank",
]

TableState = Literal["structured", "text_only"]
OffsetBasis = Literal["raw_character", "parsed_character"]
DiagnosticSeverity = Literal["warning"]

PARSE_DIAGNOSTIC_CODES = frozenset(
    {
        "OCR_SKIPPED_PAGE",
        "EMPTY_PAGE_SKIPPED",
        "VISION_DESCRIBE_FAILED",
        "VISION_IMAGE_SKIPPED",
    }
)


def _is_safe_relative_locator(value: str) -> bool:
    normalized = value.replace("\\", "/")
    return (
        bool(value)
        and not normalized.startswith("/")
        and ":" not in normalized.split("/", 1)[0]
        and ".." not in normalized.split("/")
    )


class ChunkProjection(Protocol):
    """Common immutable fields read by legacy and source-owned publishers."""

    @property
    def document_id(self) -> str: ...

    @property
    def chunk_id(self) -> str: ...

    @property
    def chunk_index(self) -> int: ...

    @property
    def text(self) -> str: ...

    @property
    def source_path(self) -> str: ...

    @property
    def content_hash(self) -> str: ...

    @property
    def chunking_policy_version(self) -> str: ...

    @property
    def token_count(self) -> int: ...

    @property
    def heading_path(self) -> tuple[str, ...]: ...

    @property
    def start_offset(self) -> int: ...

    @property
    def end_offset(self) -> int: ...


class PreparedSnapshotError(ValueError):
    """Raised when a prepared source snapshot violates a domain invariant."""


class DocumentParseError(ValueError):
    """A safe format Parser failure with a stable API-facing code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class SourceSpan:
    """One typed provenance span into a source file.

    Markdown uses raw-character offsets, PDF adds a one-based page, and CSV
    adds a one-based physical row. Parsed-format offsets use the parser's
    canonical character space. Offsets are half-open when present.
    """

    source_id: str
    relative_locator: str
    page_number: int | None = None
    row_number: int | None = None
    start_offset: int | None = None
    end_offset: int | None = None
    offset_basis: OffsetBasis = "raw_character"

    def __post_init__(self) -> None:
        if not self.source_id:
            raise PreparedSnapshotError("SourceSpan.source_id must be non-empty.")
        if not _is_safe_relative_locator(self.relative_locator):
            raise PreparedSnapshotError(
                "SourceSpan.relative_locator must be a safe relative locator."
            )
        if self.page_number is not None and self.page_number < 1:
            raise PreparedSnapshotError("SourceSpan.page_number must be one-based.")
        if self.row_number is not None and self.row_number < 1:
            raise PreparedSnapshotError("SourceSpan.row_number must be one-based.")
        if self.page_number is not None and self.row_number is not None:
            raise PreparedSnapshotError(
                "SourceSpan cannot identify both a page and a row."
            )
        if (self.start_offset is None) != (self.end_offset is None):
            raise PreparedSnapshotError(
                "SourceSpan offsets must both be present or both be absent."
            )
        if self.start_offset is not None and self.start_offset < 0:
            raise PreparedSnapshotError("SourceSpan.start_offset must be non-negative.")
        if self.end_offset is not None and self.end_offset < 0:
            raise PreparedSnapshotError("SourceSpan.end_offset must be non-negative.")
        if (
            self.start_offset is not None
            and self.end_offset is not None
            and self.end_offset < self.start_offset
        ):
            raise PreparedSnapshotError("SourceSpan.end_offset precedes start_offset.")


@dataclass(frozen=True)
class TableData:
    """Conservative table structure with an explicit text-only fallback."""

    state: TableState
    faithful_text: str
    headers: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.faithful_text:
            raise PreparedSnapshotError("TableData.faithful_text must be non-empty.")
        if self.state == "structured":
            if not self.headers:
                raise PreparedSnapshotError("Structured tables require headers.")
            for row in self.rows:
                if len(row) != len(self.headers):
                    raise PreparedSnapshotError(
                        "Structured table rows must match the header width."
                    )
        elif self.headers or self.rows:
            raise PreparedSnapshotError("Text-only tables cannot carry guessed structure.")


@dataclass(frozen=True)
class TextBlock:
    """One faithful, offset-mapped block of a parsed document."""

    block_id: str
    block_index: int
    kind: BlockKind
    text: str
    heading_path: tuple[str, ...]
    spans: tuple[SourceSpan, ...]
    table_data: TableData | None = None

    def __post_init__(self) -> None:
        if not self.block_id:
            raise PreparedSnapshotError("TextBlock.block_id must be non-empty.")
        if self.block_index < 0:
            raise PreparedSnapshotError("TextBlock.block_index must be non-negative.")
        if not self.spans:
            raise PreparedSnapshotError("TextBlock requires at least one SourceSpan.")
        if self.kind == "table" and self.table_data is None:
            raise PreparedSnapshotError("Table blocks must carry TableData.")


@dataclass(frozen=True)
class ParseDiagnostic:
    """One safe, typed warning emitted by a successful Parser."""

    code: str
    severity: DiagnosticSeverity
    source_id: str
    relative_locator: str
    page_number: int | None = None
    row_number: int | None = None

    def __post_init__(self) -> None:
        if self.code not in PARSE_DIAGNOSTIC_CODES:
            raise PreparedSnapshotError("ParseDiagnostic.code is not allowlisted.")
        if not self.source_id:
            raise PreparedSnapshotError("ParseDiagnostic.source_id must be non-empty.")
        if not _is_safe_relative_locator(self.relative_locator):
            raise PreparedSnapshotError(
                "ParseDiagnostic.relative_locator must be a safe relative locator."
            )
        if self.page_number is not None and self.page_number < 1:
            raise PreparedSnapshotError("ParseDiagnostic.page_number must be one-based.")
        if self.row_number is not None and self.row_number < 1:
            raise PreparedSnapshotError("ParseDiagnostic.row_number must be one-based.")
        if self.page_number is not None and self.row_number is not None:
            raise PreparedSnapshotError(
                "ParseDiagnostic cannot identify both a page and a row."
            )


@dataclass(frozen=True)
class ParsedDocument:
    """One logical document produced by a Parser from one source.

    ``source_boundaries`` is the per-character raw offset map for the cleaned
    text reconstructed by concatenating ``blocks[*].text`` (one entry per
    cleaned-text boundary, so ``len == 1 + sum(len(b.text))``). Markdown
    parsers populate it from ``CleanedMarkdown.source_boundaries`` so the
    shared ``DocumentChunker`` can map arbitrary cleaned-text offsets back to
    raw source offsets byte-for-byte, including token-windowed chunk
    boundaries that fall interior to a block whose cleaning folded or removed
    characters. Future paged formats may carry a different map shape; the
    invariant stays ``len == 1 + total block text length`` and monotonic.
    """

    document_id: str
    source_id: str
    logical_key: str
    parser_id: str
    parser_version: str
    content_hash: str
    blocks: tuple[TextBlock, ...]
    source_boundaries: tuple[int, ...]
    title: str | None = None
    diagnostics: tuple[ParseDiagnostic, ...] = ()

    def __post_init__(self) -> None:
        if not self.document_id:
            raise PreparedSnapshotError("ParsedDocument.document_id must be non-empty.")
        if not self.source_id:
            raise PreparedSnapshotError("ParsedDocument.source_id must be non-empty.")
        if not self.logical_key:
            raise PreparedSnapshotError("ParsedDocument.logical_key must be non-empty.")
        if not self.parser_id:
            raise PreparedSnapshotError("ParsedDocument.parser_id must be non-empty.")
        if not self.parser_version:
            raise PreparedSnapshotError("ParsedDocument.parser_version must be non-empty.")
        if not self.content_hash:
            raise PreparedSnapshotError("ParsedDocument.content_hash must be non-empty.")
        block_ids = [block.block_id for block in self.blocks]
        if len(set(block_ids)) != len(block_ids):
            raise PreparedSnapshotError("TextBlock IDs must be unique within a document.")
        for index, block in enumerate(self.blocks):
            if block.block_index != index:
                raise PreparedSnapshotError("TextBlock indexes must be contiguous from 0.")
            if any(span.source_id != self.source_id for span in block.spans):
                raise PreparedSnapshotError(
                    "Every TextBlock source span must belong to its document source."
                )
        total_text_len = sum(len(block.text) for block in self.blocks)
        if len(self.source_boundaries) != total_text_len + 1:
            raise PreparedSnapshotError(
                "ParsedDocument.source_boundaries must have one entry per cleaned-text "
                "boundary (len == 1 + total block text length)."
            )
        for left, right in zip(self.source_boundaries, self.source_boundaries[1:]):
            if left > right:
                raise PreparedSnapshotError(
                    "ParsedDocument.source_boundaries must be monotonic non-decreasing."
                )
        if any(diagnostic.source_id != self.source_id for diagnostic in self.diagnostics):
            raise PreparedSnapshotError(
                "Every ParseDiagnostic must belong to its document source."
            )


@dataclass(frozen=True)
class Chunk:
    """The shared project-to-index boundary.

    Retains every ``MarkdownChunk`` field plus additive source/block provenance.
    For Markdown, document_id/chunk_id/text/token_count/heading_path/offsets stay
    identical to the legacy projection.
    """

    document_id: str
    chunk_id: str
    chunk_index: int
    text: str
    source_path: str
    content_hash: str
    chunking_policy_version: str
    token_count: int
    heading_path: tuple[str, ...]
    start_offset: int
    end_offset: int
    source_id: str
    source_version: str
    contributing_block_ids: tuple[str, ...]
    spans: tuple[SourceSpan, ...]

    def __post_init__(self) -> None:
        if not self.document_id:
            raise PreparedSnapshotError("Chunk.document_id must be non-empty.")
        if not self.chunk_id:
            raise PreparedSnapshotError("Chunk.chunk_id must be non-empty.")
        if self.chunk_index < 0:
            raise PreparedSnapshotError("Chunk.chunk_index must be non-negative.")
        if not self.text.strip():
            raise PreparedSnapshotError("Chunk.text must be non-blank.")
        if not self.content_hash or not self.chunking_policy_version:
            raise PreparedSnapshotError("Chunk requires stable content and policy identities.")
        if self.token_count <= 0:
            raise PreparedSnapshotError("Chunk.token_count must be positive.")
        if not self.source_id:
            raise PreparedSnapshotError("Chunk.source_id must be non-empty.")
        if not self.source_version:
            raise PreparedSnapshotError("Chunk.source_version must be non-empty.")
        if not _is_safe_relative_locator(self.source_path):
            raise PreparedSnapshotError("Chunk.source_path must be a safe relative locator.")
        if not self.contributing_block_ids:
            raise PreparedSnapshotError("Chunk requires at least one contributing block.")
        if not self.spans:
            raise PreparedSnapshotError("Chunk requires at least one SourceSpan.")
        if any(span.source_id != self.source_id for span in self.spans):
            raise PreparedSnapshotError("Every Chunk source span must belong to its source.")
        if self.start_offset < 0:
            raise PreparedSnapshotError("Chunk.start_offset must be non-negative.")
        if self.end_offset <= self.start_offset:
            raise PreparedSnapshotError("Chunk offsets must form a non-empty span.")


@dataclass(frozen=True)
class SourceFile:
    """An immutable file snapshot produced after safe path resolution."""

    workspace_id: str
    source_id: str
    file_name: str
    relative_path: str
    media_type: str
    content: bytes
    content_hash: str
    source_version: str

    def __post_init__(self) -> None:
        if not self.workspace_id:
            raise PreparedSnapshotError("SourceFile.workspace_id must be non-empty.")
        if not self.source_id:
            raise PreparedSnapshotError("SourceFile.source_id must be non-empty.")
        if not self.file_name or "/" in self.file_name or "\\" in self.file_name:
            raise PreparedSnapshotError("SourceFile.file_name must be one safe name.")
        if not _is_safe_relative_locator(self.relative_path):
            raise PreparedSnapshotError("SourceFile.relative_path must be a safe relative locator.")
        if not self.media_type:
            raise PreparedSnapshotError("SourceFile.media_type must be non-empty.")
        if not self.content_hash:
            raise PreparedSnapshotError("SourceFile.content_hash must be non-empty.")
        if not self.source_version:
            raise PreparedSnapshotError("SourceFile.source_version must be non-empty.")


@dataclass(frozen=True)
class PreparedDocument:
    """One parsed document paired with its ordered chunks."""

    document: ParsedDocument
    chunks: tuple[Chunk, ...]

    def __post_init__(self) -> None:
        block_ids = {block.block_id for block in self.document.blocks}
        chunk_ids = [chunk.chunk_id for chunk in self.chunks]
        if len(set(chunk_ids)) != len(chunk_ids):
            raise PreparedSnapshotError("Chunk IDs must be unique within a prepared document.")
        for index, chunk in enumerate(self.chunks):
            if chunk.chunk_index != index:
                raise PreparedSnapshotError("Chunk indexes must be contiguous from 0.")
            if chunk.document_id != self.document.document_id:
                raise PreparedSnapshotError("Chunk.document_id must match its owner.")
            if chunk.source_id != self.document.source_id:
                raise PreparedSnapshotError("Chunk.source_id must match its owner.")
            if not set(chunk.contributing_block_ids).issubset(block_ids):
                raise PreparedSnapshotError(
                    "Chunk contributing block IDs must exist in its document."
                )


@dataclass(frozen=True)
class PreparedSourceSnapshot:
    """The only input to both Publishers and the source-generation coordinator.

    Built by ``IngestionService.prepare``. Construction validates the cross-document
    invariants from ``design.md``: parsed documents belong to the source, document
    and logical keys are unique, prepared documents are ordered, block/chunk
    indexes are contiguous, and chunks reference their owner.
    """

    source: SourceFile
    parser_id: str
    parser_version: str
    chunking_policy_identity: str
    prepared_documents: tuple[PreparedDocument, ...]
    diagnostics: tuple[ParseDiagnostic, ...] = ()

    def __post_init__(self) -> None:
        if not self.parser_id:
            raise PreparedSnapshotError("PreparedSourceSnapshot.parser_id must be non-empty.")
        if not self.parser_version:
            raise PreparedSnapshotError("PreparedSourceSnapshot.parser_version must be non-empty.")
        if not self.chunking_policy_identity:
            raise PreparedSnapshotError(
                "PreparedSourceSnapshot.chunking_policy_identity must be non-empty."
            )
        document_ids = [prepared.document.document_id for prepared in self.prepared_documents]
        if len(set(document_ids)) != len(document_ids):
            raise PreparedSnapshotError("Document IDs must be unique within a snapshot.")
        logical_keys = [prepared.document.logical_key for prepared in self.prepared_documents]
        if len(set(logical_keys)) != len(logical_keys):
            raise PreparedSnapshotError("Logical keys must be unique within a snapshot.")
        block_ids = [
            block.block_id
            for prepared in self.prepared_documents
            for block in prepared.document.blocks
        ]
        if len(set(block_ids)) != len(block_ids):
            raise PreparedSnapshotError("TextBlock IDs must be unique within a snapshot.")
        chunk_ids = [
            chunk.chunk_id for prepared in self.prepared_documents for chunk in prepared.chunks
        ]
        if len(set(chunk_ids)) != len(chunk_ids):
            raise PreparedSnapshotError("Chunk IDs must be unique within a snapshot.")
        source_id = self.source.source_id
        expected_diagnostics = tuple(
            diagnostic
            for prepared in self.prepared_documents
            for diagnostic in prepared.document.diagnostics
        )
        if self.diagnostics != expected_diagnostics:
            raise PreparedSnapshotError(
                "PreparedSourceSnapshot diagnostics must match its parsed documents."
            )
        for prepared in self.prepared_documents:
            if prepared.document.source_id != source_id:
                raise PreparedSnapshotError(
                    "Every parsed document must belong to the snapshot source."
                )
            if (
                prepared.document.parser_id != self.parser_id
                or prepared.document.parser_version != self.parser_version
            ):
                raise PreparedSnapshotError(
                    "Every parsed document must match the resolved Parser identity."
                )
            if not prepared.chunks and any(
                block.kind not in ("blank", "heading") and bool(block.text.strip())
                for block in prepared.document.blocks
            ):
                raise PreparedSnapshotError(
                    "A non-blank indexable document must produce at least one Chunk."
                )
            if any(
                chunk.source_path != self.source.relative_path
                or chunk.source_version != self.source.source_version
                for chunk in prepared.chunks
            ):
                raise PreparedSnapshotError(
                    "Every Chunk must match the snapshot source path and version."
                )
