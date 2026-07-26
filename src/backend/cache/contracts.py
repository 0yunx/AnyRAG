"""Small raw-byte cache ports shared by domain cache wrappers."""

from typing import Protocol


class SyncCacheBackend(Protocol):
    def get(self, key: str) -> bytes | None: ...

    def put(self, key: str, value: bytes, *, ttl_seconds: int) -> None: ...

    def close(self) -> None: ...


class AsyncCacheBackend(Protocol):
    async def get(self, key: str) -> bytes | None: ...

    async def put(self, key: str, value: bytes, *, ttl_seconds: int) -> None: ...

    async def close(self) -> None: ...


class DisabledSyncCache:
    def get(self, key: str) -> None:
        del key
        return None

    def put(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        del key, value, ttl_seconds

    def close(self) -> None:
        return None


class DisabledAsyncCache:
    async def get(self, key: str) -> None:
        del key
        return None

    async def put(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        del key, value, ttl_seconds

    async def close(self) -> None:
        return None
