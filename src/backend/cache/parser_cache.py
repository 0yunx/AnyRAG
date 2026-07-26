"""Versioned parser-result cache above a disposable byte backend."""

from dataclasses import dataclass
import json
from typing import Sequence

from pydantic import TypeAdapter, ValidationError

from backend.cache.contracts import SyncCacheBackend
from backend.cache.keys import cache_key
from backend.core.documents import ParsedDocument, SourceFile
from backend.parsers.contracts import Parser

_DOCUMENTS = TypeAdapter(tuple[ParsedDocument, ...])


@dataclass(frozen=True)
class ParserResultCache:
    backend: SyncCacheBackend
    schema_version: str
    ttl_seconds: int
    max_entry_bytes: int

    def close(self) -> None:
        self.backend.close()

    def _key(self, source: SourceFile, parser: Parser) -> str:
        return cache_key(
            namespace="parser",
            workspace_id=source.workspace_id,
            parts={
                "source_id": source.source_id,
                "content_hash": source.content_hash,
                "parser_id": parser.parser_id,
                "parser_version": parser.parser_version,
                "schema_version": self.schema_version,
            },
        )

    def get(self, source: SourceFile, parser: Parser) -> tuple[ParsedDocument, ...] | None:
        raw = self.backend.get(self._key(source, parser))
        if raw is None or len(raw) > self.max_entry_bytes:
            return None
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict) or payload.get("schema") != self.schema_version:
                return None
            return _DOCUMENTS.validate_python(payload.get("documents"))
        except (UnicodeError, json.JSONDecodeError, ValidationError, TypeError, ValueError):
            return None

    def put(
        self,
        source: SourceFile,
        parser: Parser,
        documents: Sequence[ParsedDocument],
    ) -> None:
        payload = {
            "schema": self.schema_version,
            "documents": _DOCUMENTS.dump_python(tuple(documents), mode="json"),
        }
        raw = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        if len(raw) > self.max_entry_bytes:
            return
        self.backend.put(self._key(source, parser), raw, ttl_seconds=self.ttl_seconds)
