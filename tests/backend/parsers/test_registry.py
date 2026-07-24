"""RED tests pinning the target Parser / ParserRegistry contract.

These tests describe the behavior the unified-parser core must satisfy once
step 2 (`src/backend/parsers/contracts.py` + `src/backend/parsers/registry.py`)
lands. They are marked ``xfail(strict=True)`` and use lazy imports so collection
stays green while the modules do not exist yet. When the real implementation
makes a test pass, strict xfail flips it to XPASS=FAILED, forcing removal of the
marker and genuine verification — standard TDD-RED discipline.

Contract source: ``.trellis/tasks/07-24-unified-parser-core/design.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

RED_REASON = "RED: awaiting ParserRegistry implementation (implement.md step 2)"


def _registry():
    from backend.parsers.registry import ParserRegistry, RegistryError
    from backend.parsers.contracts import Parser

    return ParserRegistry, RegistryError, Parser


def _source_file(media_type: str, extension: str):
    from backend.core.documents import SourceFile

    return SourceFile(
        workspace_id="ws",
        source_id="src-1",
        file_name="doc" + extension,
        relative_path="doc" + extension,
        media_type=media_type,
        content=b"body",
        content_hash="h" * 64,
        source_version="h" * 64,
    )


@dataclass
class _FakeParser:
    parser_id: str = "fake"
    parser_version: str = "1"
    supported_media_types: tuple[str, ...] = ("text/markdown",)
    supported_extensions: tuple[str, ...] = (".md",)
    parse_result: tuple = ()
    parse_calls: list = field(default_factory=list)

    def parse(self, source):  # type: ignore[no-untyped-def]
        self.parse_calls.append(source)
        return self.parse_result


@pytest.mark.xfail(strict=True, reason=RED_REASON)
def test_resolve_returns_the_single_matching_parser() -> None:
    ParserRegistry, _RegistryError, _Parser = _registry()
    parser = _FakeParser()
    registry = ParserRegistry((parser,))
    assert registry.resolve(_source_file("text/markdown", ".md")) is parser


@pytest.mark.xfail(strict=True, reason=RED_REASON)
def test_resolve_no_match_raises_typed_registry_error() -> None:
    ParserRegistry, RegistryError, _Parser = _registry()
    registry = ParserRegistry((_FakeParser(),))
    with pytest.raises(RegistryError):
        registry.resolve(_source_file("text/plain", ".md"))


@pytest.mark.xfail(strict=True, reason=RED_REASON)
def test_resolve_never_falls_through_to_a_partial_selector_match() -> None:
    ParserRegistry, RegistryError, _Parser = _registry()
    parser = _FakeParser(supported_media_types=("text/markdown",), supported_extensions=(".md",))
    registry = ParserRegistry((parser,))
    # Wrong media type but matching extension must NOT fall through to the
    # Markdown parser; resolution yields exactly one Parser or raises.
    with pytest.raises(RegistryError):
        registry.resolve(_source_file("text/plain", ".md"))
    assert parser.parse_calls == []


@pytest.mark.xfail(strict=True, reason=RED_REASON)
def test_duplicate_selector_conflict_raises() -> None:
    ParserRegistry, RegistryError, _Parser = _registry()
    first = _FakeParser(parser_id="a")
    second = _FakeParser(parser_id="b")
    with pytest.raises(RegistryError):
        ParserRegistry((first, second))


@pytest.mark.xfail(strict=True, reason=RED_REASON)
def test_selector_normalization_case_and_dot() -> None:
    ParserRegistry, _RegistryError, _Parser = _registry()
    parser = _FakeParser(
        supported_media_types=("TEXT/MARKDOWN",),
        supported_extensions=("MD",),
    )
    registry = ParserRegistry((parser,))
    assert registry.resolve(_source_file("text/markdown", ".md")) is parser
    assert registry.resolve(_source_file("text/Markdown", "md")) is parser


@pytest.mark.xfail(strict=True, reason=RED_REASON)
def test_invalid_declaration_missing_fields_raises() -> None:
    ParserRegistry, RegistryError, _Parser = _registry()

    class _MissingId:
        parser_version = "1"
        supported_media_types = ("text/markdown",)
        supported_extensions = (".md",)

        def parse(self, source):  # type: ignore[no-untyped-def]
            return ()

    with pytest.raises(RegistryError):
        ParserRegistry((_MissingId(),))  # type: ignore[arg-type]


@pytest.mark.xfail(strict=True, reason=RED_REASON)
def test_invalid_declaration_empty_selectors_raises() -> None:
    ParserRegistry, RegistryError, _Parser = _registry()
    with pytest.raises(RegistryError):
        ParserRegistry((_FakeParser(supported_media_types=(), supported_extensions=()),))
