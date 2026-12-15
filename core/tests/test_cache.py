"""验证图片持久化、查询缓存时效与缓存管理接口。"""

import asyncio
import json
import os
from hashlib import sha256
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio

from app.api.cache_routes import cache_router
from app.config import Settings
from app.core import cache as cache_module
from app.core.cache import ApiResponseCache, DiskImageCache
from app.core.models import (
    BangumiCard,
    BangumiDetailResponse,
    BangumiListResponse,
    EngineType,
    MediaCategory,
    MediaItem,
    MovieMeta,
    ProviderHealth,
)
from app.main import create_app
from app.providers import ProviderRegistry
from app.providers.anime import MikanProvider, NyaaProvider

_TOKEN = "cache-test-token"
_HEADERS = {"X-ED-Token": _TOKEN}
_IMAGE_URL = "https://cdn.example/cover.png"
_PROXY_PATH = "/api/proxy/image"
_BANGUMI_PATH = "/api/anime/bangumi"
_ROUTER = import_module("app.api.proxy_routes")


def _digest(url):
    """计算磁盘文件名使用的 URL 摘要。"""
    return sha256(url.encode("utf-8")).hexdigest()


def test_image_disk_layout_and_expiry(tmp_path, monkeypatch):
    """冷启动读取有效副本，热缓存到期后继续回源，磁盘按墙上时钟过期。"""
    wall = [1000.0]
    monkeypatch.setattr(cache_module, "time", SimpleNamespace(time=lambda: wall[0]))
    url = "https://cdn.example/../封面.png?key=../../test"
    body = b"PNG"
    cache = DiskImageCache(tmp_path, disk_ttl_seconds=60)
    cache.put(url, body, "image/png", now_monotonic=10.0)

    digest = _digest(url)
    assert (tmp_path / f"{digest}.bin").read_bytes() == body
    assert json.loads((tmp_path / f"{digest}.json").read_bytes()) == {
        "size": len(body), "cached_at": 1000.0, "media_type": "image/png",
    }

    wall[0] = 1059.0
    cold = DiskImageCache(tmp_path, disk_ttl_seconds=60)
    assert cold.get(url, now_monotonic=0.0) == (body, "image/png")
    wall[0] = 1060.0
    assert DiskImageCache(tmp_path, disk_ttl_seconds=60).get(url, now_monotonic=0.0) is None
    assert cold.get(url, now_monotonic=1799.0) == (body, "image/png")
    assert cache.get(url, now_monotonic=1810.0) is None
    wall[0] = 1059.0
    assert cache.get(url, now_monotonic=1811.0) is None


@pytest.mark.asyncio
async def test_image_proxy_hits_disk_after_restart(tmp_path, monkeypatch):
    """重建应用服务及缓存实例后，图片代理从磁盘响应且不再请求上游。"""
    upstream = AsyncMock(return_value=(b"PNG", "image/png"))
    monkeypatch.setattr(_ROUTER, "_fetch_image", upstream)
    settings = Settings(data_dir=tmp_path, session_token=_TOKEN)
    for _ in range(2):
        app = create_app(settings)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers=_HEADERS,
        ) as client:
            response = await client.get(_PROXY_PATH, params={"url": _IMAGE_URL})
            assert response.status_code == 200 and response.content == b"PNG"
            assert response.headers["Content-Type"] == "image/png"
    upstream.assert_awaited_once()


def test_image_disk_lru_evicts_pairs_to_low_water_mark(tmp_path):
    """磁盘读取提升访问顺序，超限时删除最旧的文件对直到低于 85%。"""
    cache = DiskImageCache(tmp_path, memory_max_items=0, disk_max_bytes=5600)
    urls = [f"{_IMAGE_URL}?id={index}" for index in range(4)]
    for index, url in enumerate(urls[:3], start=1):
        cache.put(url, b"x" * 1600, "image/png", now_monotonic=0.0)
        os.utime(tmp_path / f"{_digest(url)}.bin", (index, index))
    assert cache.stats()["image_count"] == 3
    assert cache.get(urls[0], now_monotonic=0.0) == (b"x" * 1600, "image/png")

    cache.put(urls[3], b"x" * 1600, "image/png", now_monotonic=0.0)
    stats = cache.stats()
    assert stats["image_count"] == 2 and stats["image_bytes"] < 5600 * 0.85
    assert {path.stem for path in tmp_path.iterdir()} == {_digest(urls[0]), _digest(urls[3])}
    assert len(list(tmp_path.iterdir())) == 4


