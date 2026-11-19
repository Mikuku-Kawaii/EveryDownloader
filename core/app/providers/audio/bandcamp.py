"""Bandcamp 专辑搜索。"""

from urllib.parse import urlsplit

from app.core.models import AppSettings, EngineType, MediaCategory, MediaItem
from app.providers.base import build_http_client
from . import AlbumProvider, html_page, http_url, item_id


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
            items.append(MediaItem(
                id=item_id(self.name, url), provider=self.name, category=MediaCategory.AUDIO,
                subtype=self.subtype, title=link.get_text(" ", strip=True), subtitle=artist or "",
                cover_url=http_url(url, image.get("src")) if image else None,
                preferred_engine=self.preferred_engine,
                metadata={"artist": artist}, download_payload={"url": url},
            ))
        return items
