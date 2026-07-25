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
    """Convert one source file into zero or more logical documents.

    The four identity/selector fields are exposed as read-only properties:
    a Parser declares its identity at construction and callers (Registry,
    IngestionService, PreparedSourceSnapshot) must never mutate it. Frozen
    dataclass parsers and mutable test doubles both satisfy this contract
    because mypy allows a settable instance attribute to satisfy a read-only
    protocol member, while the reverse would be unsafe.
    """

    @property
    def parser_id(self) -> str: ...

    @property
    def parser_version(self) -> str: ...

    @property
    def supported_media_types(self) -> tuple[str, ...]: ...

    @property
    def supported_extensions(self) -> tuple[str, ...]: ...

    def parse(self, source: SourceFile) -> tuple[ParsedDocument, ...]: ...
