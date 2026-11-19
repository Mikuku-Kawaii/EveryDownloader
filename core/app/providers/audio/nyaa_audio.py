"""Nyaa Audio 的有损和无损专辑 RSS。"""

import asyncio
import re
from collections import OrderedDict
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml.ElementTree import fromstring

from app.core.models import AppSettings, AudioSubtype, EngineType, MediaCategory, MediaItem
from app.providers.base import build_http_client
from . import AlbumProvider, http_url, item_id

_ITUNES = "https://itunes.apple.com/search"
_COVER_TIMEOUT = 2.5
_COVER_CACHE: OrderedDict[str, str | None] = OrderedDict()
_THEMES = ("plum", "slate", "sage", "stone", "sand")


def _album_term(title: str) -> str:
    """去掉发行组、格式和日期标签，保留专辑及艺术家名称。"""
    term = re.sub(r"\[[^\]]*\]|【[^】]*】", " ", title)
    term = re.sub(r"(?<!\d)(?:19|20)\d\d[-./]\d{1,2}[-./]\d{1,2}(?!\d)", " ", term)
    term = re.sub(r"\s+[-–—]\s+", " ", term)
    return " ".join(term.split()).strip(" -–—")


async def _fill_covers(items: list[MediaItem], settings: AppSettings) -> None:
    """在整页预算内并发补全封面，相同关键词复用已有结果。"""
    pending: dict[str, list[MediaItem]] = {}
    for item in [item for item in items if not item.cover_url][:12]:
        term = _album_term(item.title)
        if not term:
            continue
        key = term.casefold()
        if key in _COVER_CACHE:
            _COVER_CACHE.move_to_end(key)
            item.cover_url = _COVER_CACHE[key]
        else:
            pending.setdefault(key, []).append(item)
    if not pending:
        return

    slots = asyncio.Semaphore(4)
    try:
        async with asyncio.timeout(_COVER_TIMEOUT), build_http_client(settings, timeout=_COVER_TIMEOUT) as client:
            async def find_cover(key: str, albums: list[MediaItem]) -> None:
                """读取首张匹配专辑的高清封面，远端异常时保留原条目。"""
                try:
                    async with slots:
                        response = await client.get(_ITUNES, params={
                            "term": _album_term(albums[0].title), "entity": "album", "limit": 1,
                        })
                        rows = response.raise_for_status().json().get("results") or []
                    artwork = rows[0].get("artworkUrl100") if rows else None
                    cover = http_url(_ITUNES, artwork) if isinstance(artwork, str) else None
                    if cover:
                        cover = re.sub(r"/\d+x\d+bb\.[^/?#]+", "/600x600bb.jpg", cover)
                except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValueError, AttributeError, KeyError, TypeError):
                    return
                _COVER_CACHE[key] = cover
                _COVER_CACHE.move_to_end(key)
                if len(_COVER_CACHE) > 512:
                    _COVER_CACHE.popitem(last=False)
                for album in albums:
                    album.cover_url = cover

            await asyncio.gather(*(find_cover(key, albums) for key, albums in pending.items()))
    except (TimeoutError, httpx.InvalidURL, ValueError):
        pass


class NyaaAudioProvider(AlbumProvider):
    name = "nyaa_audio"
    display_name = "Nyaa Audio"
    preferred_engine = EngineType.ARIA2
    sample_title = "星海交响曲"
    sample_formats = ("FLAC", "24bit", "Booklet", "CUE")

    async def fetch_albums(self, query, filters, page, settings: AppSettings) -> list[MediaItem]:
        """解析 RSS 种子、做种数及标题中的音频规格。"""
        quality = str(filters.get("quality") or "").casefold()
        lossy = any(tag in quality for tag in ("有损", "lossy", "mp3", "aac"))
        params = {"page": "rss", "c": "2_2" if lossy else "2_1", "q": query}
        if page > 1:
            params["p"] = str(page)
        async with build_http_client(settings) as client:
            response = await client.get("https://nyaa.si/", params=params)
            response.raise_for_status()
        try:
            root = fromstring(response.content)
        except ParseError as exc:
            raise ValueError("RSS 格式无效") from exc
        if root.find("channel") is None:
            raise ValueError("未找到 RSS 频道")
        items = []
        for entry in root.findall("./channel/item"):
            title = entry.findtext("title") or ""
            link = entry.findtext("link")
            enclosure = entry.find("enclosure")
            if not link and enclosure is not None:
                link = enclosure.get("url")
            info_hash = entry.findtext("{*}infoHash") or ""
            magnet = link if link and link.startswith("magnet:?") else None
            if not magnet and re.fullmatch(r"[0-9a-fA-F]{40}", info_hash):
                magnet = f"magnet:?xt=urn:btih:{info_hash}"
            torrent = http_url("https://nyaa.si/", link)
            if not title or not (magnet or torrent):
                continue
            seeders = entry.findtext("{*}seeders") or ""
            seeders = int(seeders) if seeders.isdecimal() else None
            if (seeders or 0) < (filters.get("min_seeders") or 0):
                continue
            tags = [label for label, pattern in (
                ("FLAC", "flac"), ("24bit", r"24[\s-]*bit"), ("MP3", "mp3"),
                ("Booklet", "booklet"), ("CUE", r"\bcue\b"),
            ) if re.search(pattern, title, re.I)]
            size = entry.findtext("{*}size") or ""
            match = re.fullmatch(r"([\d.]+)\s*([KMGT]i?B|B)", size, re.I)
            size_bytes = None
            if match:
                unit = match[2].upper()
                power = "BKMGT".index(unit[0])
                size_bytes = round(float(match[1]) * (1024 if "I" in unit else 1000) ** power)
            album_id = item_id(self.name, entry.findtext("guid") or magnet or torrent)
            items.append(MediaItem(
                id=album_id,
                provider=self.name, category=MediaCategory.AUDIO,
                subtype=AudioSubtype.OST if re.search(r"\bOST\b|Soundtrack", title, re.I) else self.subtype,
                title=title, preferred_engine=self.preferred_engine, quality_tags=tags,
                cover_theme=_THEMES[int(album_id[-8:], 16) % len(_THEMES)],
                cover_word=(_album_term(title) or "Nyaa Audio").upper()[:14],
                seeders=seeders, size_text=size, size_bytes=size_bytes,
                metadata={"formats": tags}, download_payload={"torrent_url": torrent, "magnet": magnet},
            ))
        await _fill_covers(items, settings)
        return items
