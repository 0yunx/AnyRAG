"""Map completed project chunks to the only LlamaIndex node shape used by MVP."""

import json

from llama_index.core.schema import TextNode

from backend.core.contracts import MarkdownChunk, RagIngestionError
from backend.core.documents import Chunk, SourceSpan

_UNSAFE_PATH_PREFIXES = ("/", "\\")
_PARENT_TRAVERSAL = ".."


def _is_safe_relative_path(path: str) -> bool:
    return bool(path) and not path.startswith(_UNSAFE_PATH_PREFIXES) and _PARENT_TRAVERSAL not in path


def _validate_common_chunk_fields(
    *,
    text: str,
    document_id: str,
    chunk_id: str,
    content_hash: str,
    source_path: str,
    chunk_index: int,
    chunking_policy_version: str,
    token_count: int,
    start_offset: int,
    end_offset: int,
) -> None:
    if not text or not text.strip():
        raise RagIngestionError("Chunks must contain non-blank text.")
    if not document_id or not chunk_id or not content_hash:
        raise RagIngestionError("Chunks require stable document and content identities.")
    if not _is_safe_relative_path(source_path):
        raise RagIngestionError("Chunk source paths must be safe relative paths.")
    if chunk_index < 0 or not chunking_policy_version:
        raise RagIngestionError("Chunks require a valid index and chunking policy.")
    if token_count <= 0 or not 0 <= start_offset < end_offset:
        raise RagIngestionError("Chunks require valid token and source offsets.")


def _serialize_spans(spans: tuple[SourceSpan, ...]) -> str:
    payload = [
        {
            "source_id": span.source_id,
            "relative_locator": span.relative_locator,
            "page_number": span.page_number,
            "start_offset": span.start_offset,
            "end_offset": span.end_offset,
        }
        for span in spans
    ]
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def chunk_to_text_node(chunk: Chunk) -> TextNode:
    """Create one traceable node from a shared ``Chunk`` without reinterpreting it.

    Generalizes ``markdown_chunk_to_text_node`` to the shared project-to-index
    boundary: it validates the additive source/block provenance, serializes
    heading paths and source spans deterministically, and rejects unsafe
    metadata (absolute paths, parent traversal, or missing provenance) before
    it can reach later vector/log response paths.
    """
    _validate_common_chunk_fields(
        text=chunk.text,
        document_id=chunk.document_id,
        chunk_id=chunk.chunk_id,
        content_hash=chunk.content_hash,
        source_path=chunk.source_path,
        chunk_index=chunk.chunk_index,
        chunking_policy_version=chunk.chunking_policy_version,
        token_count=chunk.token_count,
        start_offset=chunk.start_offset,
        end_offset=chunk.end_offset,
    )
    if not chunk.source_id or not chunk.source_version:
        raise RagIngestionError("Chunks require stable source and source-version identities.")
    if not chunk.contributing_block_ids:
        raise RagIngestionError("Chunks must reference at least one contributing block.")
    if not chunk.spans:
        raise RagIngestionError("Chunks require at least one typed source span.")
    for span in chunk.spans:
        if not _is_safe_relative_path(span.relative_locator):
            raise RagIngestionError("Chunk source spans must use safe relative locators.")

    # The node ID deliberately equals chunk_id so re-indexing can delete exact vectors later.
    return TextNode(
        text=chunk.text,
        id_=chunk.chunk_id,
        metadata={
            "document_id": chunk.document_id,
            "chunk_index": chunk.chunk_index,
            "source_path": chunk.source_path,
            "content_hash": chunk.content_hash,
            "chunking_policy_version": chunk.chunking_policy_version,
            "token_count": chunk.token_count,
            "heading_path": json.dumps(
                chunk.heading_path, ensure_ascii=False, separators=(",", ":")
            ),
            "start_offset": chunk.start_offset,
            "end_offset": chunk.end_offset,
            "source_id": chunk.source_id,
            "source_version": chunk.source_version,
            "contributing_block_ids": json.dumps(
                chunk.contributing_block_ids, ensure_ascii=False, separators=(",", ":")
            ),
            "spans": _serialize_spans(chunk.spans),
        },
    )


def markdown_chunk_to_text_node(chunk: MarkdownChunk) -> TextNode:
    """Create one traceable node without parsing, cleaning, or changing text."""
    # Added validation keeps unsafe provenance out of later vector/log response paths.
    if not chunk.text or not chunk.text.strip():
        raise RagIngestionError("Markdown chunks must contain non-blank text.")
    if not chunk.document_id or not chunk.chunk_id or not chunk.content_hash:
        raise RagIngestionError("Markdown chunks require stable document and content identities.")
    if not chunk.source_path or chunk.source_path.startswith(("/", "\\")) or ".." in chunk.source_path:
        raise RagIngestionError("Markdown chunk source paths must be safe relative paths.")
    if chunk.chunk_index < 0 or not chunk.chunking_policy_version:
        raise RagIngestionError("Markdown chunks require a valid index and chunking policy.")
    if chunk.token_count <= 0 or not 0 <= chunk.start_offset < chunk.end_offset:
        raise RagIngestionError("Markdown chunks require valid token and source offsets.")

    # The node ID deliberately equals chunk_id so re-indexing can delete exact vectors later.
    return TextNode(
        text=chunk.text,
        id_=chunk.chunk_id,
        metadata={
            "document_id": chunk.document_id,
            "chunk_index": chunk.chunk_index,
            "source_path": chunk.source_path,
            "content_hash": chunk.content_hash,
            "chunking_policy_version": chunk.chunking_policy_version,
            "token_count": chunk.token_count,
            "heading_path": json.dumps(
                chunk.heading_path, ensure_ascii=False, separators=(",", ":")
            ),
            "start_offset": chunk.start_offset,
            "end_offset": chunk.end_offset,
        },
    )
