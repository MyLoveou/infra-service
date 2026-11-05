import asyncio
import os
import time

import pytest
from redis.asyncio import Redis

from infra.core.errors import InvalidParamsError
from infra.pools.cookie_pool import Cookie, CookiePool

REDIS_URL = os.environ.get("REDIS_URL")
pytestmark = pytest.mark.skipif(not REDIS_URL, reason="REDIS_URL is not configured")


async def _pool(lease_ttl: int = 60) -> tuple[Redis, CookiePool]:
    client = Redis.from_url(REDIS_URL, decode_responses=True)
    await client.flushdb()
    return client, CookiePool(client, lease_ttl=lease_ttl)


@pytest.mark.asyncio
async def test_acquire_is_exclusive_and_requires_matching_lease_id():
    client, pool = await _pool()
    try:
        cookie = Cookie.make("fanqie", "session=one", expires_at=time.time() + 60)
        assert await pool.add(cookie) is True

        first = await pool.acquire()
        assert len(first) == 1
        assert first[0].lease_id

        assert await pool.acquire() == []

        with pytest.raises(InvalidParamsError, match="does not match"):
            await pool.release(first[0].key, "wrong-lease")

        await pool.release(first[0].key, first[0].lease_id)
        again = await pool.acquire()
        assert len(again) == 1
        assert again[0].key == first[0].key
        await pool.release(again[0].key, again[0].lease_id)
    finally:
        await client.flushdb()
        await client.aclose()


@pytest.mark.asyncio
async def test_expired_lease_is_reaped_and_can_be_acquired_again():
    client, pool = await _pool(lease_ttl=1)
    try:
        cookie = Cookie.make("fanqie", "session=lease", expires_at=time.time() + 60)
        await pool.add(cookie)
        first = await pool.acquire()
        assert len(first) == 1

        await asyncio.sleep(1.1)
        assert await pool.reap_expired() >= 1

        second = await pool.acquire()
        assert len(second) == 1
        assert second[0].key == first[0].key
        await pool.release(second[0].key, second[0].lease_id)
    finally:
        await client.flushdb()
        await client.aclose()


@pytest.mark.asyncio
async def test_expired_cookie_is_not_issued():
    client, pool = await _pool()
    try:
        expired = Cookie.make("fanqie", "session=expired", expires_at=time.time() - 1)
        await pool.add(expired)

        assert await pool.acquire() == []
        assert await pool.acquire() == []
    finally:
        await client.flushdb()
        await client.aclose()
