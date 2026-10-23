from __future__ import annotations

import httpx

from infra.pools.proxy_pool import Proxy


class ProxyTester:
    """代理测活（对应 ProxyPool 的 Tester）。"""

    def __init__(self, test_url: str = "https://www.baidu.com", timeout: float = 10.0) -> None:
        self._test_url = test_url
        self._timeout = timeout

    async def test(self, proxy: Proxy) -> bool:
        proxy_url = f"{proxy.scheme}://{proxy.host}:{proxy.port}"
        try:
            async with httpx.AsyncClient(
                proxy=proxy_url,
                timeout=self._timeout,
                follow_redirects=True,
                trust_env=False,
            ) as client:
                resp = await client.get(self._test_url)
                return resp.status_code < 400
        except httpx.HTTPError:
            return False
