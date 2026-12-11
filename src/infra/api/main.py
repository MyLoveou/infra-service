from __future__ import annotations

import asyncio
import contextlib
from contextlib import asynccontextmanager
from dataclasses import asdict
from functools import lru_cache

from fastapi import APIRouter, Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from infra import __version__
from infra.api.covers import CoverCache
from infra.api.deps import settings, verify_api_key
from infra.api.middleware import BodySizeLimitMiddleware, RateLimitMiddleware, RequestIdMiddleware
from infra.api.schemas import (
    AcquireRequest,
    CiweimaoLoginRequest,
    CookieIngestRequest,
    KeyRequest,
    TokenGenerateRequest,
)
from infra.core.errors import (
    Code,
    InfraError,
    InvalidParamsError,
    PoolExhaustedError,
    UpstreamError,
    fail,
    ok,
)
from infra.core.logging import get_logger
from infra.platforms.ciweimao.api import CiweimaoAdapter
from infra.platforms.comics import Comics
from infra.platforms.douyin.tokens import DouyinAdapter
from infra.platforms.fanqie.api import FanqieAdapter
from infra.platforms.novels import Novels
from infra.platforms.pixiv.api import PixivAdapter
from infra.platforms.qidian.api import QidianAdapter
from infra.pools.cookie_pool import Cookie
from infra.pools.registry import build, names
from infra.storage.redis_client import async_client

logger = get_logger("infra")

redis = async_client(settings.redis.url)
pools = build(redis, settings)
fanqie = FanqieAdapter()
douyin = DouyinAdapter()
qidian = QidianAdapter()
ciweimao = CiweimaoAdapter(api_key=settings.ciweimao.api_key or None)
pixiv = PixivAdapter()
novels = Novels({"fanqie": fanqie, "qidian": qidian, "ciweimao": ciweimao, "pixiv": pixiv})
comics = Comics()
cover_cache = CoverCache.from_settings(getattr(settings, "covers", None))


async def _replenish_worker() -> None:
    interval = max(1, settings.service.replenish_interval)
    target = settings.service.replenish_target
    while True:
        for name, pool in pools.items():
            try:
                await pool.reap_expired()
            except Exception as exc:
                logger.error("pool %s lease reaper failed: %s", name, exc)
            if not pool.replenishable:
                continue
            try:
                stats = await pool.stats()
                deficit = target - stats["available"]
                if deficit > 0:
                    added = await pool.replenish(deficit)
                    logger.info("pool %s replenished +%d", name, added)
            except Exception as exc:
                logger.error("pool %s replenish failed: %s", name, exc)
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(_replenish_worker())
    try:
        try:
            await redis.ping()
            logger.info("redis ready")
        except Exception as exc:
            logger.warning("redis not ready at startup: %s", exc)
        if not settings.service.api_key and settings.service.host not in {
            "127.0.0.1",
            "localhost",
            "::1",
        }:
            logger.warning("API key is empty while binding a non-loopback host")
        if settings.ciweimao.username and settings.ciweimao.password:
            try:
                await ciweimao.login(settings.ciweimao.username, settings.ciweimao.password)
                logger.info("ciweimao login ok")
            except Exception as exc:
                logger.error("ciweimao login failed: %s", exc)
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        for adapter in (fanqie, douyin, qidian, ciweimao, pixiv):
            with contextlib.suppress(Exception):
                await adapter.aclose()
        with contextlib.suppress(Exception):
            await comics.aclose()
        with contextlib.suppress(Exception):
            await redis.aclose()


app = FastAPI(title="infra", version=__version__, lifespan=lifespan)
app.add_middleware(
    RateLimitMiddleware,
    limit_per_minute=settings.service.rate_limit_per_minute,
)
app.add_middleware(
    BodySizeLimitMiddleware,
    max_bytes=settings.service.max_body_bytes,
)
app.add_middleware(RequestIdMiddleware)
if settings.service.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.service.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

api = APIRouter(prefix="/api/v1", dependencies=[Depends(verify_api_key)])


def _filters(body: AcquireRequest) -> dict:
    filters = {}
    for field in ("platform", "kind", "area", "scheme"):
        value = getattr(body, field)
        if value:
            filters[field] = value
    return filters


@api.get("/pools")
async def list_pools():
    data = []
    for name in names():
        stats = await pools[name].stats()
        data.append({"pool": name, "available": stats["available"], "total": stats["total"]})
    return ok(data)


@api.post("/pools/{pool}/acquire")
async def acquire(pool: str, body: AcquireRequest):
    target = pools.get(pool)
    if target is None:
        raise InvalidParamsError(f"unknown pool: {pool}")
    items = await target.acquire(_filters(body), body.count)
    if not items:
        raise PoolExhaustedError(f"no available resource in pool '{pool}'")
    return ok({"items": [asdict(item) for item in items]})


