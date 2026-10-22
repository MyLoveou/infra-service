from __future__ import annotations

import json
import time
from dataclasses import asdict
from typing import Any

from infra.core.errors import ResourceNotFoundError
from infra.pools.base import ResourcePool, T
from redis.asyncio import Redis


class RedisPool(ResourcePool[T]):
    """Redis 背书的资源池基类。

    - items:  hash  `pool:{name}:items`   key -> 资源 JSON
    - avail:  set   `pool:{name}:avail`   可用 key
    - leased: zset  `pool:{name}:leased`  key -> 租约过期时间戳
    """

    lease_ttl: int = 60
    resource_type: type = object

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    def _items_key(self) -> str:
        return f"pool:{self.name}:items"

    def _avail_key(self) -> str:
        return f"pool:{self.name}:avail"

    def _leased_key(self) -> str:
        return f"pool:{self.name}:leased"

    def to_dict(self, resource: T) -> dict[str, Any]:
        return asdict(resource)

    def from_dict(self, data: dict[str, Any]) -> T:
        return self.resource_type(**data)

    def matches(self, resource: T, filters: dict[str, Any]) -> bool:
        raise NotImplementedError

    async def add(self, resource: T) -> None:
        await self._redis.hset(self._items_key(), resource.key, json.dumps(self.to_dict(resource)))
        await self._redis.sadd(self._avail_key(), resource.key)

    async def acquire(self, filters: dict[str, Any] | None = None, count: int = 1) -> list[T]:
        filters = filters or {}
        acquired: list[T] = []
        for key in await self._redis.smembers(self._avail_key()):
            if len(acquired) >= count:
                break
            raw = await self._redis.hget(self._items_key(), key)
            if raw is None:
                await self._redis.srem(self._avail_key(), key)
                continue
            resource = self.from_dict(json.loads(raw))
            if self.matches(resource, filters):
                await self._redis.srem(self._avail_key(), key)
                await self._redis.zadd(self._leased_key(), {key: int(time.time()) + self.lease_ttl})
                acquired.append(resource)
        return acquired

    async def release(self, key: str) -> None:
        if not await self._redis.hexists(self._items_key(), key):
            raise ResourceNotFoundError(f"resource not found: {key}")
        await self._redis.zrem(self._leased_key(), key)
        await self._redis.sadd(self._avail_key(), key)

    async def invalidate(self, key: str) -> None:
        await self._redis.hdel(self._items_key(), key)
        await self._redis.srem(self._avail_key(), key)
        await self._redis.zrem(self._leased_key(), key)

    async def replenish(self, count: int = 10) -> int:
        raise NotImplementedError

    async def stats(self) -> dict[str, Any]:
        total = await self._redis.hlen(self._items_key())
        available = await self._redis.scard(self._avail_key())
        leased = await self._redis.zcard(self._leased_key())
        return {"total": total, "available": available, "leased": leased, "replenishing": False}
