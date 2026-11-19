"""Bandcamp 专辑搜索。"""

from urllib.parse import urlsplit

from app.core.models import AppSettings, EngineType, MediaCategory, MediaItem
from app.providers.base import build_http_client
from . import AlbumProvider, html_page, http_url, item_id

_COVER_THEMES = ("plum", "slate", "sage", "stone", "sand")


class BandcampProvider(AlbumProvider):
    name = "bandcamp"
    display_name = "Bandcamp"
    preferred_engine = EngineType.YTDLP
    sample_title = "夜行电子乐精选"

    async def fetch_albums(self, query, filters, page, settings: AppSettings) -> list[MediaItem]:
        """从专辑搜索页提取作者、封面和可交给 yt-dlp 的播放地址。"""
        params = {"q": query, "item_type": "a"}
        if page > 1:
            params["page"] = str(page)
        async with build_http_client(settings) as client:
            response = await client.get("https://bandcamp.com/search", params=params)
        soup = html_page(response)
        items = []
        for row in soup.select(".searchresult"):
            link = row.select_one(".heading a[href]")
            if not link:
                continue
            url = http_url(str(response.url), link.get("href"))
            if not url or "/album/" not in urlsplit(url).path:
                continue
            url = urlsplit(url)._replace(query="", fragment="").geturl()
            by = row.select_one(".subhead")
            artist = by.get_text(" ", strip=True).removeprefix("by ").strip() if by else None
            image = row.select_one("img")
            artwork = (image.get("src") or image.get("data-src") or image.get("data-original")) if image else None
            album_id = item_id(self.name, url)
            title = link.get_text(" ", strip=True)
            items.append(MediaItem(
                id=album_id, provider=self.name, category=MediaCategory.AUDIO,
                subtype=self.subtype, title=title, subtitle=artist or "",
                cover_url=http_url(url, artwork), cover_word=(artist or title or "Bandcamp").upper()[:14],
                cover_theme=_COVER_THEMES[int(album_id[-8:], 16) % len(_COVER_THEMES)],
                preferred_engine=self.preferred_engine,
                metadata={"artist": artist}, download_payload={"url": url},
            ))
        return items
