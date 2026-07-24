"""Compatibility shim keeping the legacy Markdown chunk API alive.

The canonical chunking algorithm now lives in ``document_chunker.py`` and
operates on the shared ``ParsedDocument``/``Chunk`` contract. This module
re-exports the tokenizer and policy types so existing imports
(``MarkdownChunker``, ``chunk_markdown``, ``TokenizedText``,
``HuggingFaceMarkdownTokenizer``, ``ChunkPolicy``, ``ChunkingError``) keep
working, and ``MarkdownChunker.chunk`` produces the legacy ``MarkdownChunk``
projection by running the same shared algorithm over a ``CleanedMarkdown``
built directly from the legacy ``MarkdownDocument``.

This shim is temporary: production callers migrate to ``DocumentChunker`` in
step 5 and the legacy ``MarkdownDocument``/``MarkdownChunk`` boundaries are
removed in step 10. Do not add new production callers here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from backend.chunkers.document_chunker import (
    DEFAULT_MAX_CHUNK_TOKENS,
    DEFAULT_CHUNK_OVERLAP_TOKENS,
    MARKDOWN_RULE_VERSION,
    ChunkingError,
    ChunkPolicy,
    HuggingFaceMarkdownTokenizer,
    MarkdownTokenizer,
    TokenizedText,
    _chunk_spans,
    _encode,
)
from backend.core.contracts import MarkdownChunk
from backend.loaders.markdown_source import MarkdownDocument
from backend.preprocess.markdown_cleaner import clean_markdown

__all__ = [
    "DEFAULT_MAX_CHUNK_TOKENS",
    "DEFAULT_CHUNK_OVERLAP_TOKENS",
    "MARKDOWN_RULE_VERSION",
    "ChunkingError",
    "ChunkPolicy",
    "HuggingFaceMarkdownTokenizer",
    "MarkdownChunker",
    "MarkdownTokenizer",
    "TokenizedText",
    "chunk_markdown",
]


@dataclass(frozen=True)
class MarkdownChunker:
    tokenizer: MarkdownTokenizer
    policy: ChunkPolicy = ChunkPolicy()

    @property
    def policy_version(self) -> str:
        return self.policy.identity(self.tokenizer)

    def chunk(self, document: MarkdownDocument) -> Sequence[MarkdownChunk]:
        cleaned = clean_markdown(document.text)
        if not cleaned.text.strip():
            return ()
        spans = _chunk_spans(cleaned=cleaned, tokenizer=self.tokenizer, policy=self.policy)
        chunks: list[MarkdownChunk] = []
        for index, span in enumerate(spans):
            text = cleaned.text[span.start : span.end]
            actual_count = len(_encode(self.tokenizer, text).token_ids)
            if actual_count != span.token_count or actual_count > self.policy.max_tokens:
                raise ChunkingError("Chunk token-count postcondition failed.")
            start_offset, end_offset = cleaned.source_span(span.start, span.end)
            chunks.append(
                MarkdownChunk(
                    document_id=document.document_id,
                    chunk_id=f"{document.document_id}:{document.content_hash[:12]}:{index}",
                    chunk_index=index,
                    text=text,
                    source_path=document.relative_path,
                    content_hash=document.content_hash,
                    chunking_policy_version=self.policy_version,
                    token_count=actual_count,
                    heading_path=span.heading_path,
                    start_offset=start_offset,
                    end_offset=end_offset,
                )
            )
        return tuple(chunks)


def chunk_markdown(
    *,
    document: MarkdownDocument,
    tokenizer: MarkdownTokenizer,
    max_tokens: int = DEFAULT_MAX_CHUNK_TOKENS,
    overlap_tokens: int = DEFAULT_CHUNK_OVERLAP_TOKENS,
) -> Sequence[MarkdownChunk]:
    """Compatibility function for callers that inject an explicit tokenizer."""
    return MarkdownChunker(tokenizer, ChunkPolicy(max_tokens, overlap_tokens)).chunk(document)