def test_image_memory_lru(tmp_path):
    """热缓存命中提升访问顺序，最久未访问的图片退回磁盘层。"""
    cache = DiskImageCache(tmp_path, memory_max_items=2)
    first, second, third = (f"{_IMAGE_URL}?id={index}" for index in range(3))
    for url in (first, second):
        cache.put(url, b"PNG", "image/png", now_monotonic=0.0)
    assert cache.get(first, now_monotonic=1.0) == (b"PNG", "image/png")
    cache.put(third, b"PNG", "image/png", now_monotonic=1.0)
    assert cache.get(first, now_monotonic=1800.0) is None
    assert cache.get(second, now_monotonic=1800.0) == (b"PNG", "image/png")


def test_image_size_limits(tmp_path):
    """大于 2 MiB 的图片只命中磁盘，大于 4 MiB 时移除同一 URL 的旧缓存。"""
    cache = DiskImageCache(tmp_path)
    body = b"x" * (4 * 1024 * 1024)
    cache.put(_IMAGE_URL, body, "image/png", now_monotonic=0.0)
    assert cache.get(_IMAGE_URL, now_monotonic=1.0) == (body, "image/png")
    (tmp_path / f"{_digest(_IMAGE_URL)}.bin").unlink()
    assert cache.get(_IMAGE_URL, now_monotonic=2.0) is None

    cache.put(_IMAGE_URL, b"PNG", "image/png", now_monotonic=2.0)
    cache.put(_IMAGE_URL, body + b"x", "image/png", now_monotonic=3.0)
    assert cache.get(_IMAGE_URL, now_monotonic=3.0) is None
    assert cache.stats() == {"image_count": 0, "image_bytes": 0}


def test_image_writes_reuse_disk_inventory_until_quota(tmp_path, monkeypatch):
    """连续写入小图共用一次容量统计，冷启动仍计入已有文件。"""
    DiskImageCache(tmp_path).put(_IMAGE_URL, b"x" * 4096, "image/png", now_monotonic=0)
    cache = DiskImageCache(tmp_path, disk_max_bytes=6500)
    scans = 0
    scan = cache._disk_files

    def count_scans():
        """记录实际遍历缓存目录的次数。"""
        nonlocal scans
        scans += 1
        return scan()

    monkeypatch.setattr(cache, "_disk_files", count_scans)
    for number in range(10):
        cache.put(f"{_IMAGE_URL}?{number}", b"x" * 80, "image/png", now_monotonic=0)
    assert scans == 1
    cache.put(f"{_IMAGE_URL}?large", b"x" * 3500, "image/png", now_monotonic=0)
    assert cache.stats()["image_bytes"] <= 6500


@pytest.mark.asyncio
async def test_clear_while_cover_is_loading_does_not_restore_old_copy(tmp_path, monkeypatch):
    """清理后的请求独立取新图，旧请求照常返回但不能覆盖新缓存。"""
    first_started, release = asyncio.Event(), asyncio.Event()

    async def fetch(url, settings):
        """让第一份封面在清理之后才返回。"""
        if not first_started.is_set():
            first_started.set()
            await release.wait()
            return b"old", "image/png"
        return b"new", "image/png"

    monkeypatch.setattr(_ROUTER, "_fetch_image", fetch)
    app = create_app(Settings(data_dir=tmp_path, session_token=_TOKEN))
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers=_HEADERS,
    ) as client:
        params = {"url": _IMAGE_URL}
        first = asyncio.create_task(client.get(_PROXY_PATH, params=params))
        try:
            await asyncio.wait_for(first_started.wait(), 2)
            (await client.post("/api/cache/clear")).raise_for_status()
            second = await asyncio.wait_for(client.get(_PROXY_PATH, params=params), 2)
            assert second.raise_for_status().content == b"new"
        finally:
            release.set()
            assert (await first).raise_for_status().content == b"old"
        assert (await client.get(_PROXY_PATH, params=params)).content == b"new"
        cache = app.state.services.image_disk_cache
        assert DiskImageCache(cache.cache_dir).get(_IMAGE_URL, now_monotonic=0) == (b"new", "image/png")


