"""AniList GraphQL API 动画多语言标题映射与高清海报补全。"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from pydantic import BaseModel

from app.core.cache import ApiResponseCache, api_cache_key
from app.core.models import AppSettings
from app.providers.base import build_http_client

_GRAPHQL_URL = "https://graphql.anilist.co"
_SEARCH_QUERY = """
query ($search: String, $perPage: Int) {
  Page(page: 1, perPage: $perPage) {
    media(search: $search, type: ANIME, sort: POPULARITY_DESC) {
      id
      title {
        romaji
        native
        english
      }
      episodes
      averageScore
      seasonYear
      format
      status
      coverImage {
        large
        extraLarge
      }
      bannerImage
    }
  }
}
"""


class _AniListResults(BaseModel):
    """托管于 ApiResponseCache 的 AniList 检索缓存。"""

    items: list[dict[str, Any]]


class AniListProvider:
    """AniList GraphQL 动画多语言元数据与海报查询器。"""

    name = "anilist"
    display_name = "AniList"

    def __init__(self, cache: ApiResponseCache[BaseModel] | None = None) -> None:
        """初始化缓存实例。"""
        self._cache = cache if cache is not None else ApiResponseCache[BaseModel]()

    async def search_anime(
        self, query: str, settings: AppSettings | None = None, *, per_page: int = 10
    ) -> list[dict[str, Any]]:
        """按罗马音、英文或日文标题搜索 AniList 动画条目。"""
        keyword = query.strip()
        if not keyword:
            return []
        cfg = settings or AppSettings()
        key = api_cache_key(cfg, "anilist", keyword, per_page)
        cached = self._cache.get("anilist-anime", key)
        if isinstance(cached, _AniListResults):
            return cached.items

        async with asyncio.timeout(8.0), build_http_client(cfg, timeout=8.0) as client:
            response = await client.post(
                _GRAPHQL_URL,
                json={"query": _SEARCH_QUERY, "variables": {"search": keyword, "perPage": per_page}},
                headers={"Accept": "application/json", "Content-Type": "application/json"},
            )
            response.raise_for_status()
            payload = response.json()

        media = (((payload or {}).get("data") or {}).get("Page") or {}).get("media")
        if not isinstance(media, list):
            raise ValueError("AniList GraphQL 响应格式无效")

        items: list[dict[str, Any]] = []
        for row in media:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            titles = row.get("title") or {}
            cover_obj = row.get("coverImage") or {}
            items.append(
                {
                    "id": str(row["id"]),
                    "romaji": titles.get("romaji"),
                    "native": titles.get("native"),
                    "english": titles.get("english"),
                    "title": titles.get("native") or titles.get("romaji") or titles.get("english") or "",
                    "episodes": row.get("episodes"),
                    "score": row.get("averageScore"),
                    "season_year": row.get("seasonYear"),
                    "format": row.get("format"),
                    "status": row.get("status"),
                    "cover_url": cover_obj.get("extraLarge") or cover_obj.get("large"),
                    "banner_url": row.get("bannerImage"),
                }
            )

        self._cache.set("anilist-anime", key, _AniListResults(items=items), ttl_seconds=900)
        return items

    async def get_meta_for_title(
        self, title: str, settings: AppSettings | None = None
    ) -> dict[str, Any] | None:
        """查询最匹配的动画条目以补齐多语别名与封面。"""
        try:
            items = await self.search_anime(title, settings, per_page=3)
            return items[0] if items else None
        except (httpx.HTTPError, ValueError, TimeoutError):
            return None
