"""Deterministic line-level Markdown structure used by cleaning and chunking."""

import re
from dataclasses import dataclass, replace
from typing import Literal

MarkdownLineKind = Literal[
    "blank",
    "fenced_code",
    "indented_code",
    "heading",
    "list",
    "quote",
    "table",
    "html",
    "prose",
]

_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+|$)(.*)$")
_LIST = re.compile(r"^ {0,3}(?:[-+*]|\d+[.)])[ \t]+")
_TABLE_SEPARATOR_CELL = re.compile(r"^\s*:?-{3,}:?\s*$")
_AUTOLINK = re.compile(
    r"^ {0,3}<(?:(?:[A-Za-z][A-Za-z0-9+.-]{1,31}):[^<>\s]*|[^<>\s@]+@[^<>\s@]+)>[ \t]*$"
)
_HTML_CONTAINER_OPEN = re.compile(r"^ {0,3}<([A-Za-z][A-Za-z0-9:-]*)(?:[ \t/>]|$)")
_HTML_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


@dataclass(frozen=True)
class MarkdownLine:
    start: int
    end: int
    text: str
    kind: MarkdownLineKind
    heading_level: int | None = None
    heading_title: str | None = None


def _without_newline(line: str) -> str:
    return line.removesuffix("\n").removesuffix("\r")


def _is_fence_close(line: str, marker: str, length: int) -> bool:
    return re.fullmatch(rf" {{0,3}}{re.escape(marker)}{{{length},}}[ \t]*", line) is not None


def _is_table_separator(line: str) -> bool:
    stripped = line.strip().strip("|")
    cells = stripped.split("|")
    return len(cells) >= 2 and all(_TABLE_SEPARATOR_CELL.fullmatch(cell) for cell in cells)


def _has_table_cells(line: str) -> bool:
    return "|" in line.strip().strip("|")


def _html_block_terminator(line: str) -> str | None:
    stripped = line.lstrip()
    lowered = stripped.casefold()
    for opening, closing in (("<!--", "-->"), ("<?", "?>"), ("<![cdata[", "]]>")):
        if lowered.startswith(opening):
            return closing
    opening_tag = _HTML_CONTAINER_OPEN.match(line)
    if opening_tag is None:
        return None
    tag = opening_tag.group(1).casefold()
    if tag in _HTML_VOID_TAGS or re.search(r"/\s*>\s*$", stripped):
        return None
    return f"</{tag}"


def _classify_tables(lines: list[MarkdownLine]) -> None:
    for index, line in enumerate(lines):
        raw = _without_newline(line.text)
        if line.kind not in {"prose", "table"} or not _is_table_separator(raw) or index == 0:
            continue
        header = lines[index - 1]
        if header.kind not in {"prose", "table"} or not _has_table_cells(
            _without_newline(header.text)
        ):
            continue
        lines[index - 1] = replace(header, kind="table")
        lines[index] = replace(line, kind="table")
        cursor = index + 1
        while cursor < len(lines):
            candidate = lines[cursor]
            if candidate.kind in {
                "blank",
                "fenced_code",
                "indented_code",
                "heading",
                "list",
                "quote",
            }:
                break
            if not _has_table_cells(_without_newline(candidate.text)):
                break
            lines[cursor] = replace(candidate, kind="table")
            cursor += 1


def _indent_width(line: str) -> int:
    prefix = line[: len(line) - len(line.lstrip(" \t"))]
    return sum(4 if character == "\t" else 1 for character in prefix)


def _classify_list_continuations(lines: list[MarkdownLine]) -> None:
    in_list = False
    after_blank = False
    for index, line in enumerate(lines):
        if line.kind == "list":
            in_list = True
            after_blank = False
            continue
        if not in_list:
            continue
        if line.kind == "blank":
            after_blank = True
            continue
        raw = _without_newline(line.text)
        indented = _indent_width(raw) > 0
        if line.kind == "prose" and (not after_blank or indented):
            lines[index] = replace(line, kind="list")
            after_blank = False
            continue
        if indented and line.kind in {"indented_code", "fenced_code", "html", "quote"}:
            lines[index] = replace(line, kind="list")
            after_blank = False
            continue
        in_list = False
        after_blank = False


def scan_markdown_lines(text: str) -> tuple[MarkdownLine, ...]:
    """Classify physical lines while honoring CommonMark-style fenced code."""
    lines: list[MarkdownLine] = []
    offset = 0
    fence_marker: str | None = None
    fence_length = 0
    html_terminator: str | None = None
    for raw_line in text.splitlines(keepends=True):
        line = _without_newline(raw_line)
        start, end = offset, offset + len(raw_line)
        offset = end
        if fence_marker is not None:
            lines.append(MarkdownLine(start, end, raw_line, "fenced_code"))
            if _is_fence_close(line, fence_marker, fence_length):
                fence_marker = None
                fence_length = 0
            continue

        if html_terminator is not None:
            lines.append(MarkdownLine(start, end, raw_line, "html"))
            if html_terminator in line.casefold():
                html_terminator = None
            continue

        opening = _FENCE_OPEN.match(line)
        if opening is not None:
            fence = opening.group(1)
            fence_marker, fence_length = fence[0], len(fence)
            lines.append(MarkdownLine(start, end, raw_line, "fenced_code"))
            continue
        if not line.strip():
            kind: MarkdownLineKind = "blank"
            lines.append(MarkdownLine(start, end, raw_line, kind))
            continue
        if line.startswith(("    ", "\t")):
            lines.append(MarkdownLine(start, end, raw_line, "indented_code"))
            continue
        heading = _HEADING.match(line)
        if heading is not None:
            title = re.sub(r"[ \t]+#+[ \t]*$", "", heading.group(2)).strip()
            lines.append(
                MarkdownLine(
                    start,
                    end,
                    raw_line,
                    "heading",
                    len(heading.group(1)),
                    title,
                )
            )
            continue
        stripped = line.lstrip()
        if _LIST.match(line):
            kind = "list"
        elif stripped.startswith(">"):
            kind = "quote"
        elif stripped.startswith("|"):
            kind = "table"
        elif _AUTOLINK.fullmatch(line):
            kind = "prose"
        elif (terminator := _html_block_terminator(line)) is not None:
            kind = "html"
            if terminator not in line.casefold():
                html_terminator = terminator
        elif stripped.startswith("<") and stripped.endswith(">"):
            kind = "html"
        else:
            kind = "prose"
        lines.append(MarkdownLine(start, end, raw_line, kind))

    _classify_tables(lines)
    _classify_list_continuations(lines)
    return tuple(lines)
