"""The Pirate Bay 的公开电影搜索接口。"""

from datetime import datetime, timezone
from typing import Any

import httpx

from app.core.models import (
    AppSettings, EngineType, MediaCategory, MediaDownloadPayload, MediaItem, MediaMetadata, ProviderHealth,
    format_bytes,
)
from app.providers.anime.nyaa import _magnet, _matches_pattern, _nonnegative_int, _quality_matches
from app.providers.base import BaseProvider, build_http_client
from app.providers.movie.tmdb import _is_dune_part_two

_PAGE_SIZE = 25
_TRACKERS = (
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.demonii.com:1337/announce",
)
_SNAPSHOT = (
    ("oppenheimer", "Oppenheimer (2023) 2160p BluRay x265 HDR", 23.6, 1180),
    ("interstellar", "Interstellar (2014) 1080p BluRay x265", 8.2, 1040),
    ("blade-runner-2049", "Blade Runner 2049 (2017) 2160p BluRay REMUX HDR", 54.3, 760),
    ("spirited-away", "Spirited Away (2001) 1080p BluRay x265", 5.4, 690),
    ("dune-part-two", "沙丘 2 · Dune: Part Two (2024) 2160p WEB-DL Dolby Vision Atmos", 18.9, 890),
)


def _quality_tags(title: str) -> list[str]:
    """识别电影发行版的分辨率、来源和视听规格。"""
    tags = []
    for resolution, pattern in (("4K", r"2160p|4k"), ("1080P", r"1080p"), ("720P", r"720p")):
        if _matches_pattern(pattern, title):
            tags.append(resolution)
            break
    for label, pattern in (
        ("REMUX", r"remux"), ("WEB-DL", r"web[. _-]?dl"), ("BluRay", r"blu[. _-]?ray|bdrip"),
    ):
        if _matches_pattern(pattern, title):
            if tags:
                tags[0] += f" {label}"
            else:
                tags.append(label)
            break
    for label, pattern in (
        ("x265", r"[hx][. _-]?265|hevc"), ("10bit", r"10[. _-]?bit"),
        ("Dolby Vision", r"dolby[. _-]?vision|dv|dovi"), ("HDR", r"hdr(?:10\+?)?"), ("Atmos", r"atmos"),
    ):
        if _matches_pattern(pattern, title):
            tags.append(label)
    return tags


class TpbProvider(BaseProvider):
    """通过 apibay JSON 接口查询电影种子。"""

    name = "tpb"
    display_name = "The Pirate Bay"
    supported_categories = [MediaCategory.MOVIE]
    preferred_engine = EngineType.ARIA2

    async def search(
        self, query: str, filters: dict[str, Any], page: int, settings: AppSettings
    ) -> tuple[list[MediaItem], ProviderHealth]:
        """按片名搜索或读取热门高清电影榜，接口不可用时提供离线快照。"""
        query = query.strip()
        message = None
        try:
            async with build_http_client(settings) as client:
                if query:
                    response = await client.get("https://apibay.org/q.php", params={"q": query, "cat": "200"})
                else:
                    response = await client.get("https://apibay.org/precompiled/data_top100_207.json")
                response.raise_for_status()
            data = response.json()
            if not isinstance(data, list):
                raise ValueError("响应缺少电影结果列表")
            items = [item for row in data if isinstance(row, dict) and (item := self._parse_item(row))]
        except (httpx.HTTPError, ValueError):
            items = self._snapshot(query)
            message = "无法读取 The Pirate Bay，已切换至离线快照。请检查网络或代理设置"

        quality = filters.get("quality") or ""
        minimum = _nonnegative_int(filters.get("min_seeders")) or 0
        items = [
            item for item in items
            if _quality_matches(item, quality) and (item.seeders or 0) >= minimum
        ]
        start = (page - 1) * _PAGE_SIZE
        items = items[start:start + _PAGE_SIZE]
        return items, ProviderHealth(ok=message is None, count=len(items), message=message)

    def _parse_item(self, row: dict[str, Any]) -> MediaItem | None:
        """读取种子信息并跳过接口的无结果占位条目。"""
        title = str(row.get("name") or "").strip()
        magnet = _magnet(str(row.get("info_hash") or "").strip(), title, _TRACKERS)
        if not title or magnet is None or str(row.get("id")) == "0":
            return None
        size = _nonnegative_int(row.get("size"))
        added = _nonnegative_int(row.get("added"))
        try:
            published_at = datetime.fromtimestamp(added, timezone.utc) if added else None
        except (ValueError, OverflowError, OSError):
            published_at = None
        return MediaItem(
            id=f"{self.name}-{row.get('id') or row['info_hash']}", provider=self.name,
            category=MediaCategory.MOVIE, title=title, seeders=_nonnegative_int(row.get("seeders")),
            size_bytes=size, size_text=format_bytes(size) if size is not None else "",
            quality_tags=_quality_tags(title), published_at=published_at, preferred_engine=self.preferred_engine,
            download_payload=MediaDownloadPayload(magnet=magnet),
        )

    def _snapshot(self, query: str) -> list[MediaItem]:
        """返回热门电影快照，可按不区分大小写的片名子串筛选。"""
        query = "dune: part two" if _is_dune_part_two(query) else query.casefold()
        return [
            MediaItem(
                id=f"{self.name}-offline-{key}", provider=self.name, category=MediaCategory.MOVIE,
                title=title, seeders=seeders, size_bytes=round(size * 1024**3), size_text=f"{size:g} GiB",
                quality_tags=_quality_tags(title), preferred_engine=self.preferred_engine,
                metadata=MediaMetadata(is_fallback=True),
            )
            for key, title, size, seeders in _SNAPSHOT
            if query in title.casefold()
        ]
