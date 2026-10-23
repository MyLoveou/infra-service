from __future__ import annotations

from pydantic import BaseModel, Field


class AcquireRequest(BaseModel):
    platform: str | None = Field(default=None, max_length=32)
    kind: str | None = Field(default=None, max_length=32)
    area: str | None = Field(default=None, max_length=64)
    scheme: str | None = Field(default=None, max_length=16)
    count: int = Field(default=1, ge=1, le=100)


class KeyRequest(BaseModel):
    key: str = Field(min_length=1, max_length=128)
    lease_id: str | None = Field(default=None, max_length=64)
    reason: str | None = Field(default=None, max_length=500)


class TokenGenerateRequest(BaseModel):
    kinds: list[str] = Field(min_length=1, max_length=10)
    count: int = Field(default=1, ge=1, le=100)


class CookieItem(BaseModel):
    platform: str = Field(min_length=1, max_length=32)
    value: str = Field(min_length=1, max_length=8192)
    session_id: str | None = Field(default=None, max_length=128)
    expires_at: float | None = Field(default=None, gt=0)


class CookieIngestRequest(BaseModel):
    items: list[CookieItem] = Field(min_length=1, max_length=100)


class CiweimaoLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=256)
