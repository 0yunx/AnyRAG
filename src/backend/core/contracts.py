"""Small, framework-neutral values crossing the chunker → RAG boundary."""

from dataclasses import dataclass


class RagIngestionError(ValueError):
    """Raised when a project chunk cannot safely become a LlamaIndex node."""


@dataclass(frozen=True)
class MarkdownChunk:
    """Added MVP input: one exact, non-blank Markdown slice with provenance."""

    document_id: str
    chunk_id: str
    chunk_index: int
    text: str
    source_path: str
    content_hash: str
    chunking_policy_version: str
