"""Staged-migration projections from shared domain values to legacy types.

The unified parser core speaks ``ParsedDocument`` / ``Chunk``; the legacy
Markdown pipeline (document detail, direct and graph publishers) still speaks
``MarkdownDocument`` / ``MarkdownChunk``. To let those publishers consume a
``PreparedSourceSnapshot`` without re-loading, re-parsing or re-chunking the
source (design.md ``Workflow and Publication``), the shared values are
projected to the legacy types byte-for-byte until step 10 removes the legacy
boundaries. Projection is pure and lossless on the fields the publishers read.
"""

from __future__ import annotations

from backend.core.contracts import MarkdownChunk
from backend.core.documents import Chunk, PreparedDocument, SourceFile
from backend.loaders.markdown_source import MarkdownDocument


def to_markdown_chunk(chunk: Chunk) -> MarkdownChunk:
    """Project a shared ``Chunk`` to the legacy ``MarkdownChunk`` projection.

    The shared ``Chunk`` carries the legacy projection fields verbatim
    (``document_id`` / ``chunk_id`` / ``chunk_index`` / ``text`` /
    ``source_path`` / ``content_hash`` / ``chunking_policy_version`` /
    ``token_count`` / ``heading_path`` / ``start_offset`` / ``end_offset``),
    so this is a direct field copy. Additive provenance
    (``source_id`` / ``source_version`` / ``contributing_block_ids`` /
    ``spans``) is intentionally dropped because no legacy publisher reads it.
    """
    return MarkdownChunk(
        document_id=chunk.document_id,
        chunk_id=chunk.chunk_id,
        chunk_index=chunk.chunk_index,
        text=chunk.text,
        source_path=chunk.source_path,
        content_hash=chunk.content_hash,
        chunking_policy_version=chunk.chunking_policy_version,
        token_count=chunk.token_count,
        heading_path=chunk.heading_path,
        start_offset=chunk.start_offset,
        end_offset=chunk.end_offset,
    )


def to_markdown_document(prepared: PreparedDocument, *, source: SourceFile) -> MarkdownDocument:
    """Project a ``PreparedDocument`` + ``SourceFile`` to a legacy ``MarkdownDocument``.

    The legacy direct and graph publishers read ``document_id`` /
    ``relative_path`` / ``content_hash`` from ``MarkdownDocument`` (and the
    direct publisher also passes the object to ``repository.begin_attempt``).
    Those three fields are carried verbatim from the prepared document and
    source, so the projection is lossless on every field a publisher reads.
    ``file_name`` is sourced from ``SourceFile``; ``text`` is reconstructed by
    concatenating block text (the cleaned text) and is only consumed by the
    legacy chunker path, which the snapshot publishers bypass, so it never
    reaches a publisher write path.
    """
    return MarkdownDocument(
        document_id=prepared.document.document_id,
        file_name=source.file_name,
        relative_path=source.relative_path,
        content_hash=prepared.document.content_hash,
        text="".join(block.text for block in prepared.document.blocks),
    )
