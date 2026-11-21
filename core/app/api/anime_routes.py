"""Mikan 番剧封面墙与详情的独立路由。"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path

from app.api.router import ApiError, Services, require_token
from app.core.models import BangumiDay, BangumiDetailResponse, BangumiListResponse
from app.providers.anime.mikan import MikanProvider

anime_router = APIRouter(prefix="/api/anime", tags=["anime"], dependencies=[Depends(require_token)])

DayFilter = Literal["all", "weekend", BangumiDay]


def _mikan(services: Services) -> MikanProvider:
    """使用当前 Sidecar 注册的 Mikan 插件。"""
    provider = services.providers.get("mikan")
    if not isinstance(provider, MikanProvider):
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "Mikan 数据源尚未接入")
    return provider


@anime_router.get("/bangumi")
async def list_bangumi(services: Services, day: DayFilter = "all", q: str = "") -> BangumiListResponse:
    """按星期或关键词查询番剧卡片。"""
    return await _mikan(services).list_bangumi(day, q, await services.db.get_settings())


@anime_router.get("/bangumi/{bangumi_id}")
async def get_bangumi_detail(
    services: Services, bangumi_id: Annotated[str, Path(pattern=r"^[0-9]+$")],
) -> BangumiDetailResponse:
    """查询番剧海报、字幕组订阅地址及其发行条目。"""
    return await _mikan(services).get_bangumi_detail(bangumi_id, await services.db.get_settings())
