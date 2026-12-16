"""Bandcamp 官方 Discover JSON 发现流（/search 已启用 JS 验证，标注仅 Discover）。"""

import asyncio
import re
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel

from app.core.cache import ApiResponseCache, api_cache_key
from app.core.models import AppSettings, AudioSubtype, EngineType, MediaCategory, MediaItem, ProviderHealth
from app.providers.base import build_http_client
from app.providers.runtime import build_health
from . import AlbumProvider, failure_message, http_url, item_id

_COVER_THEMES = ("plum", "slate", "sage", "stone", "sand")
_DISCOVER_API = "https://bandcamp.com/api/discover/1/discover_web"
_GENRE_TAGS = {
    "acg": ["soundtrack", "anime"],
    "ost": ["soundtrack"],
    "电子": ["electronic"],
    "流行": ["pop"],
    "独立": ["indie"],
    "古典": ["classical"],
    "爵士": ["jazz"],
}


def _discover_tags(query: str, filters: dict) -> list[str]:
    """根据用户搜索词、OST 子频道或风格筛选映射 Bandcamp Discover 标签。"""
    if filters.get("subtype") == AudioSubtype.OST:
        return ["soundtrack"]
    genre = str(filters.get("genre") or "").strip().casefold()
    for key, tags in _GENRE_TAGS.items():
        if key in genre:
            return tags
    q = query.strip().casefold()
    if q and re.fullmatch(r"[a-z0-9-]+", q):
        return [q]
    return ["electronic"]


class _DiscoverPage(BaseModel):
    results: list[dict]
    cursor: str | None