@pytest.mark.asyncio
async def test_shutdown_releases_cover_fetch_after_client_leaves(tmp_path, monkeypatch):
    """客户端离开后继续共享的封面请求，会随本次服务生命周期一同停止。"""
    started, stopped, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def fetch(url, settings):
        """记录上游连接的打开和回收。"""
        started.set()
        try:
            await release.wait()
            return b"image", "image/png"
        finally:
            stopped.set()

    monkeypatch.setattr(_ROUTER, "_fetch_image", fetch)
    app = create_app(Settings(data_dir=tmp_path, session_token=_TOKEN))
    try:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers=_HEADERS,
        ) as client:
            request = asyncio.create_task(client.get(_PROXY_PATH, params={"url": _IMAGE_URL}))
            await asyncio.wait_for(started.wait(), 2)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            assert not stopped.is_set()
        assert stopped.is_set()
        assert not app.state.services.image_loads
    finally:
        release.set()
        await asyncio.gather(*app.state.services.image_loads.values(), return_exceptions=True)


def test_interrupted_image_update_is_a_cold_miss(tmp_path, monkeypatch):
    """模拟更新中断，同长度的新图片也不会与旧元数据配对。"""
    cache = DiskImageCache(tmp_path)
    cache.put(_IMAGE_URL, b"old", "image/png", now_monotonic=0.0)
    replace = os.replace

    def replace_data_only(source, destination):
        """写入图片后模拟元数据替换失败。"""
        if destination.suffix == ".json":
            raise OSError("模拟磁盘写入失败")
        replace(source, destination)

    monkeypatch.setattr(cache_module.os, "replace", replace_data_only)
    cache.put(_IMAGE_URL, b"new", "image/jpeg", now_monotonic=0.0)
    assert cache.get(_IMAGE_URL, now_monotonic=1.0) == (b"new", "image/jpeg")
    assert DiskImageCache(tmp_path).get(_IMAGE_URL, now_monotonic=1.0) is None
    assert [path.name for path in tmp_path.iterdir()] == [f"{_digest(_IMAGE_URL)}.bin"]


def test_response_cache_namespace_capacity_and_expiry(monkeypatch):
    """验证命名空间独立容量配额、LRU 顺序、到期边界和清空计数。"""
    now = [0.0]
    monkeypatch.setattr(cache_module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    cache = ApiResponseCache(max_items=2)
    cache.set("list", "id1", "列表1", ttl_seconds=30)
    cache.set("list", "id2", "列表2", ttl_seconds=30)
    cache.set("detail", "id1", "详情1", ttl_seconds=300)
    cache.set("detail", "id2", "详情2", ttl_seconds=300)
    # detail 桶满后只淘汰 detail 内最旧项，绝不挤出 list 命名空间
    assert cache.get("detail", "id1") == "详情1"
    cache.set("detail", "id3", "详情3", ttl_seconds=300)
    assert cache.get("detail", "id2") is None
    assert cache.get("detail", "id1") == "详情1"
    assert cache.get("list", "id1") == "列表1"
    assert cache.count() == 4

    now[0] = 30.0
    assert cache.get("list", "id1") is None
    assert cache.clear() == 2
    assert cache.count() == 0 and cache.get("detail", "id3") is None


@pytest_asyncio.fixture
async def cache_api(tmp_path, monkeypatch):
    """用真实数据库和路由测试缓存，用可计数的数据源替身隔离上游。"""
    providers = ProviderRegistry()
    # 缓存 TTL 单元测试需在 30s 降级窗口后连续重查失败上游，关闭 90s 熔断器隔离干扰
    providers.runtime = None
    mikan = MikanProvider()
    providers.register(mikan)
    providers.movie_meta_provider = SimpleNamespace(get_meta=AsyncMock())
    upstream = {
        "search": AsyncMock(), "list": AsyncMock(), "detail": AsyncMock(),
        "movie": providers.movie_meta_provider.get_meta,
    }
    monkeypatch.setattr(mikan, "search", upstream["search"])
    monkeypatch.setattr(mikan, "list_bangumi", upstream["list"])
    monkeypatch.setattr(mikan, "get_bangumi_detail", upstream["detail"])
    app = create_app(Settings(data_dir=tmp_path, session_token=_TOKEN), providers=providers)
    app.include_router(cache_router)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers=_HEADERS,
    ) as client:
        yield client, upstream, providers


