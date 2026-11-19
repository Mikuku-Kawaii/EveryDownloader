"""Mikan 动画 RSS 搜索。"""

from typing import Any
from urllib.parse import urljoin, urlsplit
from xml.etree.ElementTree import Element, ParseError

import httpx
from defusedxml.common import DefusedXmlException

from app.core.models import (
    AppSettings, EngineType, MediaCategory, MediaDownloadPayload, MediaItem, ProviderHealth, format_bytes,
)
from app.providers.anime.nyaa import (
    _anime_item, _anime_snapshot, _filter_anime, _http_url, _nonnegative_int, _published_at, _rss_items, _text,
)
from app.providers.base import BaseProvider, build_http_client

_SITE = "https://mikanani.me"
_SNAPSHOT = (
    ("dandadan", "[ANi] 胆大党 / Dandadan - 08 [1080P][Baha][WEB-DL][AAC AVC][CHT]", "486 MiB", 912, "fri"),
    ("dungeon-meshi", "[桜都字幕组] 迷宫饭 / Dungeon Meshi [01-24][1080p][简体内嵌]", "11.8 GiB", 318, "thu"),
)


class MikanProvider(BaseProvider):
    """查询 Mikan 关键词或经典 RSS。"""

    name = "mikan"
    display_name = "Mikan"
    supported_categories = [MediaCategory.ANIME]
    preferred_engine = EngineType.ARIA2

    async def search(
        self, query: str, filters: dict[str, Any], page: int, settings: AppSettings
    ) -> tuple[list[MediaItem], ProviderHealth]:
        """请求 Mikan RSS，无法读取时提供离线快照。"""
        query = query.strip()
        try:
            async with build_http_client(settings) as client:
                if query:
                    response = await client.get(f"{_SITE}/RSS/Search", params={"searchstr": query})
                else:
                    response = await client.get(f"{_SITE}/RSS/Classic")
                response.raise_for_status()
            items = [item for node in _rss_items(response.content) if (item := self._parse_item(node))]
        except (httpx.HTTPError, ParseError, DefusedXmlException, ValueError):
            items = _anime_snapshot(self.name, _SNAPSHOT, query, filters, page)
            return items, ProviderHealth(ok=False, count=len(items), message="无法读取 Mikan RSS，已切换至离线快照。请检查网络或代理设置")
        items = _filter_anime(items, filters, page)
        return items, ProviderHealth(ok=True, count=len(items))

    def _parse_item(self, node: Element) -> MediaItem | None:
        """提取 Mikan 种子附件和嵌套的发布时间、体积。"""
        title = _text(node, "title")
        enclosure = node.find("{*}enclosure")
        torrent = node.find("{*}torrent")
        link = _text(node, "link")
        download = enclosure.get("url", "") if enclosure is not None else ""
        if not download and urlsplit(link).path.endswith(".torrent"):
            download = link
        torrent_url = _http_url(urljoin(_SITE, download)) if download else None
        if not title or not torrent_url:
            return None
        size = _nonnegative_int(enclosure.get("length")) if enclosure is not None else None
        published = _text(node, "pubDate")
        if torrent is not None:
            if not size:
                size = _nonnegative_int(_text(torrent, "contentLength")) or size
            published = published or _text(torrent, "pubDate")
        identifier = urlsplit(torrent_url).path.rsplit("/", 1)[-1].removesuffix(".torrent")
        return _anime_item(
            self.name, identifier, title, size_bytes=size, size_text=format_bytes(size) if size is not None else "",
            published_at=_published_at(published), day=_text(node, "dayOfWeek") or _text(node, "day"),
            subtitle_text=_text(node, "description"), payload=MediaDownloadPayload(torrent_url=torrent_url),
        )
