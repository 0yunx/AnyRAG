"""Map completed project chunks to the only LlamaIndex node shape used by MVP."""

from llama_index.core.schema import TextNode

from backend.core.contracts import MarkdownChunk, RagIngestionError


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
        },
    )
