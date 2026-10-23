from __future__ import annotations

from redis.asyncio import Redis

from infra.core.config import Settings
from infra.pools.base import ResourcePool
from infra.pools.cookie_pool import CookiePool
from infra.pools.device_pool import DevicePool
from infra.pools.proxy_pool import ProxyPool
from infra.pools.proxy_source import PaidProxySource
from infra.pools.proxy_tester import ProxyTester
from infra.pools.token_pool import TokenPool

_REGISTRY: dict[str, type[ResourcePool]] = {}


def register(pool_cls: type[ResourcePool]) -> type[ResourcePool]:
    _REGISTRY[pool_cls.name] = pool_cls
    return pool_cls


for _cls in (TokenPool, CookiePool, DevicePool, ProxyPool):
    register(_cls)


def build(redis: Redis, settings: Settings | None = None) -> dict[str, ResourcePool]:
    current = settings or Settings()
    cfg = current.proxy
    lease_ttl = current.service.lease_ttl
    sources = [PaidProxySource(cfg.source_url)] if cfg.source_url else []
    tester = ProxyTester(cfg.test_url, cfg.test_timeout) if sources else None
    pools: dict[str, ResourcePool] = {}
    for name, cls in _REGISTRY.items():
        if cls is ProxyPool:
            pools[name] = cls(redis, sources=sources, tester=tester, lease_ttl=lease_ttl)
        else:
            pools[name] = cls(redis, lease_ttl=lease_ttl)
    return pools


def names() -> list[str]:
    return list(_REGISTRY.keys())
