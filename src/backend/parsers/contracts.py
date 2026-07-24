"""The Parser Protocol and shared parser contracts.

Framework-neutral: a Parser turns one ``SourceFile`` into a tuple of
``ParsedDocument`` values. The Protocol declares the four identity/selector
fields the Registry dedupes on; implementations must expose them as attributes.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from backend.core.documents import ParsedDocument, SourceFile


@runtime_checkable
class Parser(Protocol):
    """Convert one source file into zero or more logical documents."""

    parser_id: str
    parser_version: str
    supported_media_types: tuple[str, ...]
    supported_extensions: tuple[str, ...]

    def parse(self, source: SourceFile) -> tuple[ParsedDocument, ...]: ...