@api.post("/pools/{pool}/release")
async def release(pool: str, body: KeyRequest):
    target = pools.get(pool)
    if target is None:
        raise InvalidParamsError(f"unknown pool: {pool}")
    await target.release(body.key, body.lease_id or "")
    return ok()


@api.post("/pools/{pool}/invalidate")
async def invalidate(pool: str, body: KeyRequest):
    target = pools.get(pool)
    if target is None:
        raise InvalidParamsError(f"unknown pool: {pool}")
    await target.invalidate(body.key, body.lease_id or "")
    return ok()


@api.get("/pools/{pool}/stats")
async def pool_stats(pool: str):
    target = pools.get(pool)
    if target is None:
        raise InvalidParamsError(f"unknown pool: {pool}")
    return ok(await target.stats())


@api.post("/pools/cookie/ingest")
async def cookie_ingest(body: CookieIngestRequest):
    target = pools.get("cookie")
    if target is None:
        raise InvalidParamsError("cookie pool not registered")
    for item in body.items:
        cookie = Cookie.make(
            platform=item.platform,
            value=item.value,
            session_id=item.session_id,
            expires_at=item.expires_at,
        )
        await target.add(cookie)
    return ok({"ingested": len(body.items)})


@api.get("/fanqie/search")
async def fanqie_search(
    q: str = Query(min_length=1, max_length=200),
    page_index: int = Query(default=0, ge=0),
    page_count: int = Query(default=10, ge=1, le=50),
):
    items = await fanqie.search(q, page_index, page_count)
    return ok({"items": items, "page_index": page_index, "has_more": len(items) >= page_count})


@api.get("/fanqie/book/{book_id}")
async def fanqie_book(book_id: str):
    return ok(await fanqie.book(book_id))


@api.get("/fanqie/chapter/{chapter_id}")
async def fanqie_chapter(chapter_id: str):
    return ok(await fanqie.chapter(chapter_id))


@api.get("/fanqie/rank")
async def fanqie_rank():
    return ok({"items": await fanqie.rank()})


@api.get("/qidian/search")
async def qidian_search(
    q: str = Query(min_length=1, max_length=200),
    page_index: int = Query(default=0, ge=0),
    page_count: int = Query(default=10, ge=1, le=50),
):
    items = await qidian.search(q, page_index, page_count)
    return ok({"items": items, "page_index": page_index, "has_more": len(items) >= page_count})


@api.get("/qidian/book/{book_id}")
async def qidian_book(book_id: str):
    return ok(await qidian.book(book_id))


@api.get("/qidian/catalog/{book_id}")
async def qidian_catalog(book_id: str):
    return ok({"chapters": await qidian.catalog(book_id)})


@api.get("/qidian/rank")
async def qidian_rank(
    rank_type: str = Query(default="", max_length=32),
    page: int = Query(default=1, ge=1),
):
    return ok({"items": await qidian.rank(rank_type, page)})


@api.get("/qidian/chapter/{book_id}/{chapter_id}")
async def qidian_chapter(book_id: str, chapter_id: str):
    return ok(await qidian.chapter(book_id, chapter_id))


@api.get("/ciweimao/book/{book_id}")
async def ciweimao_book(book_id: str):
    return ok(await ciweimao.book(book_id))


@api.get("/ciweimao/catalog/{book_id}")
async def ciweimao_catalog(book_id: str):
    return ok({"chapters": await ciweimao.catalog(book_id)})


@api.post("/ciweimao/login")
async def ciweimao_login(body: CiweimaoLoginRequest):
    await ciweimao.login(body.username, body.password)
    return ok({"logged_in": True})


@api.get("/ciweimao/search")
async def ciweimao_search(
    q: str = Query(min_length=1, max_length=200),
    page: int = Query(default=1, ge=1),
):
    return ok({"items": await ciweimao.search(q, page)})


@api.get("/ciweimao/catalog-api/{book_id}")
async def ciweimao_catalog_api(book_id: str):
    return ok({"chapters": await ciweimao.catalog_api(book_id)})


@api.get("/pixiv/search/novels")
async def pixiv_search_novels(
    q: str = Query(min_length=1, max_length=200),
    page: int = Query(default=1, ge=1),
):
    return ok({"items": await pixiv.search_novels(q, page)})


@api.get("/pixiv/search/artworks")
async def pixiv_search_artworks(
    q: str = Query(min_length=1, max_length=200),
    page: int = Query(default=1, ge=1),
):
    return ok({"items": await pixiv.search_artworks(q, page)})


