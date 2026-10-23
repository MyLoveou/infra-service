from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

from infra.pools.redis import RedisPool

if TYPE_CHECKING:
    from infra.pools.proxy_source import ProxySource
    from infra.pools.proxy_tester import ProxyTester


@dataclass
class Proxy:
    host: str
    port: int
    scheme: str = "http"
    key: str = ""
    area: str | None = None
    lease_id: str = ""

    @classmethod
    def make(cls, host: str, port: int, scheme: str = "http", area: str | None = None) -> Proxy:
        return cls(host=host, port=port, scheme=scheme, key=f"{scheme}://{host}:{port}", area=area)


class ProxyPool(RedisPool[Proxy]):
    """IP 池：对接付费代理源 + 测活的适配层（参照 ProxyPool 的 Getter/Tester 架构）。"""

    name = "proxy"
    resource_type = Proxy

    def __init__(
        self,
        redis,
        sources: list[ProxySource] | None = None,
        tester: ProxyTester | None = None,
        lease_ttl: int = 60,
    ) -> None:
        super().__init__(redis, lease_ttl=lease_ttl)
        self._sources = sources or []
        self._tester = tester

    @property
    def replenishable(self) -> bool:
        return bool(self._sources)

    def matches(self, resource: Proxy, filters: dict[str, Any]) -> bool:
        area_ok = "area" not in filters or resource.area == filters["area"]
        scheme_ok = "scheme" not in filters or resource.scheme == filters["scheme"]
        return area_ok and scheme_ok

    async def replenish(self, count: int = 10) -> int:
        if not self._sources:
            raise NotImplementedError("no proxy source configured")
        added = 0
        seen: set[str] = set()
        async with httpx.AsyncClient(follow_redirects=True) as client:
            for source in self._sources:
                proxies = await source.fetch(client)
                for proxy in proxies:
                    if added >= count:
                        return added
                    if proxy.key in seen:
                        continue
                    seen.add(proxy.key)
                    if self._tester and not await self._tester.test(proxy):
                        continue
                    if await self.add(proxy):
                        added += 1
        return added
