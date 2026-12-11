"""封面缓存与路由测试（不联网）。"""

from __future__ import annotations

import asyncio
import os
import time

from fastapi.testclient import TestClient

from infra.api import main
from infra.api.covers import CoverCache

JPEG = b"\xff\xd8\xff" + b"0" * 32


def test_miss_then_hit(tmp_path):
    cache = CoverCache(tmp_path)
    calls = {"n": 0}

    async def fetcher():
        calls["n"] += 1
        return JPEG, "image/jpeg"

    first, mime, cached = asyncio.run(cache.get("jmcomic", "42", fetcher))
    second, mime2, cached2 = asyncio.run(cache.get("jmcomic", "42", fetcher))

    assert first == second == JPEG
    assert mime == mime2 == "image/jpeg"
    assert (cached, cached2) == (False, True)
    assert calls["n"] == 1
    assert (tmp_path / "jmcomic" / "42.jpg").is_file()


def test_expired_entry_refetches(tmp_path):
    cache = CoverCache(tmp_path, ttl_hours=1)
    calls = {"n": 0}

    async def fetcher():
        calls["n"] += 1
        return JPEG, "image/jpeg"

    asyncio.run(cache.get("jmcomic", "7", fetcher))
    target = tmp_path / "jmcomic" / "7.jpg"
    old = time.time() - 7200
    os.utime(target, (old, old))

    _data, _mime, cached = asyncio.run(cache.get("jmcomic", "7", fetcher))
    assert cached is False
    assert calls["n"] == 2


def test_oversize_not_cached(tmp_path):
    cache = CoverCache(tmp_path, max_bytes=10)
    big = b"x" * 100

    async def fetcher():
        return big, "image/png"

    data, mime, cached = asyncio.run(cache.get("mangadex", "9", fetcher))
    assert data == big and mime == "image/png" and cached is False
    assert not (tmp_path / "mangadex" / "9.png").exists()


def test_traversal_ids_stay_inside_root(tmp_path):
    cache = CoverCache(tmp_path)

    async def fetcher():
        return JPEG, "image/jpeg"

    asyncio.run(cache.get("../evil", "../../etc/passwd", fetcher))
    written = list(tmp_path.rglob("*.jpg"))
    assert written and tmp_path in written[0].parents
    assert "etc" not in str(written[0].parent)


def test_route_serves_cached_cover(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "cover_cache", CoverCache(tmp_path))
    calls = {"n": 0}

    async def fake_cover(platform: str, comic_id: str):
        calls["n"] += 1
        return JPEG, "image/jpeg"

    monkeypatch.setattr(main.comics, "cover", fake_cover)
    client = TestClient(main.app)

    first = client.get("/api/v1/comics/jmcomic/comic/123/cover")
    second = client.get("/api/v1/comics/jmcomic/comic/123/cover")

    assert first.status_code == 200
    assert first.headers["content-type"].startswith("image/jpeg")
    assert first.headers["x-cover-cache"] == "miss"
    assert second.headers["x-cover-cache"] == "hit"
    assert first.content == second.content == JPEG
    assert calls["n"] == 1


def test_from_settings_without_config_uses_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("INFRA_COVER_CACHE_DIR", str(tmp_path / "env-covers"))
    cache = CoverCache.from_settings(None)

    assert cache.root == tmp_path / "env-covers"
    assert cache.ttl_seconds == 168 * 3600
    assert cache.max_bytes == 5_000_000
    assert cache.enabled is True


class _NoCover:
    """模拟旧版门面：只有 search/detail，没有 cover()。"""


def test_route_reports_missing_contract(tmp_path, monkeypatch):
    """已发布的旧版 infra-platforms 没有 cover()，要给 502 而不是 500。"""
    monkeypatch.setattr(main, "cover_cache", CoverCache(tmp_path))
    monkeypatch.setattr(main, "comics", _NoCover())

    response = TestClient(main.app).get("/api/v1/comics/jmcomic/comic/1/cover")

    assert response.status_code == 502
    assert response.json()["code"] == 10005