@api.get("/pixiv/novel/{novel_id}")
async def pixiv_novel(novel_id: str):
    return ok(await pixiv.novel(novel_id))


@api.get("/pixiv/artwork/{artwork_id}")
async def pixiv_artwork(artwork_id: str):
    return ok(await pixiv.artwork(artwork_id))


@api.get("/novels/platforms")
async def novels_platforms():
    return ok(novels.platforms())


@api.get("/novels/search")
async def novels_search(
    q: str = Query(min_length=1, max_length=200),
    platform: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
):
    names = [item.strip() for item in platform.split(",") if item.strip()] if platform else None
    return ok(await novels.search(q, platforms=names, page=page, page_size=page_size))


@api.get("/novels/{platform}/book/{book_id}")
async def novels_book(platform: str, book_id: str):
    return ok(await novels.book(platform, book_id))


@api.get("/novels/{platform}/catalog/{book_id}")
async def novels_catalog(platform: str, book_id: str):
    return ok(await novels.catalog(platform, book_id))


@api.get("/novels/{platform}/chapter/{chapter_id}")
async def novels_chapter(platform: str, chapter_id: str, book_id: str = ""):
    return ok(await novels.chapter(platform, chapter_id, book_id=book_id))


@api.get("/novels/{platform}/rank")
async def novels_rank(
    platform: str,
    rank_type: str = Query(default="", max_length=32),
    page: int = Query(default=1, ge=1),
):
    return ok(await novels.rank(platform, rank_type=rank_type, page=page))


@api.get("/comics/platforms")
async def comics_platforms():
    return ok(comics.platforms())


@api.get("/comics/search")
async def comics_search(
    q: str = Query(min_length=1, max_length=200),
    platform: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
):
    names = [item.strip() for item in platform.split(",") if item.strip()] if platform else None
    return ok(await comics.search(q, platforms=names, page=page, page_size=page_size))


@api.get("/comics/{platform}/comic/{comic_id}")
async def comics_detail(platform: str, comic_id: str):
    return ok(await comics.detail(platform, comic_id))


@api.get("/comics/{platform}/comic/{comic_id}/cover")
async def comics_cover(platform: str, comic_id: str):
    fetch = getattr(comics, "cover", None)
    if fetch is None:
        raise UpstreamError("当前 infra-platforms 版本不支持封面接口，请升级依赖")
    data, media_type, cached = await cover_cache.get(
        platform, comic_id, lambda: fetch(platform, comic_id)
    )
    return Response(
        content=data,
        media_type=media_type,
        headers={"X-Cover-Cache": "hit" if cached else "miss"},
    )


@api.post("/douyin/tokens")
async def douyin_tokens(body: TokenGenerateRequest):
    return ok({"items": await douyin.gen_tokens(body.kinds, body.count)})


app.include_router(api)


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "version": __version__}


@app.get("/readyz")
async def readyz():
    try:
        await redis.ping()
    except Exception as exc:
        logger.error("readiness check failed: %s", exc)
        return JSONResponse(
            status_code=503,
            content=fail(Code.UPSTREAM_ERROR, "redis unavailable"),
        )
    return {"status": "ok", "version": __version__}


@lru_cache(maxsize=1)
def _capabilities() -> dict:
    from infra.catalog import build_catalog, load_catalog

    return build_catalog(load_catalog(), None)


@app.get("/api/v1/capabilities")
async def capabilities():
    """公开的项目能力目录，供其他项目快速发现功能。"""
    return ok(_capabilities())


@app.exception_handler(InfraError)
async def infra_error_handler(request: Request, exc: InfraError):
    return JSONResponse(
        status_code=exc.http_status,
        content=fail(exc.code, exc.message),
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    errors = [
        {
            "loc": ".".join(str(part) for part in item.get("loc", ())),
            "msg": item.get("msg", "invalid value"),
            "type": item.get("type", "value_error"),
        }
        for item in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content=fail(Code.INVALID_PARAMS, "invalid request", {"errors": errors}),
    )


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    mapping = {
        401: Code.UNAUTHORIZED,
        404: Code.NOT_FOUND,
        405: Code.METHOD_NOT_ALLOWED,
        429: Code.RATE_LIMITED,
    }
    code = mapping.get(exc.status_code, Code.INVALID_PARAMS)
    return JSONResponse(
        status_code=exc.status_code,
        content=fail(code, str(exc.detail)),
        headers=exc.headers,
    )


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    request_id = getattr(request.state, "request_id", "")
    logger.error(
        "unhandled error request_id=%s",
        request_id,
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    return JSONResponse(
        status_code=500,
        content=fail(Code.INTERNAL_ERROR, "internal server error"),
    )
