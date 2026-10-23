from __future__ import annotations

import hmac

from fastapi import Header

from infra.core.config import Settings
from infra.core.errors import UnauthorizedError

settings = Settings.load()


async def verify_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
    expected = settings.service.api_key
    if not expected:
        return
    if x_api_key is None or not hmac.compare_digest(x_api_key, expected):
        raise UnauthorizedError("invalid api key")
