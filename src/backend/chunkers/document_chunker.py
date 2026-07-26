"""Shared, model-tokenized document chunker over ``ParsedDocument``.

The chunking algorithm (sections, same-kind block runs, token-windowed overlap)
is moved here verbatim from the legacy Markdown chunker so the staged
migration can prove byte-for-byte parity. ``DocumentChunker`` consumes the
framework-neutral ``ParsedDocument``/``TextBlock`` contract and emits the
shared ``Chunk`` value; the old ``markdown_chunker`` module keeps the legacy
``MarkdownDocument`` -> ``MarkdownChunk`` API alive as a temporary
compatibility shim that delegates to the same algorithm.

The chunker reconstructs a ``CleanedMarkdown`` view from the parsed document:
``text = "".join(block.text)`` and ``source_boundaries = parsed.source_boundaries``.
Because the parser partitions the cleaned text losslessly and carries the
per-character raw boundary map, arbitrary token-windowed chunk offsets (which
may fall interior to a block whose cleaning folded or removed characters) map
back to raw source offsets exactly like the legacy ``cleaned.source_span``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from typing import Protocol, Sequence

from backend.core.documents import Chunk, ParsedDocument, SourceSpan
from backend.parsers.markdown_blocks import scan_markdown_lines
from backend.preprocess.markdown_cleaner import (
    CLEANING_RULE_VERSION,
    CleanedMarkdown,
)

DEFAULT_MAX_CHUNK_TOKENS = 800
DEFAULT_CHUNK_OVERLAP_TOKENS = 100
MARKDOWN_RULE_VERSION = "markdown-structure-v5"
GENERIC_BLOCK_RULE_VERSION = "ordered-block-v1"


class ChunkingError(ValueError):
    """Raised when chunk limits, tokenizer offsets, or postconditions are invalid."""


@dataclass(frozen=True)
class TokenizedText:
    token_ids: tuple[int, ...]
    offsets: tuple[tuple[int, int], ...]


class MarkdownTokenizer(Protocol):
    @property
    def model_id(self) -> str: ...

    @property
    def fingerprint(self) -> str: ...

    def encode(self, text: str) -> TokenizedText: ...


@dataclass(frozen=True)
class HuggingFaceMarkdownTokenizer:
    """Offset-aware tokenizer loaded only from an explicit local tokenizer.json."""

    model_id: str
    tokenizer_path: Path
    fingerprint: str
    _tokenizer: object

    @classmethod
    def from_file(cls, *, model_id: str, tokenizer_path: Path) -> "HuggingFaceMarkdownTokenizer":
        try:
            payload = tokenizer_path.read_bytes()
            from tokenizers import Tokenizer  # type: ignore[import-untyped]

            tokenizer = Tokenizer.from_file(str(tokenizer_path))
        except Exception as error:
            raise ChunkingError("The configured embedding tokenizer is unavailable.") from error
        return cls(model_id, tokenizer_path, sha256(payload).hexdigest(), tokenizer)

    def encode(self, text: str) -> TokenizedText:
        try:
            encoding = self._tokenizer.encode(text, add_special_tokens=False)  # type: ignore[attr-defined]
            result = TokenizedText(tuple(encoding.ids), tuple(encoding.offsets))
        except Exception as error:
            raise ChunkingError("The embedding tokenizer could not encode Markdown.") from error
        _validate_tokenized(text, result)
        return result


@dataclass(frozen=True)
class ChunkPolicy:
    max_tokens: int = DEFAULT_MAX_CHUNK_TOKENS
    overlap_tokens: int = DEFAULT_CHUNK_OVERLAP_TOKENS

    def __post_init__(self) -> None:
        if self.max_tokens <= 0 or not 0 <= self.overlap_tokens < self.max_tokens:
            raise ChunkingError("Chunk limits must be positive and overlap smaller than the limit.")

    def identity(self, tokenizer: MarkdownTokenizer) -> str:
        payload = json.dumps(
            {
                "cleaning": CLEANING_RULE_VERSION,
                "markdown": MARKDOWN_RULE_VERSION,
                "max_tokens": self.max_tokens,
                "overlap_tokens": self.overlap_tokens,
                "tokenizer_fingerprint": tokenizer.fingerprint,
                "tokenizer_model": tokenizer.model_id,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return f"markdown-clean-bge-v2:{sha256(payload.encode()).hexdigest()[:20]}"


@dataclass(frozen=True)
class _Section:
    start: int
    end: int
    heading_path: tuple[str, ...]


@dataclass(frozen=True)
class _ChunkSpan:
    start: int
    end: int
    heading_path: tuple[str, ...]
    token_count: int


def _validate_tokenized(text: str, tokenized: TokenizedText) -> None:
    if len(tokenized.token_ids) != len(tokenized.offsets):
        raise ChunkingError("Tokenizer IDs and offsets must have equal lengths.")
    previous_start = 0
    for start, end in tokenized.offsets:
        if (
            not 0 <= start <= end <= len(text)
            or start < previous_start
            or (text.strip() and start == end)
        ):
            raise ChunkingError("Tokenizer offsets must be ordered and inside the input.")
        previous_start = start
    if text.strip() and not tokenized.token_ids:
        raise ChunkingError("Tokenizer returned no tokens for non-blank Markdown.")


def _encode(tokenizer: MarkdownTokenizer, text: str) -> TokenizedText:
    try:
        tokenized = tokenizer.encode(text)
    except ChunkingError:
        raise
    except Exception as error:
        raise ChunkingError("The embedding tokenizer could not encode Markdown.") from error
    _validate_tokenized(text, tokenized)
    return tokenized


def _sections(cleaned: CleanedMarkdown) -> tuple[_Section, ...]:
    starts: list[tuple[int, tuple[str, ...]]] = [(0, ())]
    headings: list[str | None] = [None] * 6
    for line in scan_markdown_lines(cleaned.text):
        if line.kind != "heading" or line.heading_level is None:
            continue
        level = line.heading_level
        headings[level - 1] = line.heading_title or ""
        headings[level:] = [None] * (6 - level)
        path = tuple(value for value in headings[:level] if value is not None)
        if line.start == 0:
            starts[0] = (0, path)
        else:
            starts.append((line.start, path))
    raw_sections = tuple(
        _Section(
            start, starts[index + 1][0] if index + 1 < len(starts) else len(cleaned.text), path
        )
        for index, (start, path) in enumerate(starts)
        if start < len(cleaned.text)
    )
    sections: list[_Section] = []
    pending_start: int | None = None
    for section in raw_sections:
        section_text = cleaned.text[section.start : section.end]
        lines = scan_markdown_lines(section_text)
        heading_only = bool(lines) and all(line.kind in {"heading", "blank"} for line in lines)
        if heading_only:
            pending_start = section.start if pending_start is None else pending_start
            continue
        start = pending_start if pending_start is not None else section.start
        sections.append(_Section(start, section.end, section.heading_path))
        pending_start = None
    if pending_start is not None and sections:
        sections[-1] = _Section(sections[-1].start, len(cleaned.text), sections[-1].heading_path)
    return tuple(sections)


def _window_section(
    *,
    cleaned: CleanedMarkdown,
    section: _Section,
    tokenizer: MarkdownTokenizer,
    policy: ChunkPolicy,
) -> list[_ChunkSpan]:
    section_text = cleaned.text[section.start : section.end]
    encoded = _encode(tokenizer, section_text)
    output: list[_ChunkSpan] = []
    token_start = 0
    while token_start < len(encoded.token_ids):
        token_end = min(token_start + policy.max_tokens, len(encoded.token_ids))
        local_start = 0 if token_start == 0 else encoded.offsets[token_start][0]
        while token_end > token_start:
            local_end = (
                len(section_text)
                if token_end == len(encoded.token_ids)
                else encoded.offsets[token_end][0]
            )
            candidate = section_text[local_start:local_end]
            count = len(_encode(tokenizer, candidate).token_ids)
            if candidate.strip() and count <= policy.max_tokens:
                break
            token_end -= 1
        if token_end <= token_start:
            raise ChunkingError("Tokenizer offsets could not produce an advancing chunk.")
        output.append(
            _ChunkSpan(
                section.start + local_start,
                section.start + local_end,
                section.heading_path,
                count,
            )
        )
        if token_end == len(encoded.token_ids):
            break
        next_start = token_end - policy.overlap_tokens
        if next_start <= token_start:
            next_start = token_start + 1
        token_start = next_start
    return output


def _section_blocks(cleaned: CleanedMarkdown, section: _Section) -> tuple[_Section, ...]:
    """Keep compatible Markdown line groups intact before token windows are considered."""
    section_text = cleaned.text[section.start : section.end]
    lines = scan_markdown_lines(section_text)
    if not lines:
        return (section,)
    blocks: list[_Section] = []
    block_start = 0
    block_kind = lines[0].kind
    for line in lines[1:]:
        if line.kind == "blank":
            continue
        if block_kind == "blank":
            block_kind = line.kind
            continue
        if line.kind == block_kind:
            continue
        blocks.append(
            _Section(
                section.start + block_start,
                section.start + line.start,
                section.heading_path,
            )
        )
        block_start = line.start
        block_kind = line.kind
    blocks.append(_Section(section.start + block_start, section.end, section.heading_path))
    return tuple(block for block in blocks if block.start < block.end)


def _split_oversized_section(
    *,
    cleaned: CleanedMarkdown,
    section: _Section,
    tokenizer: MarkdownTokenizer,
    policy: ChunkPolicy,
) -> tuple[_ChunkSpan, ...]:
    output: list[_ChunkSpan] = []
    pending: _Section | None = None
    for block in _section_blocks(cleaned, section):
        block_text = cleaned.text[block.start : block.end]
        block_count = len(_encode(tokenizer, block_text).token_ids)
        if block_count > policy.max_tokens:
            if pending is not None:
                text = cleaned.text[pending.start : pending.end]
                output.append(
                    _ChunkSpan(
                        pending.start,
                        pending.end,
                        pending.heading_path,
                        len(_encode(tokenizer, text).token_ids),
                    )
                )
                pending = None
            output.extend(
                _window_section(cleaned=cleaned, section=block, tokenizer=tokenizer, policy=policy)
            )
            continue
        if pending is None:
            pending = block
            continue
        candidate = cleaned.text[pending.start : block.end]
        if len(_encode(tokenizer, candidate).token_ids) <= policy.max_tokens:
            pending = _Section(pending.start, block.end, pending.heading_path)
        else:
            emit_text = cleaned.text[pending.start : pending.end]
            output.append(
                _ChunkSpan(
                    pending.start,
                    pending.end,
                    pending.heading_path,
                    len(_encode(tokenizer, emit_text).token_ids),
                )
            )
            pending = block
    if pending is not None:
        text = cleaned.text[pending.start : pending.end]
        output.append(
            _ChunkSpan(
                pending.start,
                pending.end,
                pending.heading_path,
                len(_encode(tokenizer, text).token_ids),
            )
        )
    return tuple(output)


def _chunk_spans(
    *, cleaned: CleanedMarkdown, tokenizer: MarkdownTokenizer, policy: ChunkPolicy
) -> tuple[_ChunkSpan, ...]:
    output: list[_ChunkSpan] = []
    pending: _Section | None = None
    for section in _sections(cleaned):
        if not cleaned.text[section.start : section.end].strip():
            continue
        section_count = len(_encode(tokenizer, cleaned.text[section.start : section.end]).token_ids)
        if section_count > policy.max_tokens:
            if pending is not None:
                text = cleaned.text[pending.start : pending.end]
                output.append(
                    _ChunkSpan(
                        pending.start,
                        pending.end,
                        pending.heading_path,
                        len(_encode(tokenizer, text).token_ids),
                    )
                )
                pending = None
            output.extend(
                _split_oversized_section(
                    cleaned=cleaned, section=section, tokenizer=tokenizer, policy=policy
                )
            )
            continue
        if pending is None:
            pending = section
            continue
        candidate = cleaned.text[pending.start : section.end]
        candidate_count = len(_encode(tokenizer, candidate).token_ids)
        if candidate_count <= policy.max_tokens:
            pending = _Section(pending.start, section.end, pending.heading_path)
        else:
            pending_text = cleaned.text[pending.start : pending.end]
            output.append(
                _ChunkSpan(
                    pending.start,
                    pending.end,
                    pending.heading_path,
                    len(_encode(tokenizer, pending_text).token_ids),
                )
            )
            pending = section
    if pending is not None:
        text = cleaned.text[pending.start : pending.end]
        output.append(
            _ChunkSpan(
                pending.start,
                pending.end,
                pending.heading_path,
                len(_encode(tokenizer, text).token_ids),
            )
        )
    return tuple(output)


@dataclass(frozen=True)
class _BlockCursor:
    block_id: str
    cleaned_start: int
    cleaned_end: int


def _reconstruct_cleaned(parsed_document: ParsedDocument) -> CleanedMarkdown:
    text = "".join(block.text for block in parsed_document.blocks)
    return CleanedMarkdown(text=text, source_boundaries=parsed_document.source_boundaries)


@dataclass(frozen=True)
class DocumentChunker:
    """Chunk a ``ParsedDocument`` into shared ``Chunk`` values.

    The algorithm is identical to the legacy Markdown chunker: it reconstructs
    a ``CleanedMarkdown`` view from the parsed document (lossless block text
    concatenation plus the parser's per-character source boundary map), then
    packs heading sections under the token limit, splitting oversized sections
    first at Markdown block boundaries and only token-windowing a single block
    that itself exceeds the maximum. Markdown chunks preserve the legacy
    ``document_id``/``chunk_id``/``text``/``token_count``/``heading_path`` and
    raw ``start_offset``/``end_offset`` projection; additive source/block
    provenance (``source_id``, ``source_version``,
    ``contributing_block_ids``, ``spans``) is populated alongside.
    """

    tokenizer: MarkdownTokenizer
    policy: ChunkPolicy = ChunkPolicy()

    @property
    def policy_version(self) -> str:
        return self.policy.identity(self.tokenizer)

    def policy_version_for(self, parser_id: str) -> str:
        if parser_id == "markdown":
            return self.policy_version
        payload = f"{self.policy_version}\0{GENERIC_BLOCK_RULE_VERSION}\0{parser_id}"
        return f"document-block-v1:{sha256(payload.encode()).hexdigest()[:20]}"

    def chunk(
        self,
        parsed_document: ParsedDocument,
        *,
        source_path: str,
        source_version: str,
    ) -> tuple[Chunk, ...]:
        if parsed_document.parser_id != "markdown":
            return self._chunk_ordered_blocks(
                parsed_document,
                source_path=source_path,
                source_version=source_version,
            )
        cleaned = _reconstruct_cleaned(parsed_document)
        if not cleaned.text.strip():
            return ()
        block_cursors = _block_cursors(parsed_document)
        spans = _chunk_spans(cleaned=cleaned, tokenizer=self.tokenizer, policy=self.policy)
        chunks: list[Chunk] = []
        for index, span in enumerate(spans):
            text = cleaned.text[span.start : span.end]
            actual_count = len(_encode(self.tokenizer, text).token_ids)
            if actual_count != span.token_count or actual_count > self.policy.max_tokens:
                raise ChunkingError("Chunk token-count postcondition failed.")
            start_offset, end_offset = cleaned.source_span(span.start, span.end)
            contributing = _contributing_block_ids(block_cursors, span.start, span.end)
            chunks.append(
                Chunk(
                    document_id=parsed_document.document_id,
                    chunk_id=f"{parsed_document.document_id}:{parsed_document.content_hash[:12]}:{index}",
                    chunk_index=index,
                    text=text,
                    source_path=source_path,
                    content_hash=parsed_document.content_hash,
                    chunking_policy_version=self.policy_version,
                    token_count=actual_count,
                    heading_path=span.heading_path,
                    start_offset=start_offset,
                    end_offset=end_offset,
                    source_id=parsed_document.source_id,
                    source_version=source_version,
                    contributing_block_ids=contributing,
                    spans=(
                        SourceSpan(
                            source_id=parsed_document.source_id,
                            relative_locator=source_path,
                            start_offset=start_offset,
                            end_offset=end_offset,
                        ),
                    ),
                )
            )
        return tuple(chunks)

    def _chunk_ordered_blocks(
        self,
        parsed_document: ParsedDocument,
        *,
        source_path: str,
        source_version: str,
    ) -> tuple[Chunk, ...]:
        text = "".join(block.text for block in parsed_document.blocks)
        if not text.strip():
            return ()
        cleaned = CleanedMarkdown(text=text, source_boundaries=parsed_document.source_boundaries)
        cursors = _block_cursors(parsed_document)
        spans: list[_ChunkSpan] = []
        pending: _Section | None = None
        for block, cursor in zip(parsed_document.blocks, cursors):
            block_section = _Section(cursor.cleaned_start, cursor.cleaned_end, block.heading_path)
            block_count = len(_encode(self.tokenizer, block.text).token_ids)
            if block_count > self.policy.max_tokens:
                if pending is not None:
                    pending_text = text[pending.start : pending.end]
                    spans.append(
                        _ChunkSpan(
                            pending.start,
                            pending.end,
                            pending.heading_path,
                            len(_encode(self.tokenizer, pending_text).token_ids),
                        )
                    )
                    pending = None
                spans.extend(
                    _window_section(
                        cleaned=cleaned,
                        section=block_section,
                        tokenizer=self.tokenizer,
                        policy=self.policy,
                    )
                )
                continue
            if pending is None:
                pending = block_section
                continue
            candidate = text[pending.start : block_section.end]
            if len(_encode(self.tokenizer, candidate).token_ids) <= self.policy.max_tokens:
                pending = _Section(pending.start, block_section.end, pending.heading_path)
            else:
                pending_text = text[pending.start : pending.end]
                spans.append(
                    _ChunkSpan(
                        pending.start,
                        pending.end,
                        pending.heading_path,
                        len(_encode(self.tokenizer, pending_text).token_ids),
                    )
                )
                pending = block_section
        if pending is not None:
            pending_text = text[pending.start : pending.end]
            spans.append(
                _ChunkSpan(
                    pending.start,
                    pending.end,
                    pending.heading_path,
                    len(_encode(self.tokenizer, pending_text).token_ids),
                )
            )

        chunks: list[Chunk] = []
        for index, span in enumerate(spans):
            chunk_text = text[span.start : span.end]
            contributing = _contributing_block_ids(cursors, span.start, span.end)
            source_spans = _source_spans_for_range(
                parsed_document,
                cursors,
                span.start,
                span.end,
            )
            chunks.append(
                Chunk(
                    document_id=parsed_document.document_id,
                    chunk_id=(
                        f"{parsed_document.document_id}:"
                        f"{parsed_document.content_hash[:12]}:{index}"
                    ),
                    chunk_index=index,
                    text=chunk_text,
                    source_path=source_path,
                    content_hash=parsed_document.content_hash,
                    chunking_policy_version=self.policy_version_for(
                        parsed_document.parser_id
                    ),
                    token_count=span.token_count,
                    heading_path=span.heading_path,
                    start_offset=span.start,
                    end_offset=span.end,
                    source_id=parsed_document.source_id,
                    source_version=source_version,
                    contributing_block_ids=contributing,
                    spans=source_spans,
                )
            )
        return tuple(chunks)


def _block_cursors(parsed_document: ParsedDocument) -> tuple[_BlockCursor, ...]:
    cursors: list[_BlockCursor] = []
    cursor = 0
    for block in parsed_document.blocks:
        length = len(block.text)
        cursors.append(
            _BlockCursor(block_id=block.block_id, cleaned_start=cursor, cleaned_end=cursor + length)
        )
        cursor += length
    return tuple(cursors)


def _contributing_block_ids(
    cursors: Sequence[_BlockCursor], start: int, end: int
) -> tuple[str, ...]:
    return tuple(
        cursor.block_id for cursor in cursors if cursor.cleaned_start < end and cursor.cleaned_end > start
    )


def _source_spans_for_range(
    parsed_document: ParsedDocument,
    cursors: Sequence[_BlockCursor],
    start: int,
    end: int,
) -> tuple[SourceSpan, ...]:
    output: list[SourceSpan] = []
    for block, cursor in zip(parsed_document.blocks, cursors):
        overlap_start = max(start, cursor.cleaned_start)
        overlap_end = min(end, cursor.cleaned_end)
        if overlap_start >= overlap_end:
            continue
        for source_span in block.spans:
            if source_span.offset_basis == "parsed_character":
                output.append(
                    replace(
                        source_span,
                        start_offset=overlap_start,
                        end_offset=overlap_end,
                    )
                )
            else:
                output.append(source_span)
    return tuple(output)
