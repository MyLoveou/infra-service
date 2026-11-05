from __future__ import annotations

from types import SimpleNamespace
from typing import Self

import httpx
import pytest

from infra.core.config import ProxyConfig, Settings
from infra.pools import registry
from infra.pools.proxy_pool import Proxy, ProxyPool
from infra.pools.proxy_source import PaidProxySource, ProxySource
from infra.pools.proxy_tester import ProxyTester


class FakeSource(ProxySource):
    name = "fake"

    def __init__(self, proxies: list[Proxy]) -> None:
        self._proxies = proxies

    async def fetch(self, client: httpx.AsyncClient) -> list[Proxy]:
        return list(self._proxies)


class FakeTester(ProxyTester):
    def __init__(self, healthy: set[str]) -> None:
        super().__init__()
        self._healthy = healthy
        self.tested: list[str] = []

    async def test(self, proxy: Proxy) -> bool:
        self.tested.append(proxy.key)
        return proxy.key in self._healthy


class RecordingProxyPool(ProxyPool):
    def __init__(self, sources: list[ProxySource], tester: ProxyTester | None = None) -> None:
        super().__init__(redis=None, sources=sources, tester=tester)
        self.added: list[Proxy] = []

    async def add(self, resource: Proxy) -> bool:
        self.added.append(resource)
        return True


@pytest.mark.asyncio
async def test_replenish_filters_and_dedupes() -> None:
    p1 = Proxy.make("1.1.1.1", 8080)
    p2 = Proxy.make("2.2.2.2", 8080)
    tester = FakeTester({p2.key})
    pool = RecordingProxyPool([FakeSource([p1, p1, p2])], tester)

    added = await pool.replenish(count=5)

    assert added == 1
    assert [proxy.key for proxy in pool.added] == [p2.key]
    assert tester.tested == [p1.key, p2.key]


def test_proxy_pool_is_replenishable_only_with_sources() -> None:
    assert RecordingProxyPool([]).replenishable is False
    assert RecordingProxyPool([FakeSource([])]).replenishable is True


def test_build_wires_proxy_source_and_tester() -> None:
    settings = Settings(proxy=ProxyConfig(source_url="https://example.test/proxies"))

    pools = registry.build(redis=object(), settings=settings)
    proxy_pool = pools["proxy"]

    assert isinstance(proxy_pool, ProxyPool)
    assert proxy_pool.replenishable is True
    assert len(proxy_pool._sources) == 1
    assert isinstance(proxy_pool._sources[0], PaidProxySource)
    assert isinstance(proxy_pool._tester, ProxyTester)


def test_build_leaves_proxy_disabled_without_source() -> None:
    pools = registry.build(redis=object())

    assert pools["proxy"].replenishable is False


@pytest.mark.asyncio
async def test_proxy_tester_uses_per_proxy_client(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[dict] = []

    class FakeClient:
        def __init__(self, **kwargs) -> None:
            created.append(kwargs)

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *args) -> bool:
            return False

        async def get(self, url: str) -> SimpleNamespace:
            return SimpleNamespace(status_code=200)

    monkeypatch.setattr("infra.pools.proxy_tester.httpx.AsyncClient", FakeClient)
    tester = ProxyTester(test_url="https://check.test", timeout=3.0)

    assert await tester.test(Proxy.make("1.2.3.4", 8080)) is True
    assert created[0]["proxy"] == "http://1.2.3.4:8080"
    assert created[0]["timeout"] == 3.0
    assert created[0]["trust_env"] is False