def _upstream_response(kind, title, fallback=False):
    """构造各查询接口对应的数据源回执。"""
    if kind == "search":
        item = MediaItem(
            id="1", provider="mikan", category=MediaCategory.ANIME, title=title,
            preferred_engine=EngineType.ARIA2, cover_url=_IMAGE_URL,
        )
        return ([] if fallback else [item]), ProviderHealth(ok=True, count=0 if fallback else 1)
    if kind == "movie":
        return MovieMeta(title=title, poster_url=_IMAGE_URL, is_fallback=fallback)
    if kind == "detail":
        return BangumiDetailResponse(bangumi_id="1", title=title, rss_url="", is_fallback=fallback)
    card = BangumiCard(bangumi_id="1", title=title, day_of_week="mon", day_label="星期一", rss_url="")
    return BangumiListResponse(items=[card], total=1, is_fallback=fallback)


@pytest.mark.asyncio
@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize(("kind", "path", "params", "changed_path", "changed_params", "normal_ttl"), [
    ("search", "/api/search", {"category": "anime", "q": "银河"},
     "/api/search", {"category": "anime", "q": "银河", "page": 2}, 300),
    ("list", _BANGUMI_PATH, {"day": "mon", "q": "银河"}, _BANGUMI_PATH, {"day": "mon", "q": "星空"}, 600),
    ("detail", _BANGUMI_PATH + "/1", {}, _BANGUMI_PATH + "/2", {}, 300),
    ("movie", "/api/movies/meta", {"q": "银河"}, "/api/movies/meta", {"q": "星空"}, 900),
])
async def test_api_ttl_refresh_and_key(
    cache_api, monkeypatch, fallback, kind, path, params, changed_path, changed_params, normal_ttl,
):
    """覆盖正常及降级 TTL、强制刷新覆写、查询参数和代理配置隔离。"""
    client, calls, _ = cache_api
    upstream = calls[kind]
    now = [0.0]
    monkeypatch.setattr(cache_module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    upstream.return_value = _upstream_response(kind, "旧数据", fallback)
    first = (await client.get(path, params=params)).raise_for_status().json()
    assert first["is_fallback"] is (fallback and kind != "search")
    assert (await client.get(path, params=params)).raise_for_status().json() == first
    assert upstream.await_count == 1

    if fallback and kind == "search":
        upstream.return_value = ([], ProviderHealth(ok=False, message="数据源暂不可用"))
    else:
        upstream.return_value = _upstream_response(kind, "刷新数据", fallback)
    fresh = (await client.get(path, params={**params, "refresh": "true"})).raise_for_status().json()
    assert fresh != first and upstream.await_count == 2
    ttl = 30 if fallback else normal_ttl
    now[0] = ttl - 1
    assert (await client.get(path, params=params)).raise_for_status().json() == fresh
    assert upstream.await_count == 2
    now[0] = ttl
    assert (await client.get(path, params=params)).raise_for_status().json() == fresh
    assert upstream.await_count == 3

    (await client.get(changed_path, params=changed_params)).raise_for_status()
    assert upstream.await_count == 4
    settings = (await client.get("/api/settings")).raise_for_status().json()
    for update in ({"proxy_enabled": True}, {"proxy_url": "http://127.0.0.1:8080"}):
        settings.update(update)
        (await client.put("/api/settings", json=settings)).raise_for_status()
        (await client.get(path, params=params)).raise_for_status()
    assert upstream.await_count == 6


@pytest.mark.asyncio
async def test_bangumi_days_share_one_inflight_week_and_refresh(cache_api):
    """并行打开不同星期只请求一次整周，刷新期间仍能读取已有周表。"""
    client, calls, _ = cache_api
    started, release = asyncio.Event(), asyncio.Event()
    week = _upstream_response("list", "星期一的番剧")
    for day in ("sat", "sun", "movie", "ova"):
        week.items.append(week.items[0].model_copy(update={"bangumi_id": day, "day_of_week": day}))
    week.total = len(week.items)

    async def upstream(day, query, settings):
        """挂起上游，以核实切换星期时的实际请求数和返回时机。"""
        assert day == "all" and query == ""
        started.set()
        await release.wait()
        return week

    calls["list"].side_effect = upstream
    all_days = asyncio.create_task(client.get(_BANGUMI_PATH))
    await asyncio.wait_for(started.wait(), 3)
    weekend = asyncio.create_task(client.get(_BANGUMI_PATH, params={"day": "weekend"}))
    release.set()
    all_result, weekend_result = await asyncio.gather(all_days, weekend)
    assert all_result.json()["total"] == 5
    assert [card["day_of_week"] for card in weekend_result.json()["items"]] == ["sat", "sun"]
    assert (await client.get(_BANGUMI_PATH, params={"day": "tue"})).json()["total"] == 0
    assert calls["list"].await_count == 1

    release.clear()
    started.clear()
    refresh = asyncio.create_task(client.get(_BANGUMI_PATH, params={"refresh": "true"}))
    await asyncio.wait_for(started.wait(), 3)
    try:
        movie = await asyncio.wait_for(client.get(_BANGUMI_PATH, params={"day": "movie"}), 2)
        assert [card["day_of_week"] for card in movie.json()["items"]] == ["movie"]
        assert not refresh.done()
    finally:
        release.set()
        await refresh
    assert calls["list"].await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("source_offline", [False, True])
async def test_startup_refresh_reuses_persisted_wall_and_clear(tmp_path, monkeypatch, source_offline):
    """重启先显示快照，再取得同一次更新的成功或离线结果，清理后不复用旧周表。"""
    cfg = Settings(data_dir=tmp_path)
    providers = ProviderRegistry()
    mikan = MikanProvider()
    providers.register(mikan)
    live = _upstream_response("list", "上次在线的番剧")
    fallback = _upstream_response("list", "内置离线条目", fallback=True)
    updated = _upstream_response("list", "本次更新的番剧")
    fetch = AsyncMock(return_value=live)
    monkeypatch.setattr(mikan, "list_bangumi", fetch)
    first = create_app(cfg, providers=providers)
    async with first.router.lifespan_context(first), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=first), base_url="http://testserver",
    ) as client:
        assert (await client.get(_BANGUMI_PATH)).json()["items"][0]["title"] == "上次在线的番剧"

    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(*args):
        """让界面先拿到快照，再放行本次访问的上游结果。"""
        started.set()
        await release.wait()
        return fallback if source_offline else updated

    fetch.side_effect = delayed
    second = create_app(cfg, providers=providers, warm_bangumi=True)
    async with second.router.lifespan_context(second), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=second), base_url="http://testserver",
    ) as client:
        await asyncio.wait_for(started.wait(), 3)
        try:
            first_wall = (await asyncio.wait_for(client.get(_BANGUMI_PATH), 2)).json()
            assert first_wall["refresh_pending"] and first_wall["items"] == live.model_dump()["items"]
            waiting = asyncio.create_task(client.get(_BANGUMI_PATH, params={"wait_for_refresh": "true"}))
            initial = asyncio.create_task(client.get(_BANGUMI_PATH, params={"refresh": "true"}))
            monday = await asyncio.wait_for(client.get(_BANGUMI_PATH, params={"day": "mon"}), 2)
            assert monday.json()["items"] == live.model_dump()["items"]
            assert monday.json()["refresh_pending"] and not initial.done() and not waiting.done()
        finally:
            release.set()
        forced = (await initial).json()
        assert (await waiting).json() == forced
        finished = (await client.get(_BANGUMI_PATH, params={"wait_for_refresh": "true"})).json()
        assert finished == forced and not finished["refresh_pending"]
        assert finished["is_fallback"] is source_offline
        assert finished["items"] == (live if source_offline else updated).model_dump()["items"]
        assert fetch.await_count == 2
        db = second.state.services.db
        await db.set_cache("rss:seen:test", True, ttl_seconds=3600)
        (await client.post("/api/cache/clear")).raise_for_status()
        assert await db.get_cache("rss:seen:test") is True
        after_clear = (await client.get(_BANGUMI_PATH)).json()
        assert after_clear["items"] == (fallback if source_offline else updated).model_dump()["items"]


