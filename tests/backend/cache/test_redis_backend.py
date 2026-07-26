"""Redis failures remain cache misses/no-ops."""

import asyncio
from typing import Any

from redis.exceptions import ConnectionError

from backend.cache.redis_backend import RedisAsyncCache, RedisSyncCache


class FailingSyncRedis:
    def get(self, key: str) -> bytes:
        del key
        raise ConnectionError("offline")

    def set(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs
        raise ConnectionError("offline")

    def close(self) -> None:
        raise ConnectionError("offline")


class FailingAsyncRedis:
    async def get(self, key: str) -> bytes:
        del key
        raise ConnectionError("offline")

    async def set(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs
        raise ConnectionError("offline")

    async def aclose(self) -> None:
        raise ConnectionError("offline")


def test_sync_redis_cache_fails_open() -> None:
    cache = RedisSyncCache(FailingSyncRedis())  # type: ignore[arg-type]
    assert cache.get("key") is None
    cache.put("key", b"value", ttl_seconds=10)
    cache.close()


def test_async_redis_cache_fails_open() -> None:
    async def scenario() -> None:
        cache = RedisAsyncCache(FailingAsyncRedis())  # type: ignore[arg-type]
        assert await cache.get("key") is None
        await cache.put("key", b"value", ttl_seconds=10)
        await cache.close()

    asyncio.run(scenario())
