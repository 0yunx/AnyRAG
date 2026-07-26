"""Fail-open Redis implementations of the raw cache ports."""

from dataclasses import dataclass
from typing import Any

from redis import Redis
from redis.asyncio import Redis as AsyncRedis
from redis.exceptions import RedisError


@dataclass(frozen=True)
class RedisSyncCache:
    client: Redis

    def get(self, key: str) -> bytes | None:
        try:
            value: Any = self.client.get(key)
        except RedisError:
            return None
        return bytes(value) if isinstance(value, (bytes, bytearray, memoryview)) else None

    def put(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        try:
            self.client.set(key, value, ex=ttl_seconds)
        except RedisError:
            return

    def close(self) -> None:
        try:
            self.client.close()
        except RedisError:
            return


@dataclass(frozen=True)
class RedisAsyncCache:
    client: AsyncRedis

    async def get(self, key: str) -> bytes | None:
        try:
            value: Any = await self.client.get(key)
        except RedisError:
            return None
        return bytes(value) if isinstance(value, (bytes, bytearray, memoryview)) else None

    async def put(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        try:
            await self.client.set(key, value, ex=ttl_seconds)
        except RedisError:
            return

    async def close(self) -> None:
        try:
            await self.client.aclose()
        except RedisError:
            return


def build_sync_redis_cache(*, url: str, socket_timeout_seconds: int) -> RedisSyncCache:
    return RedisSyncCache(
        Redis.from_url(
            url,
            socket_timeout=socket_timeout_seconds,
            socket_connect_timeout=socket_timeout_seconds,
            decode_responses=False,
        )
    )


def build_async_redis_cache(*, url: str, socket_timeout_seconds: int) -> RedisAsyncCache:
    return RedisAsyncCache(
        AsyncRedis.from_url(
            url,
            socket_timeout=socket_timeout_seconds,
            socket_connect_timeout=socket_timeout_seconds,
            decode_responses=False,
        )
    )
