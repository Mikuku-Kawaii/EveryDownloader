"""2026 已验证新增音频数据源：LibriVox、Deezer、Openverse CC、Hearthis.at、Knaben FLAC。"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from urllib.parse import quote, urlsplit

from app.config import sanitize_filename
from app.core.models import AudioSubtype, EngineType, MediaCategory, MediaItem, format_bytes
from app.providers.anime.nyaa import _magnet, _nonnegative_int, _published_at, _rss_size
from app.providers.audio import duration_text, http_url, item_id
from app.providers.movie.catalogs import knaben_search
from app.providers.movie.tpb import _TRACKERS
from app.providers.public_catalog import CatalogProvider, CatalogReader, audio_matches, page_items
from app.providers.torrent_feeds import bt_hash

_COVER_THEMES = ("plum", "slate", "sage", "stone", "sand")


class LibriVoxProvider(CatalogProvider):
    """LibriVox 公版有声书：支持整本 ZIP 直下与分章 RSS 元数据。"""

    name = "librivox"
    display_name = "LibriVox 有声书"
    supported_categories = [MediaCategory.AUDIO]
    audio_subtypes = (AudioSubtype.ASMR,)
    preferred_engine = EngineType.HTTP_TREE

    async def fetch(self, reader: CatalogReader, query: str, filters: dict, page: int) -> list[MediaItem]:
        """按书名搜索或获取公版有声书，返回 ZIP 下载直链。"""
        params: dict[str, object] = {"format": "json", "limit": 12, "offset": (page - 1) * 12}
        if query:
            params["title"] = f"^{query}"
        resp = await reader.get("https://librivox.org/api/feed/audiobooks", params)
        books = resp.json().get("books")
        if not isinstance(books, list):
            return []

        items: list[MediaItem] = []
        for book in books:
            if not isinstance(book, dict):
                continue
            bid = str(book.get("id") or "").strip()
            title = str(book.get("title") or "").strip()
            zip_url = http_url("https://librivox.org/", book.get("url_zip_file"))
            if not bid or not title or not zip_url:
                continue
            authors = book.get("authors") or []
            author_name = "、".join(
                " ".join(filter(None, (a.get("first_name"), a.get("last_name")))).strip()
                for a in authors
                if isinstance(a, dict)
            )
            lang = str(book.get("language") or "").strip()
            total_time = str(book.get("totaltime") or "").strip() or None
            rss_url = http_url("https://librivox.org/", book.get("url_rss"))
            ia_url = str(book.get("url_iarchive") or "")
            ia_match = re.search(r"/details/([^/?#]+)", ia_url) or re.search(r"/download/([^/?#]+)/", zip_url)
            cover_url = f"https://archive.org/services/img/{ia_match[1]}" if ia_match else None
            subtitle = " · ".join(filter(None, (author_name or "LibriVox", lang, total_time)))
            items.append(MediaItem(
                id=item_id(self.name, bid),
                provider=self.name,
                category=MediaCategory.AUDIO,
                subtype=AudioSubtype.ASMR,
                title=title,
                subtitle=subtitle,
                cover_url=cover_url,
                cover_word=title[:14],
                cover_theme=_COVER_THEMES[int(bid) % len(_COVER_THEMES)] if bid.isdigit() else "sand",
                quality_tags=["ZIP", "MP3"] + ([lang] if lang else []),
                preferred_engine=self.preferred_engine,
                metadata={
                    "artist": author_name or None,
                    "language": lang or None,
                    "duration_text": total_time,
                    "formats": ["MP3", "ZIP"],
                    "source_url": book.get("url_librivox") or rss_url,
                    "rss_url": rss_url,
                    "access_mode": "download",
                },
                download_payload={"url": zip_url, "filename": sanitize_filename(title) + ".zip"},
            ))
        return items


class DeezerProvider(CatalogProvider):
    """Deezer Public API：全球专辑与榜单发现（30s 试听/浏览参考）。"""

    name = "deezer"
    display_name = "Deezer"
    supported_categories = [MediaCategory.AUDIO]
    audio_subtypes = (AudioSubtype.ALBUM, AudioSubtype.SINGLE)
    preferred_engine = EngineType.HTTP_TREE

    async def fetch(self, reader: CatalogReader, query: str, filters: dict, page: int) -> list[MediaItem]:
        """查询 Deezer 公开专辑搜索或榜单，提供高清封面与曲库元数据。"""
        if filters.get("direct_only"):
            return []
        url = "https://api.deezer.com/search/album" if query else "https://api.deezer.com/chart/0/albums"
        params = {"q": query, "index": (page - 1) * 20, "limit": 20} if query else {"index": (page - 1) * 20, "limit": 20}
        resp = await reader.get(url, params)
        rows = resp.json().get("data")
        if not isinstance(rows, list):
            return []

        items: list[MediaItem] = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            title = str(row.get("title") or "").strip()
            artist_obj = row.get("artist") if isinstance(row.get("artist"), dict) else {}
            artist = str(artist_obj.get("name") or "").strip() or None
            link = http_url("https://www.deezer.com/", row.get("link"))
            if not title or not link:
                continue
            if not audio_matches(filters, f"{title} {artist or ''}"):
                continue
            cover = http_url("https://cdn-images.dzcdn.net/", row.get("cover_xl") or row.get("cover_big") or row.get("cover_medium"))
            aid = str(row["id"])
            nb_tracks = row.get("nb_tracks")
            sub = " · ".join(filter(None, (artist, f"{nb_tracks} 首" if nb_tracks else None)))
            items.append(MediaItem(
                id=item_id(self.name, aid),
                provider=self.name,
                category=MediaCategory.AUDIO,
                subtype=AudioSubtype.ALBUM,
                title=title,
                subtitle=sub or self.display_name,
                cover_url=cover,
                cover_word=(artist or title)[:14],
                cover_theme=_COVER_THEMES[int(aid) % len(_COVER_THEMES)] if aid.isdigit() else "slate",
                quality_tags=["Deezer", "Discover"],
                preferred_engine=self.preferred_engine,
                metadata={"artist": artist, "source_url": link, "access_mode": "preview"},
                download_payload={},
            ))
        return items


class OpenverseAudioProvider(CatalogProvider):
    """Openverse Public Audio API：CC 授权免版税音频与音效直下。"""

    name = "openverse_audio"
    display_name = "Openverse CC Audio"
    supported_categories = [MediaCategory.AUDIO]
    audio_subtypes = (AudioSubtype.ALBUM, AudioSubtype.SINGLE)
    preferred_engine = EngineType.HTTP_TREE

    async def fetch(self, reader: CatalogReader, query: str, filters: dict, page: int) -> list[MediaItem]:
        """搜索 Openverse 公开 CC 音频并返回真实音频文件直链。"""
        resp = await reader.get(
            "https://api.openverse.org/v1/audio/",
            {"q": query or "ambient", "page_size": 20, "page": page},
        )
        rows = resp.json().get("results")
        if not isinstance(rows, list):
            return []

        items: list[MediaItem] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            uid = str(row.get("id") or "").strip()
            title = str(row.get("title") or "").strip()
            audio_url = http_url("https://api.openverse.org/", row.get("url"))
            if not uid or not title or not audio_url:
                continue
            creator = str(row.get("creator") or "").strip() or None
            ext = str(row.get("filetype") or PurePosixPath(urlsplit(audio_url).path).suffix.lstrip(".") or "mp3").lower()
            if not audio_matches(filters, f"{title} {creator or ''} {ext}"):
                continue
            dur_ms = row.get("duration")
            dur = duration_text(dur_ms / 1000) if isinstance(dur_ms, (int, float)) and dur_ms > 0 else None
            lic = str(row.get("license") or "CC").upper()
            cover = http_url("https://api.openverse.org/", row.get("thumbnail"))
            items.append(MediaItem(
                id=item_id(self.name, uid),
                provider=self.name,
                category=MediaCategory.AUDIO,
                subtype=AudioSubtype.SINGLE,
                title=title,
                subtitle=" · ".join(filter(None, (creator, f"CC-{lic}", dur))),
                cover_url=cover,
                cover_word=(creator or title)[:14],
                cover_theme=_COVER_THEMES[hash(uid) % len(_COVER_THEMES)],
                quality_tags=[ext.upper(), f"CC-{lic}"],
                preferred_engine=self.preferred_engine,
                metadata={
                    "artist": creator,
                    "duration_text": dur,
                    "formats": [ext.upper()],
                    "source_url": row.get("foreign_landing_url"),
                    "access_mode": "download",
                },
                download_payload={"url": audio_url, "filename": f"{sanitize_filename(title)}.{ext}"},
            ))
        return items


class HearthisProvider(CatalogProvider):
    """Hearthis.at Public API：独立电子/氛围音乐开放下载音轨。"""

    name = "hearthis"
    display_name = "Hearthis.at"
    supported_categories = [MediaCategory.AUDIO]
    audio_subtypes = (AudioSubtype.ALBUM, AudioSubtype.SINGLE)
    preferred_engine = EngineType.HTTP_TREE

    async def fetch(self, reader: CatalogReader, query: str, filters: dict, page: int) -> list[MediaItem]:
        """筛选 downloadable == 1 的音轨，返回真实下载直链。"""
        if query:
            resp = await reader.get(
                "https://api-v2.hearthis.at/search/",
                {"t": query, "count": 15, "page": page},
            )
        else:
            resp = await reader.get(
                "https://api-v2.hearthis.at/feed/",
                {"type": "popular", "count": 15, "page": page},
            )
        rows = resp.json()
        if not isinstance(rows, list):
            return []

        items: list[MediaItem] = []
        for row in rows:
            if not isinstance(row, dict) or str(row.get("downloadable")) != "1":
                continue
            tid = str(row.get("id") or "").strip()
            title = str(row.get("title") or "").strip()
            dl_url = http_url("https://hearthis.at/", row.get("download_url"))
            if not tid or not title or not dl_url:
                continue
            user = row.get("user") if isinstance(row.get("user"), dict) else {}
            artist = str(user.get("username") or "").strip() or None
            genre = str(row.get("genre") or "").strip()
            if not audio_matches(filters, f"{title} {artist or ''} {genre} {row.get('tags') or ''}"):
                continue
            dur = duration_text(_nonnegative_int(row.get("duration")))
            cover = http_url("https://hearthis.at/", row.get("artwork_url") or row.get("thumb"))
            ext = PurePosixPath(urlsplit(dl_url).path).suffix.lstrip(".").lower() or "mp3"
            items.append(MediaItem(
                id=item_id(self.name, tid),
                provider=self.name,
                category=MediaCategory.AUDIO,
                subtype=AudioSubtype.SINGLE,
                title=title,
                subtitle=" · ".join(filter(None, (artist, genre, dur))),
                cover_url=cover,
                cover_word=(artist or title)[:14],
                cover_theme=_COVER_THEMES[int(tid) % len(_COVER_THEMES)] if tid.isdigit() else "plum",
                quality_tags=[ext.upper()] + ([genre] if genre else []),
                preferred_engine=self.preferred_engine,
                metadata={
                    "artist": artist,
                    "duration_text": dur,
                    "formats": [ext.upper()],
                    "source_url": row.get("permalink_url"),
                    "access_mode": "download",
                },
                download_payload={"url": dl_url, "filename": f"{sanitize_filename(title)}.{ext}"},
            ))
        return items


class KnabenAudioProvider(CatalogProvider):
    """Knaben API 音乐无损分类（cat=1000000），补足欧美 FLAC 无损专辑种子。"""

    name = "knaben_audio"
    display_name = "Knaben FLAC"
    supported_categories = [MediaCategory.AUDIO]
    audio_subtypes = (AudioSubtype.ALBUM,)
    preferred_engine = EngineType.ARIA2

    async def fetch(self, reader: CatalogReader, query: str, filters: dict, page: int) -> list[MediaItem]:
        """按做种数检索欧美 FLAC 无损专辑种子，强制开启成人内容与安全过滤。"""
        hits = await knaben_search(reader, [1000000], query, page)
        items: list[MediaItem] = []
        for row in hits:
            title = str(row.get("title") or "").strip()
            magnet = row.get("magnetUrl") or ""
            info = bt_hash(magnet) or str(row.get("hash") or "").strip()
            if not title or not info:
                continue
            final_magnet = magnet if bt_hash(magnet) else _magnet(info, title, _TRACKERS)
            if not final_magnet:
                continue
            if not audio_matches(filters, title):
                continue
            seeders = _nonnegative_int(row.get("seeders"))
            if (seeders or 0) < (filters.get("min_seeders") or 0):
                continue
            size = _nonnegative_int(row.get("bytes"))
            formats = [tag for tag in ("FLAC", "24bit", "MP3", "WAV", "ALAC") if re.search(tag, title, re.I)]
            if not formats and "FLAC" in title.upper():
                formats = ["FLAC"]
            items.append(MediaItem(
                id=item_id(self.name, info.lower()),
                provider=self.name,
                category=MediaCategory.AUDIO,
                subtype=AudioSubtype.ALBUM,
                title=title,
                subtitle=str(row.get("cachedOrigin") or self.display_name),
                cover_word=title[:14],
                cover_theme=_COVER_THEMES[int(info[:4], 16) % len(_COVER_THEMES)] if re.fullmatch(r"[0-9a-f]{40}", info, re.I) else "stone",
                size_bytes=size,
                size_text=format_bytes(size) if size else "",
                seeders=seeders,
                published_at=_published_at(row.get("date") or ""),
                quality_tags=formats or ["Audio"],
                preferred_engine=self.preferred_engine,
                metadata={"formats": formats, "info_hash": info.lower()},
                download_payload={"magnet": final_magnet},
            ))
        return page_items(items, page, 24)