@pytest.mark.asyncio
async def test_aggregate_and_single_source_share_pending_page(cache_api, monkeypatch):
    """单源可先于慢源显示同一页，聚合与单源只各访问一次真实上游。"""
    client, calls, providers = cache_api
    started, release = asyncio.Event(), asyncio.Event()

    async def slow_source(*args):
        """待单源返回后才允许聚合查询完成。"""
        started.set()
        await release.wait()
        return [], ProviderHealth(ok=True, count=0)

    nyaa = NyaaProvider()
    monkeypatch.setattr(nyaa, "search", slow_source)
    providers.register(nyaa)
    calls["search"].return_value = _upstream_response("search", "同一页")
    params = {"category": "anime", "q": "同一页"}
    combined = asyncio.create_task(client.get("/api/search", params=params))
    try:
        await asyncio.wait_for(started.wait(), 2)
        single = await asyncio.wait_for(client.get("/api/search", params={**params, "provider": "mikan"}), 2)
        assert not combined.done()
    finally:
        release.set()
        aggregate = await combined
    assert aggregate.raise_for_status().json()["items"] == single.raise_for_status().json()["items"]
    calls["search"].assert_awaited_once()
    calls["search"].return_value = _upstream_response("search", "刷新后的单源")
    (await client.get("/api/search", params={**params, "provider": "mikan", "refresh": True})).raise_for_status()
    assert (await client.get("/api/search", params=params)).json()["items"][0]["title"] == "刷新后的单源"
    assert calls["search"].await_count == 2


