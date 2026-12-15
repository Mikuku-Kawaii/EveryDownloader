"""Zophar 游戏原声的逐曲直链与 OC ReMix 专辑种子。"""

import re
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from app.config import sanitize_filename
from app.core.models import AudioSubtype, EngineType, MediaCategory, MediaItem
from app.providers.anime.nyaa import _nonnegative_int, _published_at, _rss_size
from app.providers.audio import html_page, http_url, item_id
from app.providers.public_catalog import CatalogProvider, audio_matches, page_items


class ZopharProvider(CatalogProvider):
    name = "zophar"
    display_name = "Zophar’s Domain"
    preferred_engine = EngineType.HTTP_TREE
    supported_categories = [MediaCategory.AUDIO]
    audio_subtypes = (AudioSubtype.ALBUM, AudioSubtype.OST)
    base = "https://www.zophar.net"

    async def fetch(self, reader, query, filters, page):
        """从实际搜索结果或首页按专辑翻页，仅展开本页的曲目表。"""
        url = self.base + ("/music/search" if query else "/music")
        response = await reader.get(url, {"search": query} if query else None)
        albums = {}
        for a in html_page(response).select("a[href]"):
            link = http_url(str(response.url), a["href"])
            if not link:
                continue
            parts = urlsplit(link)
            if parts.hostname != "www.zophar.net" or not re.fullmatch(
                r"/music/(?!letter/|developer/|publisher/|platform/|search/)[^/]+/[^/]+/?", parts.path
            ):
                continue
            title = a.get_text(" ", strip=True)
            if title:
                albums.setdefault(self.base + parts.path, title)
        group = page_items(list(albums.items()), page, 6)
        return [item for item in await reader.gather(self._album(reader, link, title, filters) for link, title in group) if item]

    async def _album(self, reader, link, name, filters):
        """读取游戏专辑已提供的音轨，为同名曲目保留唯一序号。"""
        soup = html_page(await reader.get(link))
        tracks = []
        formats = set()
        for row in soup.select("tr.trackrow"):
            for anchor in row.select("a[href]"):
                media = http_url(link, anchor["href"])
                path = PurePosixPath(unquote(urlsplit(media).path)) if media else None
                if not path or path.suffix.lower() not in (".mp3", ".flac", ".ogg"):
                    continue
                fmt = path.suffix[1:].upper()
                if not audio_matches(filters, f"{name} {fmt} {path.stem}", game_music=True):
                    continue
                label = row.select_one(".name")
                filename = sanitize_filename(label.get_text(" ", strip=True) if label else path.stem)
                tracks.append({"path": f"{len(tracks) + 1:02d} - {filename}{path.suffix.lower()}", "url": media})
                formats.add(fmt)
                break
        if not tracks:
            return None
        return MediaItem(id=item_id(self.name, link), provider=self.name, category=MediaCategory.AUDIO,
                         subtype=AudioSubtype.OST, title=name, subtitle=f"{len(tracks)} 首曲目", cover_word=name[:14],
                         quality_tags=sorted(formats), metadata={"formats": sorted(formats)}, preferred_engine=self.preferred_engine,
                         download_payload={"files": tracks})


class OcRemixProvider(CatalogProvider):
    name = "ocremix"
    display_name = "OC ReMix"
    preferred_engine = EngineType.ARIA2
    supported_categories = [MediaCategory.AUDIO]
    audio_subtypes = (AudioSubtype.ALBUM, AudioSubtype.OST)

    async def fetch(self, reader, query, filters, page):
        """从专辑行读取真实种子地址、音质、容量和做种数。"""
        response = await reader.get("https://bt.ocremix.org/")
        items = []
        for row in html_page(response).select("tr"):
            name = row.select_one(".colName a[href]")
            category = row.select_one(".colCategory")
            if not name or not category or category.get_text(strip=True) != "Albums":
                continue
            title = name.get_text(" ", strip=True)
            url = http_url(str(response.url), name["href"])
            if not url or not urlsplit(url).path.lower().endswith(".torrent") or not all(
                term in title.casefold() for term in query.casefold().split()
            ):
                continue
            text = row.select_one(".colName").get_text(" ", strip=True).upper()
            formats = [fmt for fmt in ("FLAC", "MP3", "WAV") if fmt in text]
            if not audio_matches(filters, text, game_music=True):
                continue
            def column(cls):
                """读取可缺省的统计字段。"""
                cell = row.select_one("." + cls)
                return cell.get_text(" ", strip=True) if cell else ""

            size = column("colSize")
            items.append(MediaItem(id=item_id(self.name, url), provider=self.name, category=MediaCategory.AUDIO,
                                   subtype=AudioSubtype.ALBUM, title=title, subtitle=self.display_name, cover_word=title[:14],
                                   quality_tags=formats, metadata={"formats": formats}, size_text=size, size_bytes=_rss_size(size),
                                   published_at=_published_at(column("colAdded")), seeders=_nonnegative_int(column("colSeeds")),
                                   preferred_engine=self.preferred_engine, download_payload={"torrent_url": url}))
        return page_items(items, page)
