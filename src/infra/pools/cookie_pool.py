from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Any

from infra.pools.redis import RedisPool


@dataclass
class Cookie:
    platform: str
    value: str
    key: str = ""
    session_id: str | None = None
    expires_at: float | None = None
    lease_id: str = ""

    @classmethod
    def make(
        cls,
        platform: str,
        value: str,
        session_id: str | None = None,
        expires_at: float | None = None,
    ) -> Cookie:
        digest = hashlib.sha256(value.encode()).hexdigest()[:16]
        key = f"{platform}:{session_id or digest}"
        return cls(platform=platform, value=value, key=key, session_id=session_id, expires_at=expires_at)


class CookiePool(RedisPool[Cookie]):
    """登录态 cookie 池：如番茄 `sessionid`，通常与代理 IP 绑定。"""

    name = "cookie"
    resource_type = Cookie

    def matches(self, resource: Cookie, filters: dict[str, Any]) -> bool:
        return "platform" not in filters or resource.platform == filters["platform"]

    def is_usable(self, resource: Cookie) -> bool:
        return resource.expires_at is None or resource.expires_at > time.time()
