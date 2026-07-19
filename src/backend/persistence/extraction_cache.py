"""Extraction-cache adapter backed by the async graph repository."""

from dataclasses import dataclass

from backend.persistence.graph_repository import AsyncGraphRepository


@dataclass(frozen=True)
class SqlExtractionCache:
    repository: AsyncGraphRepository

    async def get(self, cache_key: str) -> str | None:
        return await self.repository.read_extraction_cache(cache_key)

    async def put(self, cache_key: str, payload: str) -> None:
        await self.repository.write_extraction_cache(cache_key, payload)