class BandcampProvider(AlbumProvider):
    """Bandcamp 专辑发现源（仅 Discover API 浏览与标签检索，下载经由 yt-dlp）。"""

    name = "bandcamp"
    display_name = "Bandcamp"
    preferred_engine = EngineType.YTDLP
    sample_title = "夜行电子乐精选"

    def __init__(self, cache=None):
        """按网络设置、筛选标签和上游游标复用 Discover 分页。"""
        self.cache = cache if cache is not None else ApiResponseCache()

    async def search(
        self, query: str, filters: dict[str, Any], page: int, settings: AppSettings
    ) -> tuple[list[MediaItem], ProviderHealth]:
        """覆盖默认搜索状态，显式标注仅 Discover 模式与非匹配降级提示。"""
        if filters.get("subtype") == AudioSubtype.ASMR:
            return [], build_health(ok=True, count=0, status="healthy")
        try:
            items = await self.fetch_albums(query.strip(), filters, page, settings)
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, TimeoutError) as exc:
            sample = MediaItem(
                id=f"{self.name}-sample", provider=self.name, category=MediaCategory.AUDIO,
                subtype=self.subtype, title=f"{self.sample_title}（离线示例）",
                subtitle=self.display_name, preferred_engine=self.preferred_engine,
                quality_tags=list(self.sample_formats),
                metadata={"formats": list(self.sample_formats), "access_mode": "discover_only"},
            )
            items = [sample] if page == 1 and query.strip().casefold() in self.sample_title.casefold() else []
            return items, build_health(
                ok=False, count=len(items), status="offline", is_fallback=True, message=failure_message(exc),
            )
        clean_query = query.strip()
        if not clean_query:
            return items, build_health(ok=True, count=len(items), status="healthy")
        return items, build_health(
            ok=True,
            count=len(items),
            status="degraded",
            message="Bandcamp 仅支持 Discover 风格流浏览；特定专辑可复制链接到链接解析台下载",
        )

    async def fetch_albums(self, query, filters, page, settings: AppSettings) -> list[MediaItem]:
        """直接使用官方 Discover POST API，避免 /search 触发 JS 验证页。"""
        async with build_http_client(settings) as client:
            return await self._fetch_discover(client, query, filters, page, settings)

    def _parse_search_html(self, soup, base_url: str) -> list[MediaItem]:
        """保留静态页面解析辅助逻辑。"""
        items: list[MediaItem] = []
        for row in soup.select(".searchresult"):
            link = row.select_one(".heading a[href]")
            if not link:
                continue
            url = http_url(base_url, link.get("href"))
            if not url or "/album/" not in urlsplit(url).path:
                continue
            url = urlsplit(url)._replace(query="", fragment="").geturl()
            by = row.select_one(".subhead")
            artist = by.get_text(" ", strip=True).removeprefix("by ").strip() if by else None
            image = row.select_one("img")
            artwork = (image.get("src") or image.get("data-src") or image.get("data-original")) if image else None
            album_id = item_id(self.name, url)
            title = link.get_text(" ", strip=True)
            items.append(MediaItem(
                id=album_id, provider=self.name, category=MediaCategory.AUDIO,
                subtype=self.subtype, title=title, subtitle=artist or "",
                cover_url=http_url(url, artwork), cover_word=(artist or title or "Bandcamp").upper()[:14],
                cover_theme=_COVER_THEMES[int(album_id[-8:], 16) % len(_COVER_THEMES)],
                preferred_engine=self.preferred_engine,
                metadata={"artist": artist, "access_mode": "discover_only"}, download_payload={"url": url},
            ))
        return items

    async def _fetch_discover(
        self, client: httpx.AsyncClient, query: str, filters: dict, page: int, settings: AppSettings
    ) -> list[MediaItem]:
        """通过 Bandcamp 官方 Discover POST API 获取带高清封面的真实专辑。"""
        tags = _discover_tags(query, filters)
        payload = {
            "category_id": 0,
            "tag_norm_names": tags,
            "geoname_id": 0,
            "slice": "top",
            "time_facet_id": None,
            "cursor": "*",
            "size": 18,
            "include_result_types": ["a"],
        }
        cursor = "*"
        visited = set()
        async with asyncio.timeout(12):
            for number in range(1, page + 1):
                if not cursor or cursor in visited:
                    return []
                visited.add(cursor)
                key = api_cache_key(settings, *tags, cursor)
                batch = None if filters.get("refresh") and number == page else self.cache.get("bandcamp-discover", key)
                if not isinstance(batch, _DiscoverPage):
                    async def fetch(cursor=cursor):
                        """按上一页提供的游标请求这一页，保留下一页位置。"""
                        response = await client.post(_DISCOVER_API, json={**payload, "cursor": cursor})
                        data = response.raise_for_status().json()
                        return _DiscoverPage(results=data["results"], cursor=data.get("cursor")), 300

                    batch = await asyncio.shield(self.cache.refresh("bandcamp-discover", key, fetch))
                cursor = batch.cursor
        results = batch.results
        items: list[MediaItem] = []
        q_lower = query.strip().casefold()
        for row in results:
            if not isinstance(row, dict):
                continue
            raw_url = row.get("itemUrl") or row.get("item_url")
            title = str(row.get("title") or "").strip()
            artist = str(row.get("albumArtist") or row.get("bandName") or "").strip() or None
            if not raw_url or not title:
                continue
            url = urlsplit(str(raw_url))._replace(query="", fragment="").geturl()
            img = row.get("primaryImage") if isinstance(row.get("primaryImage"), dict) else {}
            image_id = img.get("imageId")
            cover_url = f"https://f4.bcbits.com/img/a{image_id}_16.jpg" if image_id else None
            album_id = item_id(self.name, url)
            genre = str(row.get("bandGenre") or "").strip()
            quality_tags = ["Discover", "FLAC / MP3"] + ([genre] if genre else [])
            items.append(MediaItem(
                id=album_id,
                provider=self.name,
                category=MediaCategory.AUDIO,
                subtype=AudioSubtype.OST if filters.get("subtype") == AudioSubtype.OST else self.subtype,
                title=title,
                subtitle=artist or genre or "Bandcamp Discover",
                cover_url=cover_url,
                cover_word=(artist or title or "Bandcamp").upper()[:14],
                cover_theme=_COVER_THEMES[int(album_id[-8:], 16) % len(_COVER_THEMES)],
                quality_tags=quality_tags,
                preferred_engine=self.preferred_engine,
                metadata={"artist": artist, "formats": ["FLAC", "MP3"], "access_mode": "discover_only"},
                download_payload={"url": url},
            ))
        if q_lower and q_lower not in tags:
            matched = [it for it in items if q_lower in f"{it.title} {it.subtitle}".casefold()]
            return matched
        return items
