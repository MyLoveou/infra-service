from __future__ import annotations

from fastapi import Header
from infra.core.config import Settings
from infra.core.errors import UnauthorizedError

settings = Settings.load()


async def verify_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
    expected = settings.service.api_key
    if expected and x_api_key != expected:
        raise UnauthorizedError("invalid api key")
