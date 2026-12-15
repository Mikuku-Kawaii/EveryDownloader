"""MusicBrainz v2 与 Cover Art Archive 专辑元数据及高清封面补全。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel

from app import __version__
from app.core.cache import ApiResponseCache, api_cache_key
from app.core.models import AppSettings
from app.providers.audio import http_url
from app.providers.base import build_http_client

_MB_BASE = "https://musicbrainz.org/ws/2"
_CAA_BASE = "https://coverartarchive.org/release-group"
_MB_HEADERS = {"User-Agent": f"EveryDownloader/{__version__} (https://github.com/every-downloader)"}
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


class _MusicBrainzResult(BaseModel):
    """托管于 ApiResponseCache 的 MusicBrainz 元数据缓存。"""

    items: list[dict[str, Any]]


class MusicBrainzClient:
    """查询 MusicBrainz 发布组与 Cover Art Archive 官方专辑封面。"""

    def __init__(self, cache: ApiResponseCache[BaseModel] | None = None) -> None:
        """初始化缓存实例。"""
        self._cache = cache if cache is not None else ApiResponseCache[BaseModel]()

    async def search_release_groups(
        self, query: str, settings: AppSettings | None = None, *, limit: int = 5
    ) -> list[dict[str, Any]]:
        """检索专辑发布组元数据（艺人、首版日期、类型、MBID）。"""
        term = query.strip()
        if not term:
            return []
        cfg = settings or AppSettings()
        key = api_cache_key(cfg, "mb-rg", term, limit)
        cached = self._cache.get("musicbrainz-rg", key)
        if isinstance(cached, _MusicBrainzResult):
            return cached.items

        async with build_http_client(cfg, timeout=6.0) as client:
            resp = await client.get(
                f"{_MB_BASE}/release-group/",
                params={"query": term, "fmt": "json", "limit": limit},
                headers=_MB_HEADERS,
            )
            resp.raise_for_status()
            groups = resp.json().get("release-groups")
        if not isinstance(groups, list):
            return []

        results: list[dict[str, Any]] = []
        for row in groups:
            if not isinstance(row, dict) or not _UUID_RE.fullmatch(str(row.get("id") or "")):
                continue
            credits = row.get("artist-credit") or []
            artists = [
                c.get("name") or (c.get("artist") or {}).get("name")
                for c in credits
                if isinstance(c, dict)
            ]
            mbid = str(row["id"])
            results.append({
                "mbid": mbid,
                "title": str(row.get("title") or "").strip(),
                "artist": "、".join(a for a in artists if a),
                "first_release_date": row.get("first-release-date"),
                "primary_type": row.get("primary-type"),
                "cover_url": f"{_CAA_BASE}/{mbid}/front-500",
            })
        self._cache.set("musicbrainz-rg", key, _MusicBrainzResult(items=results), ttl_seconds=1800)
        return results

    async def get_cover_art(self, mbid: str, settings: AppSettings | None = None) -> str | None:
        """从 Cover Art Archive 读取已验证存在的正面高清专辑封面。"""
        if not _UUID_RE.fullmatch(mbid.strip()):
            return None
        cfg = settings or AppSettings()
        try:
            async with build_http_client(cfg, timeout=5.0) as client:
                resp = await client.get(f"{_CAA_BASE}/{quote(mbid, safe='')}", headers=_MB_HEADERS)
                if resp.status_code == 404:
                    return None
                resp.raise_for_status()
                images = resp.json().get("images") or []
                for img in images:
                    if not isinstance(img, dict):
                        continue
                    if img.get("front") or len(images) == 1:
                        thumbs = img.get("thumbnails") if isinstance(img.get("thumbnails"), dict) else {}
                        raw = thumbs.get("500") or thumbs.get("large") or img.get("image")
                        if cover := http_url(_CAA_BASE, raw):
                            return cover
        except (httpx.HTTPError, ValueError):
            pass
        return None
