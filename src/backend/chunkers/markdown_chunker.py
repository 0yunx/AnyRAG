"""Deterministic heading-first Markdown chunks for the initial offline MVP."""

import re
from dataclasses import dataclass
from typing import Protocol, Sequence

from backend.core.contracts import MarkdownChunk
from backend.loaders.markdown_source import MarkdownDocument

DEFAULT_MAX_CHUNK_TOKENS = 800
DEFAULT_CHUNK_OVERLAP_TOKENS = 100
CHUNKING_POLICY_VERSION = "markdown-heading-character-v1"
_HEADING = re.compile(r"^ {0,3}#{1,6}(?:[ \t]+|$)")


class ChunkingError(ValueError):
    """Raised when chunk limits or a tokenizer contract are invalid."""


class MarkdownTokenizer(Protocol):
    """Project boundary for future model-matched tokenizers."""

    def tokenize(self, text: str) -> Sequence[int]: ...


@dataclass(frozen=True)
class CharacterTokenizer:
    """Added MVP baseline: each source character is one deterministic token."""

    def tokenize(self, text: str) -> Sequence[int]:
        return tuple(range(len(text)))


def chunk_markdown(
    *, document: MarkdownDocument, tokenizer: MarkdownTokenizer = CharacterTokenizer(),
    max_tokens: int = DEFAULT_MAX_CHUNK_TOKENS, overlap_tokens: int = DEFAULT_CHUNK_OVERLAP_TOKENS,
) -> Sequence[MarkdownChunk]:
    """Split exact source text at ATX headings, then window oversized sections."""
    if max_tokens <= 0 or overlap_tokens < 0 or overlap_tokens >= max_tokens:
        raise ChunkingError("Chunk limits must be positive and overlap smaller than the limit.")
    if not document.text.strip():
        return ()

    starts = [match.start() for match in re.finditer(r"(?m)^ {0,3}#{1,6}(?:[ \t]+|$)", document.text)]
    boundaries = [0, *starts, len(document.text)]
    sections = [document.text[boundaries[index]:boundaries[index + 1]] for index in range(len(boundaries) - 1)]
    sections = [section for section in sections if section.strip()]
    output: list[str] = []
    pending = ""
    for section in sections:
        candidate = pending + section
        if len(tokenizer.tokenize(candidate)) <= max_tokens:
            pending = candidate
            continue
        if pending:
            output.append(pending)
            pending = ""
        tokens = tokenizer.tokenize(section)
        if len(tokens) <= max_tokens:
            pending = section
            continue
        start = 0
        while start < len(section):
            end = min(start + max_tokens, len(section))
            output.append(section[start:end])
            if end == len(section):
                break
            start = end - overlap_tokens
    if pending:
        output.append(pending)
    return tuple(
        MarkdownChunk(document.document_id, f"{document.document_id}:{document.content_hash[:12]}:{index}", index, text,
                      document.relative_path, document.content_hash, CHUNKING_POLICY_VERSION)
        for index, text in enumerate(output) if text.strip()
    )
