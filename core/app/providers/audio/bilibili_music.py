"""Bilibili 音乐区直连发现与检索（tids=3 音乐区搜索 / rid=3 音乐区榜单）。"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from app.core.models import AudioSubtype, EngineType, MediaCategory, MediaItem
from app.providers.audio import SourceUnavailable, item_id
from app.providers.audio.nyaa_audio import _SOUNDTRACK
from app.providers.public_catalog import CatalogProvider, audio_matches, page_items
from app.providers.streaming.discover import (
    _BILI_SEARCH,
    _BILI_UA,
    _bili_buvid3,
    _clean_bili_title,
    _https_cover,
    _parse_bili_duration,
)

_BILI_MUSIC_RANKING = "https://api.bilibili.com/x/web-interface/ranking/v2"
_LOSSLESS_FILTER_RE = re.compile(r"hi[- ]?res|24[\s-]*bit|无损|flac", re.I)
_LOSSLESS_TITLE_RE = re.compile(r"flac|无损|hi[- ]?res|hires", re.I)


class BilibiliMusicProvider(CatalogProvider):
    """B 站音乐区检索与热门榜单，支持 BBDown / yt-dlp 直接提取音轨下载。"""

    name = "bilibili_music"
    display_name = "B站音乐"
    supported_categories = [MediaCategory.AUDIO]
    audio_subtypes = (AudioSubtype.ALBUM, AudioSubtype.SINGLE, AudioSubtype.OST)
    preferred_engine = EngineType.BBDOWN

    async def fetch(self, reader, query, filters, page):
        """有关键词时按音乐分区检索（tids=3），无关键词时读取音乐区排行榜。"""
        if filters.get("min_seeders"):
            return []
        headers = {"User-Agent": _BILI_UA, "Referer": "https://www.bilibili.com/"}
        if buvid3 := await _bili_buvid3(reader.client, reader.settings, self.cache):
            headers["Cookie"] = f"buvid3={buvid3}"

        if query:
            resp = await reader.get(
                _BILI_SEARCH,
                {"search_type": "video", "tids": 3, "keyword": query, "page": page},
                headers=headers,
            )
            payload = resp.json() or {}
            if payload.get("code") not in (0, None):
                raise SourceUnavailable(str(payload.get("message") or f"B站音乐搜索返回异常 ({payload.get('code')})"))
            rows = ((payload.get("data") or {}).get("result")) or []
        else:
            resp = await reader.get(
                _BILI_MUSIC_RANKING,
                {"rid": 3, "type": "all"},
                headers=headers,
            )
            payload = resp.json() or {}
            if payload.get("code") not in (0, None):
                raise SourceUnavailable(str(payload.get("message") or f"B站音乐榜单返回异常 ({payload.get('code')})"))
            rows = page_items(((payload.get("data") or {}).get("list")) or [], page, 20)

        quality = str(filters.get("quality") or "").strip()
        require_lossless = bool(quality and _LOSSLESS_FILTER_RE.search(quality))
        genre = filters.get("genre")
        genre_filters = {"genre": genre} if genre else {}
        requested_subtype = filters.get("subtype")

        items: list[MediaItem] = []
        seen_bvid: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            bvid = str(row.get("bvid") or "").strip()
            title = _clean_bili_title(row.get("title"))
            if not bvid or not title or bvid in seen_bvid:
                continue
            seen_bvid.add(bvid)
            author = str(row.get("author") or (row.get("owner") or {}).get("name") or "").strip() or None
            if require_lossless and not _LOSSLESS_TITLE_RE.search(title):
                continue
            if genre_filters and not audio_matches(genre_filters, f"{title} {author or ''}"):
                continue
            dur = _parse_bili_duration(row.get("duration"))
            pub_ts = row.get("pubdate")
            published = (
                datetime.fromtimestamp(pub_ts, UTC)
                if isinstance(pub_ts, (int, float)) and pub_ts > 0
                else None
            )
            url = f"https://www.bilibili.com/video/{bvid}"
            is_ost = bool(_SOUNDTRACK.search(title)) or requested_subtype == AudioSubtype.OST
            items.append(
                MediaItem(
                    id=item_id(self.name, bvid),
                    provider=self.name,
                    category=MediaCategory.AUDIO,
                    subtype=AudioSubtype.OST if is_ost else AudioSubtype.SINGLE,
                    title=title,
                    subtitle=author or self.display_name,
                    cover_url=_https_cover(row.get("pic")),
                    cover_word=bvid[:12],
                    cover_theme="plum",
                    published_at=published,
                    quality_tags=["B站音乐", "音频提取"],
                    preferred_engine=self.preferred_engine,
                    metadata={
                        "artist": author,
                        "duration_text": dur,
                        "source_url": url,
                        "access_mode": "download",
                        "formats": ["M4A / FLAC"],
                    },
                    download_payload={"url": url},
                )
            )
        return items
