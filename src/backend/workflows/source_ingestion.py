"""Single prepare entry point for the unified parser core.

``IngestionService.prepare`` is the only place that loads a source, resolves a
Parser, parses it into logical documents, validates the complete domain output
and chunks every document. It returns an immutable
``PreparedSourceSnapshot`` that both Publishers (direct and graph) and the
document-detail path consume; Publishers must not reload, re-parse or re-chunk
the source.

The service is framework-neutral: it depends on three structural Protocol
ports (``SourceLoader``, ``ParserResolver``, ``ChunkerPort``) so production
composition can wire the real ``SourceFileLoader`` /
``ParserRegistry`` / ``DocumentChunker`` and tests can drop in spies. It owns
no LlamaIndex, database, vector-store or provider dependency.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from backend.cache.parser_cache import ParserResultCache
from backend.core.documents import (
    Chunk,
    ParsedDocument,
    PreparedDocument,
    PreparedSourceSnapshot,
    SourceFile,
)
from backend.parsers.contracts import Parser


@runtime_checkable
class SourceLoader(Protocol):
    """Load one source snapshot by its workspace-relative locator."""

    def load(self, source_locator: str) -> SourceFile: ...


@runtime_checkable
class ParserResolver(Protocol):
    """Resolve exactly one Parser for a source or raise a typed error."""

    def resolve(self, source: SourceFile) -> Parser: ...


@runtime_checkable
class ChunkerPort(Protocol):
    """Chunk one parsed document into shared ``Chunk`` values.

    ``source_path`` and ``source_version`` are source-level fields that live
    on ``SourceFile`` (not on ``ParsedDocument``); the caller supplies them so
    the chunker can stamp provenance without duplicating source identity
    across every logical document.
    """

    @property
    def policy_version(self) -> str: ...

    def chunk(
        self,
        parsed_document: ParsedDocument,
        *,
        source_path: str,
        source_version: str,
    ) -> tuple[Chunk, ...]: ...


class IngestionService:
    """The single prepare entry point.

    ``prepare`` runs load -> resolve -> parse -> chunk exactly once per
    source and returns an immutable ``PreparedSourceSnapshot``. Construction
    of the snapshot validates the cross-document invariants from
    ``design.md`` (unique document IDs, unique logical keys, source ownership,
    contiguous chunk indexes), so a Parser emitting duplicate logical keys
    fails before any Publisher mutation.
    """

    __slots__ = ("_loader", "_registry", "_chunker", "_parser_cache")

    def __init__(
        self,
        *,
        loader: SourceLoader,
        registry: ParserResolver,
        chunker: ChunkerPort,
        parser_cache: ParserResultCache | None = None,
    ) -> None:
        self._loader = loader
        self._registry = registry
        self._chunker = chunker
        self._parser_cache = parser_cache

    @property
    def loader(self) -> SourceLoader:
        return self._loader

    @property
    def registry(self) -> ParserResolver:
        return self._registry

    @property
    def chunker(self) -> ChunkerPort:
        return self._chunker

    def validate_source(self, source: SourceFile) -> None:
        """Resolve and parse an in-memory source before it is persisted."""
        parser = self._registry.resolve(source)
        parser.parse(source)

    def policy_identity_for(self, parser_id: str) -> str:
        """Return the chunk policy identity used for one resolved Parser."""
        if not parser_id.strip():
            raise ValueError("Parser ID must not be blank.")
        policy_version_for = getattr(self._chunker, "policy_version_for", None)
        identity = (
            policy_version_for(parser_id)
            if callable(policy_version_for)
            else self._chunker.policy_version
        )
        if not isinstance(identity, str) or not identity.strip():
            raise ValueError("Chunk policy identity must not be blank.")
        return identity

    def close(self) -> None:
        if self._parser_cache is not None:
            self._parser_cache.close()

    def prepare(self, source_locator: str) -> PreparedSourceSnapshot:
        source = self._loader.load(source_locator)
        parser = self._registry.resolve(source)
        documents = self._parser_cache.get(source, parser) if self._parser_cache else None
        if documents is None:
            documents = parser.parse(source)
            if self._parser_cache:
                self._parser_cache.put(source, parser, documents)
        prepared_documents = tuple(
            PreparedDocument(
                document=document,
                chunks=self._chunker.chunk(
                    document,
                    source_path=source.relative_path,
                    source_version=source.source_version,
                ),
            )
            for document in documents
        )
        return PreparedSourceSnapshot(
            source=source,
            parser_id=parser.parser_id,
            parser_version=parser.parser_version,
            chunking_policy_identity=self.policy_identity_for(parser.parser_id),
            prepared_documents=prepared_documents,
            diagnostics=tuple(
                diagnostic
                for prepared in prepared_documents
                for diagnostic in prepared.document.diagnostics
            ),
        )
