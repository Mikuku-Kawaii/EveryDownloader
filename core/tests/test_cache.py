"""验证图片持久化、查询缓存时效与缓存管理接口。"""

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
_ROUTER = import_module("app.api.router")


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
    """验证命名空间隔离、LRU 顺序、到期边界和清空计数。"""
    now = [0.0]
    monkeypatch.setattr(cache_module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    cache = ApiResponseCache(max_items=2)
    cache.set("list", "id", "列表", ttl_seconds=30)
    cache.set("detail", "id", "详情", ttl_seconds=300)
    assert cache.get("list", "id") == "列表"
    cache.set("detail", "new", "新详情", ttl_seconds=300)
    assert cache.get("detail", "id") is None
    assert cache.count() == 2

    now[0] = 30.0
    assert cache.get("list", "id") is None
    assert cache.clear() == 1
    assert cache.count() == 0 and cache.get("detail", "new") is None


@pytest_asyncio.fixture
async def cache_api(tmp_path, monkeypatch):
    """用真实数据库和路由测试缓存，用可计数的数据源替身隔离上游。"""
    providers = ProviderRegistry()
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
    ("list", _BANGUMI_PATH, {"day": "mon"}, _BANGUMI_PATH, {"day": "tue"}, 600),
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
    assert response["is_fallback"] and response["total"] == 1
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
