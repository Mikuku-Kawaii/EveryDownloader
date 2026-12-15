"""动漫花园和萌番组的公开 BT 订阅。"""

import base64
import re
from urllib.parse import parse_qs, urlsplit

from app.core.models import AudioSubtype, EngineType, MediaCategory, MediaDownloadPayload, MediaItem, format_bytes
from app.providers.anime.nyaa import _anime_item, _filter_anime, _nonnegative_int, _published_at, _rss_items, _text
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


class AnimeFeedProvider(CatalogProvider):
    preferred_engine = EngineType.ARIA2
    audio_subtypes = (AudioSubtype.ALBUM, AudioSubtype.OST)

    def __init__(self, name, display_name, feed_url, category, cache=None):
        """按发布站及分类注册独立的 RSS 目录。"""
        super().__init__(cache)
        self.name = name
        self.display_name = display_name
        self.feed_url = feed_url
        self.supported_categories = [category]

    async def fetch(self, reader, query, filters, page):
        """优先使用发布站的种子附件，保留本地星期、字幕和画质筛选。"""
        music = self.supported_categories == [MediaCategory.AUDIO]
        search_key = {"dmhy": "keyword", "dmhy_music": "keyword", "acgrip": "term", "tokyotosho": "terms"}.get(self.name)
        params = {search_key: query} if query and search_key else {}
        response = await reader.get(self.feed_url, params)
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
            if not info and (urlsplit(uri).path.lower().endswith(".torrent") or
                             attachment.get("type", "").lower() == "application/x-bittorrent"):
                torrent = http_url(str(response.url), uri)
            if not (info or torrent) or (info or torrent) in seen:
                continue
            seen.add(info or torrent)
            identity = item_id(self.name, info or torrent)
            size = _nonnegative_int(attachment.get("length") or _text(row, "contentLength"))
            payload = MediaDownloadPayload(magnet=uri if info else None, torrent_url=torrent)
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
