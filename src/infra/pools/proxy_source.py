from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod

import httpx

from infra.pools.proxy_pool import Proxy

_IP_PORT_RE = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3}):(\d{2,5})")


class ProxySource(ABC):
    """代理源基类（对应 ProxyPool 的 Getter/Crawler）。"""

    name: str = ""

    @abstractmethod
    async def fetch(self, client: httpx.AsyncClient) -> list[Proxy]:
        """抓取代理列表。"""


class PaidProxySource(ProxySource):
    """付费代理源：从可配置的提取接口拉取。

    响应可为纯文本 `ip:port`（每行一个）或 JSON 数组 `[{"host":..., "port":...}]`。
    """

    name = "paid"

    def __init__(self, url: str) -> None:
        self._url = url

    async def fetch(self, client: httpx.AsyncClient) -> list[Proxy]:
        resp = await client.get(self._url)
        resp.raise_for_status()
        return self._parse(resp.text)

    @staticmethod
    def _parse(text: str) -> list[Proxy]:
        stripped = text.strip()
        if stripped.startswith("["):
            data = json.loads(stripped)
            return [Proxy.make(host=str(item["host"]), port=int(item["port"])) for item in data]
        return [Proxy.make(host=host, port=int(port)) for host, port in _IP_PORT_RE.findall(text)]
