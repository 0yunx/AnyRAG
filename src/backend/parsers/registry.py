"""Deterministic Parser Registry with explicit conflict detection.

Construction is explicit (in ``composition.py`` for production). Media types
and extensions are normalized at registration. Two Parsers cannot own the same
``(media_type, extension)`` selector. Resolution yields exactly one Parser or
raises a typed Registry error before parsing; the Registry never falls through
to a different Parser.
"""

from __future__ import annotations

from typing import Iterable

from backend.core.documents import SourceFile
from backend.parsers.contracts import Parser


class RegistryError(ValueError):
    """Raised when Parser registration or resolution cannot complete safely."""


def _normalize_media_type(media_type: str) -> str:
    return media_type.strip().casefold()


def _normalize_extension(extension: str) -> str:
    cleaned = extension.strip().casefold()
    if not cleaned:
        return ""
    return cleaned if cleaned.startswith(".") else "." + cleaned


def _file_extension(source: SourceFile) -> str:
    candidate = source.file_name
    dot = candidate.rfind(".")
    if dot < 0 or dot == 0:
        return ""
    return _normalize_extension(candidate[dot:])


class ParserRegistry:
    """Resolve one Parser for a SourceFile or raise a typed error."""

    def __init__(self, parsers: Iterable[Parser]) -> None:
        self._parsers: list[Parser] = []
        self._selectors: dict[tuple[str, str], Parser] = {}
        for parser in parsers:
            self._register(parser)

    def _register(self, parser: Parser) -> None:
        parser_id = getattr(parser, "parser_id", None)
        parser_version = getattr(parser, "parser_version", None)
        media_types = getattr(parser, "supported_media_types", None)
        extensions = getattr(parser, "supported_extensions", None)
        if not (isinstance(parser_id, str) and parser_id):
            raise RegistryError("Parser.parser_id must be a non-empty string.")
        if not (isinstance(parser_version, str) and parser_version):
            raise RegistryError("Parser.parser_version must be a non-empty string.")
        if not (isinstance(media_types, tuple) and media_types):
            raise RegistryError(
                "Parser.supported_media_types must be a non-empty tuple."
            )
        if not (isinstance(extensions, tuple) and extensions):
            raise RegistryError(
                "Parser.supported_extensions must be a non-empty tuple."
            )
        for raw_media in media_types:
            if not isinstance(raw_media, str) or not raw_media.strip():
                raise RegistryError("Parser media types must be non-empty strings.")
        for raw_ext in extensions:
            if not isinstance(raw_ext, str) or not raw_ext.strip():
                raise RegistryError("Parser extensions must be non-empty strings.")
        selectors: set[tuple[str, str]] = set()
        for raw_media in media_types:
            for raw_ext in extensions:
                selector = (_normalize_media_type(raw_media), _normalize_extension(raw_ext))
                if selector in self._selectors:
                    existing = self._selectors[selector]
                    raise RegistryError(
                        f"Selector {selector} is already owned by "
                        f"'{existing.parser_id}'; cannot register '{parser_id}'."
                    )
                if selector in selectors:
                    raise RegistryError(
                        f"Parser '{parser_id}' declares duplicate selector {selector}."
                    )
                selectors.add(selector)
        for selector in selectors:
            self._selectors[selector] = parser
        self._parsers.append(parser)

    def resolve(self, source: SourceFile) -> Parser:
        media_type = _normalize_media_type(source.media_type)
        extension = _file_extension(source)
        selector = (media_type, extension)
        parser = self._selectors.get(selector)
        if parser is None:
            raise RegistryError(
                f"No Parser is registered for media type '{source.media_type}' "
                f"with extension '{source.file_name}'."
            )
        return parser

    @property
    def parsers(self) -> tuple[Parser, ...]:
        return tuple(self._parsers)
