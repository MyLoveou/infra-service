from __future__ import annotations

import asyncio
import time
import uuid
from collections import deque

from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from infra.core.errors import Code, fail


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Attach a stable request id to every response."""

    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = (request.headers.get("X-Request-ID") or uuid.uuid4().hex)[:64]
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    """Reject oversized requests declared through Content-Length."""

    def __init__(self, app, max_bytes: int) -> None:
        super().__init__(app)
        self._max_bytes = max(1, int(max_bytes))

    async def dispatch(self, request: Request, call_next) -> Response:
        raw = request.headers.get("content-length")
        if raw:
            try:
                if int(raw) > self._max_bytes:
                    return JSONResponse(
                        status_code=413,
                        content=fail(Code.INVALID_PARAMS, "request body is too large"),
                    )
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content=fail(Code.INVALID_PARAMS, "invalid Content-Length"),
                )
        return await call_next(request)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Small in-process limiter; use Redis for multi-worker quotas."""

    def __init__(self, app, limit_per_minute: int = 0, window_seconds: int = 60) -> None:
        super().__init__(app)
        self._limit = max(0, int(limit_per_minute))
        self._window = max(1, int(window_seconds))
        self._hits: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    def _key(self, request: Request) -> str:
        return request.headers.get("X-API-Key") or (
            request.client.host if request.client else "unknown"
        )

    async def dispatch(self, request: Request, call_next) -> Response:
        if self._limit <= 0 or request.url.path in {"/healthz", "/readyz"}:
            return await call_next(request)

        key = self._key(request)
        now = time.monotonic()
        async with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] <= now - self._window:
                bucket.popleft()
            if len(bucket) >= self._limit:
                retry_after = max(1, int(self._window - (now - bucket[0])) + 1)
                return JSONResponse(
                    status_code=429,
                    content=fail(Code.RATE_LIMITED, "rate limit exceeded"),
                    headers={"Retry-After": str(retry_after)},
                )
            bucket.append(now)
            if len(self._hits) > 10_000:
                for candidate in [
                    item for item, values in self._hits.items() if not values
                ]:
                    self._hits.pop(candidate, None)

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(self._limit)
        return response
