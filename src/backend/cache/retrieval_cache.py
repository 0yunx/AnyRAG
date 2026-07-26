"""Versioned retrieval-result cache above a disposable async byte backend."""

from dataclasses import dataclass
import json
from typing import Mapping

from pydantic import TypeAdapter, ValidationError

from backend.cache.contracts import AsyncCacheBackend
from backend.cache.keys import cache_key, normalize_question
from backend.retrievers.mixed_retriever import MixedRetrievalResult, RetrievalMode

_RESULT = TypeAdapter(MixedRetrievalResult)


@dataclass(frozen=True)
class RetrievalResultCache:
    backend: AsyncCacheBackend
    schema_version: str
    ttl_seconds: int
    max_entry_bytes: int

    async def close(self) -> None:
        await self.backend.close()

    def _key(
        self,
        *,
        workspace_id: str,
        question: str,
        mode: RetrievalMode,
        parameters: Mapping[str, object],
        embedding_model: str,
        keyword_model: str,
        index_version: int,
    ) -> str:
        return cache_key(
            namespace="retrieval",
            workspace_id=workspace_id,
            parts={
                "question": normalize_question(question),
                "mode": mode,
                "parameters": parameters,
                "embedding_model": embedding_model,
                "keyword_model": keyword_model,
                "index_version": index_version,
                "schema_version": self.schema_version,
            },
        )

    async def get(self, **key_parts: object) -> MixedRetrievalResult | None:
        key = self._key_parts(key_parts)
        raw = await self.backend.get(key)
        if raw is None or len(raw) > self.max_entry_bytes:
            return None
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict) or payload.get("schema") != self.schema_version:
                return None
            return _RESULT.validate_python(payload.get("result"))
        except (UnicodeError, json.JSONDecodeError, ValidationError, TypeError, ValueError):
            return None

    async def put(self, result: MixedRetrievalResult, **key_parts: object) -> None:
        key = self._key_parts(key_parts)
        payload = {
            "schema": self.schema_version,
            "result": _RESULT.dump_python(result, mode="json"),
        }
        raw = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        if len(raw) > self.max_entry_bytes:
            return
        await self.backend.put(key, raw, ttl_seconds=self.ttl_seconds)

    def _key_parts(self, values: Mapping[str, object]) -> str:
        try:
            workspace_id = values["workspace_id"]
            question = values["question"]
            mode = values["mode"]
            parameters = values["parameters"]
            embedding_model = values["embedding_model"]
            keyword_model = values["keyword_model"]
            index_version = values["index_version"]
        except KeyError as error:
            raise ValueError("Retrieval cache key parts are incomplete.") from error
        if (
            not isinstance(workspace_id, str)
            or not isinstance(question, str)
            or mode not in {"direct", "entity", "relation", "mix"}
            or not isinstance(parameters, Mapping)
            or not isinstance(embedding_model, str)
            or not isinstance(keyword_model, str)
            or not isinstance(index_version, int)
        ):
            raise ValueError("Retrieval cache key parts are invalid.")
        return self._key(
            workspace_id=workspace_id,
            question=question,
            mode=mode,
            parameters=parameters,
            embedding_model=embedding_model,
            keyword_model=keyword_model,
            index_version=index_version,
        )
