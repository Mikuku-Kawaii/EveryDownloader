"""动漫花园、萌番组、AcgnX、爱恋/漫猫等公开 BT RSS 订阅。"""

import base64
import re
from collections.abc import Sequence
from urllib.parse import parse_qs, urlsplit

import httpx

from app.core.models import AudioSubtype, EngineType, MediaCategory, MediaDownloadPayload, MediaItem, format_bytes
from app.providers.anime.nyaa import (
    _anime_item,
    _filter_anime,
    _magnet,
    _nonnegative_int,
    _published_at,
    _rss_items,
    _text,
)
from app.providers.audio import http_url, item_id
from app.providers.public_catalog import CatalogProvider, audio_matches, page_items


def bt_hash(magnet: str | None) -> str | None:
    """统一十六进制和 Base32 信息哈希，忽略磁链中的标题及 tracker 差异。"""
    if not magnet or not magnet.lower().startswith("magnet:?"):
        return None
    for xt in parse_qs(magnet.partition("?")[2]).get("xt", []):
        prefix, _, value = xt.rpartition(":")
        if prefix.lower() != "urn:btih":
            continue
        if re.fullmatch(r"[a-z2-7]{32}", value, re.I):
            value = base64.b32decode(value.upper()).hex()
        if re.fullmatch(r"[0-9a-f]{40}", value, re.I) and value != "0" * 40:
            return value.lower()
    return None


def _hash_from_attachment_url(url: str) -> str | None:
    """从 MioBT 等种子附件链接的 hash 参数提取规范 40 位 InfoHash。"""
    raw_hash = parse_qs(urlsplit(url).query).get("hash", [""])[0].strip()
    if re.fullmatch(r"[0-9a-f]{40}", raw_hash, re.I) and raw_hash != "0" * 40:
        return raw_hash.lower()
    return None


class AnimeFeedProvider(CatalogProvider):
    preferred_engine = EngineType.ARIA2
    audio_subtypes = (AudioSubtype.ALBUM, AudioSubtype.OST)

    def __init__(self, name, display_name, feed_url: str | Sequence[str], category, cache=None):
        """按发布站及分类注册独立的 RSS 目录，支持多镜像容灾回退。"""
        super().__init__(cache)
        self.name = name
        self.display_name = display_name
        urls = (feed_url,) if isinstance(feed_url, str) else tuple(feed_url)
        self.feed_urls: tuple[str, ...] = urls
        self.feed_url: str = urls[0]
        self.supported_categories = [category]

    async def _fetch_feed(self, reader, params: dict) -> httpx.Response:
        """按顺序尝试主站和备镜 RSS 地址，保留最后一个有效异常。"""
        last_exc: Exception | None = None
        for index, url in enumerate(self.feed_urls):
            try:
                return await reader.get(url, params)
            except (httpx.HTTPError, ValueError) as exc:
                last_exc = exc
                if index + 1 == len(self.feed_urls):
                    raise
        assert last_exc is not None
        raise last_exc

    async def fetch(self, reader, query, filters, page):
        """优先使用发布站的种子附件，保留本地星期、字幕和画质筛选。"""
        music = self.supported_categories == [MediaCategory.AUDIO]
        search_key = {
            "dmhy": "keyword",
            "dmhy_music": "keyword",
            "acgrip": "term",
            "tokyotosho": "terms",
        }.get(self.name)
        params = {search_key: query} if query and search_key else {}
        response = await self._fetch_feed(reader, params)
        items = []
        seen = set()
        for row in _rss_items(response.content):
            title = _text(row, "title")
            if not title or (query and not params and not all(w in title.casefold() for w in query.casefold().split())):
                continue
            enclosure = row.find("{*}enclosure")
            attachment = enclosure.attrib if enclosure is not None else {}
            uri = attachment.get("url", "").strip() or _text(row, "link")
            info = bt_hash(uri)
            torrent = None
            magnet = uri if info else None
            if not info and (
                urlsplit(uri).path.lower().endswith(".torrent")
                or attachment.get("type", "").lower() == "application/x-bittorrent"
            ):
                torrent = http_url(str(response.url), uri)
                if torrent and (parsed_hash := _hash_from_attachment_url(torrent)):
                    info = parsed_hash
                    magnet = _magnet(parsed_hash, title)
            dedup_key = info or torrent
            if not dedup_key or dedup_key in seen:
                continue
            seen.add(dedup_key)
            identity = item_id(self.name, dedup_key)
            size = _nonnegative_int(attachment.get("length") or _text(row, "contentLength"))
            if size is not None and size <= 1024:
                # 部分 RSS 源（如动漫花园）缺省填 length="1"，不应误显示为 1 B
                size = None
            payload = MediaDownloadPayload(magnet=magnet, torrent_url=torrent)
            date = _published_at(_text(row, "pubDate"))
            if music:
                formats = [tag for tag in ("FLAC", "MP3", "WAV", "AAC", "APE") if tag in title.upper()]
                if not audio_matches(filters, title, game_music=True):
                    continue
                ost = bool(re.search(r"OST|soundtrack|原[声聲]|サントラ|サウンドトラック", title, re.I))
                if filters.get("subtype") == AudioSubtype.OST and not ost:
                    continue
                items.append(MediaItem(
                    id=identity, provider=self.name, category=MediaCategory.AUDIO,
                    subtype=AudioSubtype.OST if ost else AudioSubtype.ALBUM,
                    title=title, subtitle=self.display_name, size_bytes=size, size_text=format_bytes(size) if size else "",
                    published_at=date, quality_tags=formats, metadata={"formats": formats, "info_hash": info},
                    preferred_engine=self.preferred_engine, download_payload=payload,
                ))
            else:
                items.append(_anime_item(self.name, identity.removeprefix(self.name + "-"), title,
                                         size_bytes=size, size_text=format_bytes(size) if size else "",
                                         published_at=date, payload=payload))
        return page_items(items, page) if music else _filter_anime(items, filters, page)
