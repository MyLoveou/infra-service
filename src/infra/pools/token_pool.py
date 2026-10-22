from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from typing import Any

from infra.pools.redis import RedisPool

_MS_TOKEN_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+-"
_rng = random.SystemRandom()


@dataclass
class Token:
    kind: str
    value: str
    key: str = ""
    expires_at: float | None = None

    @classmethod
    def make(cls, kind: str, value: str, expires_at: float | None = None) -> Token:
        key = f"{kind}:{hashlib.sha1(value.encode()).hexdigest()[:8]}"
        return cls(kind=kind, value=value, key=key, expires_at=expires_at)


class TokenPool(RedisPool[Token]):
    """token 池：`ttwid` / `msToken` 等，real / false 按 `kind` 分开。"""

    name = "token"
    resource_type = Token
    replenishable = True

    def matches(self, resource: Token, filters: dict[str, Any]) -> bool:
        return "kind" not in filters or resource.kind == filters["kind"]

    async def replenish(self, count: int = 10) -> int:
        added = 0
        for _ in range(count):
            token = Token.make("msToken_false", _gen_false_ms_token())
            await self.add(token)
            added += 1
        return added


def _gen_false_ms_token() -> str:
    return "".join(_rng.choice(_MS_TOKEN_ALPHABET) for _ in range(182)) + "=="
