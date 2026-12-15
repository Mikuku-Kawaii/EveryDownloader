"""提供磁盘图片和短期接口缓存的统计与清理接口。"""

import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.anime_routes import BANGUMI_HOME_PREFIX
from app.api.router import Services, require_token
from app.core.models import format_bytes

cache_router = APIRouter(prefix="/api/cache", tags=["cache"], dependencies=[Depends(require_token)])


class CacheStatsResponse(BaseModel):
    """缓存目录、磁盘占用和有效接口缓存数量。"""

    image_count: int
    image_bytes: int
    api_entries: int
    total_bytes: int
    total_text: str
    cache_dir: str


class CacheClearResponse(BaseModel):
    """缓存清理后的文件数、释放空间和操作回执。"""

    ok: bool = True
    cleared_files: int
    freed_bytes: int
    message: str


def _space_text(byte_count: int) -> str:
    """以缓存接口约定的单位格式展示磁盘占用。"""
    amount, unit = format_bytes(byte_count).split()
    if unit == "B":
        return f"{amount} B"
    return f"{float(amount):.1f} {unit.replace('iB', 'B')}"


@cache_router.get("/stats")
async def cache_stats(services: Services) -> CacheStatsResponse:
    """统计磁盘图片缓存和仍有效的接口响应。"""
    cache = services.image_disk_cache
    images = await asyncio.to_thread(cache.stats)
    image_bytes = images["image_bytes"]
    return CacheStatsResponse(
        image_count=images["image_count"], image_bytes=image_bytes, api_entries=services.api_cache.count(),
        total_bytes=image_bytes, total_text=_space_text(image_bytes), cache_dir=str(cache.cache_dir.parent),
    )


@cache_router.post("/clear")
async def clear_cache(services: Services) -> CacheClearResponse:
    """清理图片和接口缓存，并返回实际释放的磁盘空间。"""
    cleared_files, freed_bytes = await asyncio.to_thread(services.image_disk_cache.clear)
    await services.api_cache.stop_refreshes()
    services.api_cache.clear()
    services.startup_bangumi_key = None
    await services.db.clear_cache_prefix(BANGUMI_HOME_PREFIX)
    return CacheClearResponse(
        cleared_files=cleared_files, freed_bytes=freed_bytes,
        message=f"已清理 {cleared_files} 项缓存，释放 {_space_text(freed_bytes)} 空间",
    )
