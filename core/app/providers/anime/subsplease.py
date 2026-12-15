"""SubsPlease 官方 JSON API 动画新番与排期数据源。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from app.core.models import (
    AppSettings,
    EngineType,
    MediaCategory,
    MediaDownloadPayload,
    MediaItem,
    format_bytes,
)
from app.providers.anime.nyaa import _anime_item, _filter_anime, _nonnegative_int, _published_at
from app.providers.audio import http_url
from app.providers.base import build_http_client
from app.providers.public_catalog import CatalogProvider, CatalogReader
from app.providers.torrent_feeds import bt_hash

_API = "https://subsplease.org/api/"
_BASE = "https://subsplease.org"
_DEFAULT_TZ = "Asia/Shanghai"
_DAY_NAMES = {
    "monday": "mon",
    "tuesday": "tue",
    "wednesday": "wed",
    "thursday": "thu",
    "friday": "fri",
    "saturday": "sat",
    "sunday": "sun",
}


def _magnet_size(magnet: str) -> int | None:
    """从 SubsPlease 磁力链接的 xl 参数读取准确体积。"""
    params = parse_qs(urlsplit(magnet).query)
    raw = params.get("xl", [""])[0]
    return _nonnegative_int(raw)


class SubsPleaseProvider(CatalogProvider):
    """通过 SubsPlease 官方 JSON API 获取英文字幕新番磁力与排期。"""

    name = "subsplease"
    display_name = "SubsPlease"
    supported_categories = [MediaCategory.ANIME]
    preferred_engine = EngineType.ARIA2

    async def fetch(
        self, reader: CatalogReader, query: str, filters: dict[str, Any], page: int
    ) -> list[MediaItem]:
        """空关键词拉取最新连载，有关键词调用官方搜索端点。"""
        params: dict[str, Any] = {"tz": _DEFAULT_TZ}
        if query:
            params.update(f="search", s=query)
        else:
            params.update(f="latest")

        response = await reader.get(_API, params)
        text = response.content.decode("utf-8", errors="replace").strip()
        if not text:
            return []
        payload = response.json()
        if not isinstance(payload, dict):
            return []

        items: list[MediaItem] = []
        for release_key, row in payload.items():
            if not isinstance(row, dict):
                continue
            show = str(row.get("show") or "").strip()
            episode = str(row.get("episode") or "").strip()
            published = _published_at(str(row.get("release_date") or ""))
            cover = http_url(_BASE, row.get("image_url"))
            downloads = row.get("downloads") or []
            if not isinstance(downloads, list):
                continue
            for entry in downloads:
                if not isinstance(entry, dict):
                    continue
                res = str(entry.get("res") or "").strip()
                magnet = str(entry.get("magnet") or "").strip()
                info_hash = bt_hash(magnet)
                if not info_hash:
                    continue
                res_tag = f"{res}p" if res.isdigit() else res
                base_title = release_key or f"{show} - {episode}".strip(" -")
                title = f"[SubsPlease] {base_title} [{res_tag}]" if res_tag else f"[SubsPlease] {base_title}"
                size_bytes = _magnet_size(magnet)
                size_text = format_bytes(size_bytes) if size_bytes else ""
                item = _anime_item(
                    self.name,
                    f"{info_hash}-{res or 'std'}",
                    title,
                    size_bytes=size_bytes,
                    size_text=size_text,
                    published_at=published,
                    subtitle_text="英文",
                    payload=MediaDownloadPayload(magnet=magnet),
                )
                item.cover_url = cover
                item.metadata.info_hash = info_hash
                items.append(item)

        return _filter_anime(items, filters, page)

    async def get_schedule(self, settings: AppSettings | None = None) -> dict[str, list[dict[str, Any]]]:
        """获取 SubsPlease 当季新番周播时间表（Asia/Shanghai）。"""
        cfg = settings or AppSettings()
        async with build_http_client(cfg, timeout=10.0) as client:
            resp = await client.get(_API, params={"f": "schedule", "tz": _DEFAULT_TZ})
            resp.raise_for_status()
            data = resp.json()
        raw_schedule = data.get("schedule") if isinstance(data, dict) else None
        if not isinstance(raw_schedule, dict):
            return {}
        schedule: dict[str, list[dict[str, Any]]] = {}
        for day_name, entries in raw_schedule.items():
            day_code = _DAY_NAMES.get(str(day_name).strip().casefold())
            if not day_code or not isinstance(entries, list):
                continue
            schedule[day_code] = [
                {
                    "title": str(row.get("title") or "").strip(),
                    "page": str(row.get("page") or "").strip(),
                    "time": str(row.get("time") or "").strip(),
                    "cover_url": http_url(_BASE, row.get("image_url")),
                }
                for row in entries
                if isinstance(row, dict) and row.get("title")
            ]
        return schedule
