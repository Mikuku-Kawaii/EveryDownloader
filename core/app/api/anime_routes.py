"""Mikan 番剧封面墙与详情的独立路由。"""

import asyncio
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, Path, Query, Request

from app.api.router import ApiError, ApiServices, Services, _proxied_cover, require_token
from app.core.cache import api_cache_key
from app.core.models import AppSettings, BangumiDay, BangumiDetailResponse, BangumiListResponse
from app.providers.anime.mikan import MikanProvider

anime_router = APIRouter(prefix="/api/anime", tags=["anime"], dependencies=[Depends(require_token)])

DayFilter = Literal["all", "weekend", BangumiDay]
BANGUMI_HOME_PREFIX = "mikan:bangumi:home:"
BANGUMI_DETAIL_PREFIX = "mikan:bangumi:detail:"


async def _saved_detail(services: ApiServices, key: str) -> BangumiDetailResponse | None:
    """读取上次成功持久化的番剧详情快照，解码失败时忽略。"""
    try:
        saved = await services.db.get_cache(key)
        return BangumiDetailResponse.model_validate(saved) if saved is not None else None
    except Exception:
        return None


def _mikan(services: Services) -> MikanProvider:
    """使用当前 Sidecar 注册的 Mikan 插件。"""
    provider = services.providers.get("mikan")
    if not isinstance(provider, MikanProvider):
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "Mikan 数据源尚未接入")
    return provider


async def _saved_home(services: ApiServices, key: str) -> BangumiListResponse | None:
    """读取上次成功的首页，忽略无法解码的旧快照。"""
    try:
        saved = await services.db.get_cache(key)
        return BangumiListResponse.model_validate(saved) if saved is not None else None
    except ValueError:
        return None


def _start_wall_refresh(
    services: ApiServices, provider: MikanProvider, settings: AppSettings, query: str, season: str = "",
) -> tuple[asyncio.Task[BangumiListResponse], str | None]:
    """在读取磁盘快照前登记或加入刷新，以便首屏与星期切换共用本次请求。"""
    proxy_enabled, proxy_digest = api_cache_key(settings)
    key = (proxy_enabled, proxy_digest, id(provider), query)
    disk_key = None if query else f"{BANGUMI_HOME_PREFIX}{proxy_enabled}:{proxy_digest}"
    if season:
        key = (*key, season)
        disk_key = f"{disk_key}:{season}"

    async def fetch() -> tuple[BangumiListResponse, int]:
        """只持久化成功的首页，断网时继续使用上次实际取得的周表。"""
        wall = (await provider.list_bangumi("all", query, settings, season=season) if season
                else await provider.list_bangumi("all", query, settings))
        if wall.is_fallback:
            snapshot = await _saved_home(services, disk_key) if disk_key else None
            if snapshot is not None:
                wall = snapshot.model_copy(update={
                    "is_fallback": True, "message": "Mikan 刷新失败，已显示该目录上次成功获取的番剧。",
                })
            return wall, 30
        if disk_key:
            await services.db.set_cache(disk_key, wall.model_dump(mode="json"), ttl_seconds=7 * 86400)
        return wall, 600

    pending = services.api_cache.refresh("bangumi_list", key, fetch)
    return cast(asyncio.Task[BangumiListResponse], pending), disk_key


async def preload_bangumi(services: ApiServices) -> None:
    """桌面启动时在后台刷新周表，首次界面请求可直接复用本次刷新。"""
    provider = services.providers.get("mikan")
    if isinstance(provider, MikanProvider):
        settings = await services.db.get_settings()
        services.startup_bangumi_key = api_cache_key(settings, id(provider), "")
        _start_wall_refresh(services, provider, settings, "")


def _wrap_bangumi_covers(request: Request, services: ApiServices, wall: BangumiListResponse) -> BangumiListResponse:
    """将番剧卡片封面统一包装为本地安全图片代理地址。"""
    items = [
        card.model_copy(update={"cover_url": _proxied_cover(request, services, card.cover_url)})
        if card.cover_url else card
        for card in wall.items
    ]
    return wall.model_copy(update={"items": items})


