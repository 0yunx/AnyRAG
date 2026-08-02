"""Deterministic UTF-8 plain-text Parser for the unified document pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from backend.core.documents import (
    DocumentParseError,
    ParsedDocument,
    SourceFile,
    SourceSpan,
    TextBlock,
)
from backend.loaders.document_source import TXT_POLICY
from backend.loaders.source_file import derive_document_id

TXT_PARSER_ID = "txt"
TXT_PARSER_VERSION = "txt-v1"
MAX_TXT_BLOCK_BYTES = 1024 * 1024


class TxtParserError(DocumentParseError):
    """A safe TXT Parser failure."""


def _paragraphs(text: str) -> list[str]:
    """Split normalized text into non-blank paragraphs separated by blank lines."""
    paragraphs: list[str] = []
    current: list[str] = []
    for line in text.split("\n"):
        if line.strip():
            current.append(line.rstrip())
        elif current:
            paragraphs.append("\n".join(current) + "\n")
            current = []
    if current:
        paragraphs.append("\n".join(current) + "\n")
    return paragraphs


@dataclass(frozen=True)
class TxtParser:
    parser_id: str = TXT_PARSER_ID
    parser_version: str = TXT_PARSER_VERSION
    supported_media_types: tuple[str, ...] = (TXT_POLICY.media_type,)
    supported_extensions: tuple[str, ...] = (TXT_POLICY.extension,)

    def parse(self, source: SourceFile) -> tuple[ParsedDocument, ...]:
        if len(source.content) > TXT_POLICY.max_bytes:
            raise TxtParserError("SOURCE_LIMIT_EXCEEDED", "The TXT byte limit was exceeded.")
        try:
            text = source.content.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise TxtParserError("TXT_INVALID_ENCODING", "The TXT must be valid UTF-8.") from error
        # Upload/loading already normalized CRLF/CR to LF for text policies; the
        # replace below keeps direct Parser use deterministic too.
        paragraphs = _paragraphs(text.replace("\r\n", "\n").replace("\r", "\n"))

        document_id = derive_document_id(
            workspace_id=source.workspace_id,
            file_name=source.file_name,
        )
        blocks: list[TextBlock] = []
        cursor = 0
        for paragraph in paragraphs:
            if len(paragraph.encode("utf-8")) > MAX_TXT_BLOCK_BYTES:
                raise TxtParserError(
                    "SOURCE_LIMIT_EXCEEDED", "The TXT paragraph limit was exceeded."
                )
            end = cursor + len(paragraph)
            blocks.append(
                TextBlock(
                    block_id=f"{document_id}:b{len(blocks)}",
                    block_index=len(blocks),
                    kind="prose",
                    text=paragraph,
                    heading_path=(),
                    spans=(
                        SourceSpan(
                            source_id=source.source_id,
                            relative_locator=source.relative_path,
                            start_offset=cursor,
                            end_offset=end,
                            offset_basis="parsed_character",
                        ),
                    ),
                )
            )
            cursor = end
        return (
            ParsedDocument(
                document_id=document_id,
                source_id=source.source_id,
                logical_key="root",
                parser_id=self.parser_id,
                parser_version=self.parser_version,
                content_hash=source.content_hash,
                blocks=tuple(blocks),
                source_boundaries=tuple(range(cursor + 1)),
                title=Path(source.file_name).stem,
            ),
        )
