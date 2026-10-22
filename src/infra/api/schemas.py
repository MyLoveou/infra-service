from __future__ import annotations

from pydantic import BaseModel, Field


class AcquireRequest(BaseModel):
    platform: str | None = None
    kind: str | None = None
    area: str | None = None
    scheme: str | None = None
    count: int = Field(default=1, ge=1, le=100)


class KeyRequest(BaseModel):
    key: str
    reason: str | None = None


class TokenGenerateRequest(BaseModel):
    kinds: list[str]
    count: int = Field(default=1, ge=1, le=100)


class CookieItem(BaseModel):
    platform: str
    value: str
    session_id: str | None = None
    expires_at: float | None = None


class CookieIngestRequest(BaseModel):
    items: list[CookieItem]


class CiweimaoLoginRequest(BaseModel):
    username: str
    password: str