@anime_router.get("/bangumi")
async def list_bangumi(
    request: Request, services: Services, day: DayFilter = "all", q: str = "", refresh: bool = False, wait_for_refresh: bool = False,
    season: Annotated[str | None, Query(pattern=r"^[0-9]{4}-Q[1-4]$")] = None,
    source: Literal["auto", "mikan", "bangumi"] = "auto",
) -> BangumiListResponse:
    """按星期或关键词查询番剧卡片，支持 Bangumi.tv 主源与 Mikan 联动实时刷新。"""
    settings = await services.db.get_settings()
    query = q.strip()
    if season and query:
        raise ApiError(422, "INCOMPATIBLE_FILTERS", "关键词搜索覆盖所有季度，请移除季度筛选。")
    bangumi_provider = getattr(services.providers, "bangumi_provider", None)
    if source == "bangumi" and not season and bangumi_provider is not None:
        wall = await bangumi_provider.list_bangumi(day, query, settings)
        return _wrap_bangumi_covers(request, services, wall.model_copy(update={"source": "bangumi"}))

    provider = _mikan(services)
    key = api_cache_key(settings, id(provider), query)
    if season:
        key = (*key, season)
    just_started = services.startup_bangumi_key == key
    if just_started:
        services.startup_bangumi_key = None
    if wait_for_refresh and (updating := services.api_cache.pending("bangumi_list", key)):
        wall = cast(BangumiListResponse, await asyncio.shield(updating))
        return _wrap_bangumi_covers(request, services, wall.for_day(day))
    cached = services.api_cache.get("bangumi_list", key) if just_started or not refresh else None
    if isinstance(cached, BangumiListResponse):
        return _wrap_bangumi_covers(request, services, cached.for_day(day))
    pending, disk_key = _start_wall_refresh(services, provider, settings, query, season or "")
    if disk_key and not refresh and not wait_for_refresh:
        snapshot = await _saved_home(services, disk_key)
        if snapshot is not None and not pending.done():
            return _wrap_bangumi_covers(request, services, snapshot.model_copy(update={"refresh_pending": True}).for_day(day))
    wall = await asyncio.shield(pending)
    if source == "auto" and wall.is_fallback and not season and bangumi_provider is not None:
        bgm_wall = await bangumi_provider.list_bangumi(day, query, settings)
        if not bgm_wall.is_fallback and bgm_wall.items:
            return _wrap_bangumi_covers(request, services, bgm_wall.model_copy(update={"source": "bangumi"}))
    return _wrap_bangumi_covers(request, services, wall.for_day(day).model_copy(update={"source": wall.source or "mikan"}))


@anime_router.get("/bangumi/{bangumi_id}")
async def get_bangumi_detail(
    request: Request, services: Services, bangumi_id: Annotated[str, Path(pattern=r"^[0-9]+$")], refresh: bool = False,
    source: Literal["auto", "mikan", "bangumi"] = "auto",
) -> BangumiDetailResponse:
    """查询番剧海报、字幕组订阅地址及其发行条目；命中持久化快照时秒开并在后台静默刷新。"""
    provider = _mikan(services)
    bangumi_provider = getattr(services.providers, "bangumi_provider", None)
    settings = await services.db.get_settings()
    proxy_enabled, proxy_digest = api_cache_key(settings)
    key = (proxy_enabled, proxy_digest, id(provider), source, bangumi_id)
    disk_key = f"{BANGUMI_DETAIL_PREFIX}{proxy_enabled}:{proxy_digest}:{source}:{bangumi_id}"
    result = None if refresh else services.api_cache.get("bangumi_detail", key)
    if not isinstance(result, BangumiDetailResponse):
        async def fetch() -> tuple[BangumiDetailResponse, int]:
            """获取详情并在成功时落盘缓存，后续重开直接秒回。"""
            if source == "bangumi" and bangumi_provider is not None:
                detail = await bangumi_provider.get_bangumi_detail(bangumi_id, settings, mikan_provider=provider)
                payload = detail.model_copy(update={"source": "bangumi"})
            else:
                detail = await provider.get_bangumi_detail(bangumi_id, settings)
                payload = detail.model_copy(update={"source": detail.source or "mikan"})
            if not payload.is_fallback:
                try:
                    await services.db.set_cache(disk_key, payload.model_dump(mode="json"), ttl_seconds=24 * 3600)
                except Exception:
                    pass
            return payload, 30 if payload.is_fallback else 300

        pending = services.api_cache.refresh("bangumi_detail", key, fetch)
        snapshot = None if refresh else await _saved_detail(services, disk_key)
        if snapshot is not None and not snapshot.is_fallback and not pending.done():
            result = snapshot
        else:
            result = await asyncio.shield(pending)
    torrents = [
        item.model_copy(update={"cover_url": _proxied_cover(request, services, item.cover_url)})
        if item.cover_url else item
        for item in result.torrents
    ]
    cover = _proxied_cover(request, services, result.cover_url) if result.cover_url else None
    return result.model_copy(update={"cover_url": cover, "torrents": torrents})