@pytest.mark.asyncio
async def test_partial_search_with_successful_items_keeps_normal_ttl(cache_api, monkeypatch):
    """聚合查询受单个数据源失败影响时，成功条目仍使用正常的 300 秒 TTL。"""
    client, calls, providers = cache_api
    nyaa = NyaaProvider()
    monkeypatch.setattr(nyaa, "search", AsyncMock(return_value=([], ProviderHealth(ok=False))))
    providers.register(nyaa)
    now = [0.0]
    monkeypatch.setattr(cache_module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    calls["search"].return_value = _upstream_response("search", "银河")
    params = {"category": "anime"}
    response = (await client.get("/api/search", params=params)).raise_for_status().json()
    assert not response["is_fallback"] and response["total"] == 1
    now[0] = 299.0
    assert (await client.get("/api/search", params=params)).raise_for_status().json() == response
    calls["search"].assert_awaited_once()


@pytest.mark.asyncio
async def test_cache_management_auth_stats_and_clear(cache_api, tmp_path, monkeypatch):
    """独立挂载管理路由，验证鉴权、磁盘用量和清空后重新回源。"""
    client, calls, _ = cache_api
    upstream = AsyncMock(return_value=(b"PNG", "image/png"))
    monkeypatch.setattr(_ROUTER, "_fetch_image", upstream)
    image_params = {"url": _IMAGE_URL}
    movie_params = {"q": "银河"}
    calls["movie"].return_value = _upstream_response("movie", "银河")
    (await client.get(_PROXY_PATH, params=image_params)).raise_for_status()
    (await client.get("/api/movies/meta", params=movie_params)).raise_for_status()

    del client.headers["X-ED-Token"]
    for headers in ({}, {"X-ED-Token": "wrong-token"}):
        for method, path in (("GET", "/api/cache/stats"), ("POST", "/api/cache/clear")):
            response = await client.request(method, path, headers=headers)
            assert response.status_code == 401 and response.json()["code"] == "UNAUTHORIZED"
    client.headers.update(_HEADERS)

    cache_root = tmp_path / "cache"
    images = cache_root / "images"
    byte_count = sum(path.stat().st_size for path in images.iterdir())
    saved_file = images / "keep.txt"
    saved_file.write_text("保留", encoding="utf-8")
    nested_cache_file = images / "nested" / "keep.bin"
    nested_cache_file.parent.mkdir()
    nested_cache_file.write_bytes(b"keep")
    stats = (await client.get("/api/cache/stats")).raise_for_status().json()
    assert stats == {
        "image_count": 1, "image_bytes": byte_count, "api_entries": 1, "total_bytes": byte_count,
        "total_text": f"{byte_count} B", "cache_dir": str(cache_root),
    }
    result = (await client.post("/api/cache/clear")).raise_for_status().json()
    assert result == {
        "ok": True, "cleared_files": 2, "freed_bytes": byte_count,
        "message": f"已清理 2 项缓存，释放 {byte_count} B 空间",
    }
    assert saved_file.is_file() and nested_cache_file.is_file()
    empty = (await client.get("/api/cache/stats")).raise_for_status().json()
    assert empty == {**stats, "image_count": 0, "image_bytes": 0, "api_entries": 0, "total_bytes": 0, "total_text": "0 B"}

    (await client.get(_PROXY_PATH, params=image_params)).raise_for_status()
    (await client.get("/api/movies/meta", params=movie_params)).raise_for_status()
    assert upstream.await_count == calls["movie"].await_count == 2
