"""Conservative Markdown cleanup with a deterministic raw-source boundary map."""

import unicodedata
from dataclasses import dataclass

from backend.parsers.markdown_blocks import MarkdownLine, scan_markdown_lines

CLEANING_RULE_VERSION = "markdown-clean-v1"
_EXPLICIT_INVISIBLE = frozenset({"\ufeff", "\u200b", "\u200c", "\u200d", "\u2060"})
_PRESERVED_CONTROLS = frozenset({"\t", "\r", "\n"})
_CODE_KINDS = frozenset({"fenced_code", "indented_code"})


@dataclass(frozen=True)
class CleanedMarkdown:
    text: str
    source_boundaries: tuple[int, ...]

    def __post_init__(self) -> None:
        if len(self.source_boundaries) != len(self.text) + 1:
            raise ValueError("Cleaned Markdown requires one raw boundary per text boundary.")
        if any(
            left > right for left, right in zip(self.source_boundaries, self.source_boundaries[1:])
        ):
            raise ValueError("Cleaned Markdown source boundaries must be monotonic.")

    def source_span(self, start: int, end: int) -> tuple[int, int]:
        if not 0 <= start <= end <= len(self.text):
            raise ValueError("Cleaned Markdown span is outside the text.")
        return self.source_boundaries[start], self.source_boundaries[end]


@dataclass(frozen=True)
class _MappedText:
    text: str
    boundaries: tuple[int, ...]
    prose_signature: str | None = None


def _keep_character(character: str) -> bool:
    if character in _EXPLICIT_INVISIBLE:
        return False
    return character in _PRESERVED_CONTROLS or not unicodedata.category(character).startswith("C")


def _clean_line(line: MarkdownLine) -> _MappedText:
    if line.kind in _CODE_KINDS:
        return _MappedText(line.text, tuple(range(line.start, line.end + 1)))
    output: list[str] = []
    boundaries = [line.start]
    for raw_offset, character in enumerate(line.text, start=line.start):
        if not _keep_character(character):
            continue
        if output:
            boundaries[-1] = raw_offset
        output.append(character)
        boundaries.append(raw_offset + 1)
    if output:
        boundaries[-1] = line.end
    return _MappedText("".join(output), tuple(boundaries))


def _combine(items: list[_MappedText]) -> _MappedText:
    if not items:
        return _MappedText("", (0,))
    text: list[str] = []
    boundaries: list[int] = []
    for item in items:
        if not item.text:
            continue
        if not text:
            boundaries.extend(item.boundaries)
        else:
            boundaries[-1] = item.boundaries[0]
            boundaries.extend(item.boundaries[1:])
        text.append(item.text)
    if not text:
        return _MappedText("", (0,))
    return _MappedText("".join(text), tuple(boundaries))


def _paragraph_blocks(lines: list[tuple[MarkdownLine, _MappedText]]) -> list[_MappedText]:
    blocks: list[_MappedText] = []
    index = 0
    while index < len(lines):
        line, mapped = lines[index]
        if line.kind != "prose" or not mapped.text.strip():
            blocks.append(mapped)
            index += 1
            continue
        paragraph: list[_MappedText] = []
        while index < len(lines) and lines[index][0].kind == "prose":
            paragraph.append(lines[index][1])
            index += 1
        while index < len(lines) and lines[index][0].kind == "blank":
            paragraph.append(lines[index][1])
            index += 1
        combined = _combine(paragraph)
        blocks.append(_MappedText(combined.text, combined.boundaries, combined.text.strip()))
    return blocks


def _deduplicate_prose(blocks: list[_MappedText]) -> list[_MappedText]:
    output: list[_MappedText] = []
    index = 0
    while index < len(blocks):
        block = blocks[index]
        if block.prose_signature is None:
            output.append(block)
            index += 1
            continue
        run_end = index + 1
        while run_end < len(blocks) and blocks[run_end].prose_signature == block.prose_signature:
            run_end += 1
        run = blocks[index:run_end]
        output.extend(run if len(run) < 3 else run[:1])
        index = run_end
    return output


def clean_markdown(text: str) -> CleanedMarkdown:
    """Remove narrow noise classes without rewriting Markdown structure."""
    cleaned_lines: list[tuple[MarkdownLine, _MappedText]] = []
    blank_run = 0
    for line in scan_markdown_lines(text):
        mapped = _clean_line(line)
        if line.kind == "blank":
            blank_run += 1
            if blank_run > 2:
                continue
        else:
            blank_run = 0
        cleaned_lines.append((line, mapped))
    combined = _combine(_deduplicate_prose(_paragraph_blocks(cleaned_lines)))
    if combined.text:
        boundaries = list(combined.boundaries)
        boundaries[0] = 0
        boundaries[-1] = len(text)
        return CleanedMarkdown(combined.text, tuple(boundaries))
    return CleanedMarkdown("", (0,))
