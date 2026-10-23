from __future__ import annotations

import hmac
import json
import time
import uuid
from dataclasses import asdict
from typing import Any

from redis.asyncio import Redis

from infra.core.errors import InvalidParamsError, ResourceNotFoundError
from infra.pools.base import ResourcePool, T

_ADD_SCRIPT = """
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
if redis.call('ZSCORE', KEYS[2], ARGV[1]) then
    return 0
end
redis.call('SADD', KEYS[3], ARGV[1])
return 1
"""

_ACQUIRE_SCRIPT = """
if redis.call('SREM', KEYS[1], ARGV[1]) == 0 then
    return 0
end
redis.call('ZADD', KEYS[2], ARGV[2], ARGV[1])
redis.call('HSET', KEYS[3], ARGV[1], ARGV[3])
return 1
"""

_RELEASE_SCRIPT = """
local owner = redis.call('HGET', KEYS[3], ARGV[1])
if owner and ARGV[2] == '' then
    return -2
end
if owner and owner ~= ARGV[2] then
    return -1
end
redis.call('ZREM', KEYS[2], ARGV[1])
redis.call('HDEL', KEYS[3], ARGV[1])
if redis.call('HEXISTS', KEYS[1], ARGV[1]) == 1 then
    redis.call('SADD', KEYS[4], ARGV[1])
end
return 1
"""

_REAP_SCRIPT = """
local score = redis.call('ZSCORE', KEYS[1], ARGV[1])
if (not score) or tonumber(score) > tonumber(ARGV[2]) then
    return 0
end
redis.call('ZREM', KEYS[1], ARGV[1])
redis.call('HDEL', KEYS[2], ARGV[1])
if redis.call('HEXISTS', KEYS[3], ARGV[1]) == 1 then
    redis.call('SADD', KEYS[4], ARGV[1])
end
return 1
"""

_DISCARD_SCRIPT = """
redis.call('HDEL', KEYS[1], ARGV[1])
redis.call('SREM', KEYS[2], ARGV[1])
redis.call('ZREM', KEYS[3], ARGV[1])
redis.call('HDEL', KEYS[4], ARGV[1])
return 1
"""


class RedisPool(ResourcePool[T]):
    """Redis 背书的资源池基类。

    - items:  hash  `pool:{name}:items`       key -> 资源 JSON
    - avail:  set   `pool:{name}:avail`       可用 key
    - leased: zset  `pool:{name}:leased`      key -> 租约过期时间戳
    - owners: hash  `pool:{name}:owners`      key -> lease_id
    """

    resource_type: type = object

    def __init__(self, redis: Redis, lease_ttl: int = 60) -> None:
        self._redis = redis
        self.lease_ttl = max(1, int(lease_ttl))

    def _items_key(self) -> str:
        return f"pool:{self.name}:items"

    def _avail_key(self) -> str:
        return f"pool:{self.name}:avail"

    def _leased_key(self) -> str:
        return f"pool:{self.name}:leased"

    def _owners_key(self) -> str:
        return f"pool:{self.name}:owners"

    def to_dict(self, resource: T) -> dict[str, Any]:
        data = asdict(resource)
        data.pop("lease_id", None)
        return data

    def from_dict(self, data: dict[str, Any]) -> T:
        payload = dict(data)
        payload.pop("lease_id", None)
        return self.resource_type(**payload)

    def matches(self, resource: T, filters: dict[str, Any]) -> bool:
        raise NotImplementedError

    def is_usable(self, resource: T) -> bool:
        return True

    async def add(self, resource: T) -> bool:
        key = str(getattr(resource, "key", "") or "")
        if not key:
            raise InvalidParamsError("resource key is required")
        payload = json.dumps(self.to_dict(resource), ensure_ascii=False)
        created = await self._redis.eval(
            _ADD_SCRIPT,
            3,
            self._items_key(),
            self._leased_key(),
            self._avail_key(),
            key,
            payload,
        )
        return bool(created)

    async def acquire(self, filters: dict[str, Any] | None = None, count: int = 1) -> list[T]:
        filters = filters or {}
        acquired: list[T] = []
        await self.reap_expired()
        for key in await self._redis.smembers(self._avail_key()):
            if len(acquired) >= count:
                break
            raw = await self._redis.hget(self._items_key(), key)
            if raw is None:
                await self._redis.srem(self._avail_key(), key)
                continue
            resource = self.from_dict(json.loads(raw))
            if not self.matches(resource, filters):
                continue
            if not self.is_usable(resource):
                await self._discard(key)
                continue

            lease_id = uuid.uuid4().hex
            expires_at = int(time.time()) + self.lease_ttl
            leased = await self._redis.eval(
                _ACQUIRE_SCRIPT,
                3,
                self._avail_key(),
                self._leased_key(),
                self._owners_key(),
                key,
                expires_at,
                lease_id,
            )
            if not leased:
                continue
            resource.lease_id = lease_id
            acquired.append(resource)
        return acquired

    async def release(self, key: str, lease_id: str = "") -> None:
        if not await self._redis.hexists(self._items_key(), key):
            raise ResourceNotFoundError(f"resource not found: {key}")
        result = await self._redis.eval(
            _RELEASE_SCRIPT,
            4,
            self._items_key(),
            self._leased_key(),
            self._owners_key(),
            self._avail_key(),
            key,
            lease_id,
        )
        if result == -2:
            raise InvalidParamsError("lease_id is required for this lease")
        if result == -1:
            raise InvalidParamsError("lease_id does not match this lease")

    async def invalidate(self, key: str, lease_id: str = "") -> None:
        owner = await self._redis.hget(self._owners_key(), key)
        if owner:
            if not lease_id:
                raise InvalidParamsError("lease_id is required for this lease")
            if not hmac.compare_digest(str(owner), lease_id):
                raise InvalidParamsError("lease_id does not match this lease")
        await self._discard(key)

    async def _discard(self, key: str) -> None:
        await self._redis.eval(
            _DISCARD_SCRIPT,
            4,
            self._items_key(),
            self._avail_key(),
            self._leased_key(),
            self._owners_key(),
            key,
        )

    async def reap_expired(self, limit: int = 100) -> int:
        now = int(time.time())
        keys = await self._redis.zrangebyscore(
            self._leased_key(),
            "-inf",
            now,
            start=0,
            num=max(1, limit),
        )
        reaped = 0
        for key in keys:
            raw = await self._redis.hget(self._items_key(), key)
            if raw is not None and not self.is_usable(self.from_dict(json.loads(raw))):
                await self._discard(key)
                reaped += 1
                continue
            result = await self._redis.eval(
                _REAP_SCRIPT,
                4,
                self._leased_key(),
                self._owners_key(),
                self._items_key(),
                self._avail_key(),
                key,
                now,
            )
            reaped += int(result or 0)
        return reaped

    async def replenish(self, count: int = 10) -> int:
        raise NotImplementedError

    async def stats(self) -> dict[str, Any]:
        now = int(time.time())
        total = await self._redis.hlen(self._items_key())
        available = await self._redis.scard(self._avail_key())
        leased = await self._redis.zcount(self._leased_key(), now, "+inf")
        expired = await self._redis.zcount(self._leased_key(), "-inf", now)
        return {
            "total": total,
            "available": available,
            "leased": leased,
            "expired": expired,
            "replenishing": False,
        }
