"""漫画封面本地缓存。

卡片列表要秒开，又不想每次渲染都去打上游 CDN，所以把封面落盘到自己目录：
文件名用 `平台_id.扩展名`，超时才回源。目录可选（`settings.covers.dir`），
内容只在本机，不随项目分发。
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from infra.core.errors import UpstreamError

SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
MIME_BY_EXT = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
    "avif": "image/avif",
}
EXT_BY_MIME = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif", "image/avif": "avif"}


def _safe(value: str) -> str:
    cleaned = SAFE_NAME.sub("_", value.strip())[:80]
    return cleaned or "_"


def _defaults() -> Any:
    class _Defaults:
        dir = os.environ.get("INFRA_COVER_CACHE_DIR", ".cache/covers")
        ttl_hours = 168
        max_bytes = 5_000_000
        enabled = True

    return _Defaults()


class CoverCache:
    """按 platform+id 缓存封面字节；写盘走临时文件再替换，避免半截文件。"""

    def __init__(
        self,
        root: Path | str,
        *,
        ttl_hours: int = 168,
        max_bytes: int = 5_000_000,
        enabled: bool = True,
    ) -> None:
        self.root = Path(root)
        self.ttl_seconds = max(0, int(ttl_hours)) * 3600
        self.max_bytes = max(1, int(max_bytes))
        self.enabled = bool(enabled)

    @classmethod
    def from_settings(cls, config: Any | None = None) -> CoverCache:
        """兼容已发布的旧版 infra-core：没有 `covers` 配置时用默认值 + 环境变量。"""
        if config is None:
            config = _defaults()
        return cls(
            getattr(config, "dir", ".cache/covers"),
            ttl_hours=getattr(config, "ttl_hours", 168),
            max_bytes=getattr(config, "max_bytes", 5_000_000),
            enabled=getattr(config, "enabled", True),
        )

    def path(self, platform: str, comic_id: str) -> Path:
        return self.root / _safe(platform) / _safe(comic_id)

    def _find(self, platform: str, comic_id: str) -> Path | None:
        base = self.path(platform, comic_id)
        for ext in MIME_BY_EXT:
            candidate = base.with_suffix(f".{ext}")
            if candidate.is_file():
                return candidate
        return None

    def _fresh(self, file: Path) -> bool:
        if self.ttl_seconds <= 0:
            return False
        return time.time() - file.stat().st_mtime < self.ttl_seconds

    async def get(
        self,
        platform: str,
        comic_id: str,
        fetcher: Callable[[], Awaitable[tuple[bytes, str]]],
    ) -> tuple[bytes, str, bool]:
        """返回 (字节, MIME, 是否命中缓存)。缓存不可用时只回源不落盘。"""
        if self.enabled:
            hit = await asyncio.to_thread(self._find, platform, comic_id)
            if hit is not None and await asyncio.to_thread(self._fresh, hit):
                data = await asyncio.to_thread(hit.read_bytes)
                mime = MIME_BY_EXT.get(hit.suffix.lstrip(".").lower(), "application/octet-stream")
                return data, mime, True

        data, mime = await fetcher()
        if not data:
            raise UpstreamError("封面为空")
        if not self.enabled or len(data) > self.max_bytes:
            return data, mime or "image/jpeg", False

        ext = EXT_BY_MIME.get(mime, "jpg")
        target = self.path(platform, comic_id).with_suffix(f".{ext}")
        await asyncio.to_thread(self._write, target, data)
        return data, mime or "image/jpeg", False

    @staticmethod
    def _write(target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
