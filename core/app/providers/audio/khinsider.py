"""KHInsider 游戏原声专辑及逐曲直链。"""

import asyncio
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from app.config import sanitize_filename
from app.core.models import AppSettings, AudioSubtype, EngineType, MediaCategory, MediaItem
from app.providers.base import build_http_client
from . import AlbumProvider, html_page, http_url, item_id

BASE = "https://downloads.khinsider.com"
ALBUM_PATH = "/game-soundtracks/album/"
AUDIO_EXTENSIONS = (".flac", ".mp3", ".ogg", ".m4a", ".wav")


def media_link(url: str) -> bool:
    """区分专辑站内的曲目详情页与实际媒体链接。"""
    parts = urlsplit(url)
    detail_page = parts.hostname == urlsplit(BASE).hostname and parts.path.startswith(ALBUM_PATH)
    return parts.path.lower().endswith(AUDIO_EXTENSIONS) and not detail_page


class KhinsiderProvider(AlbumProvider):
    name = "khinsider"
    display_name = "KHInsider"
    subtype = AudioSubtype.OST
    preferred_engine = EngineType.HTTP_TREE
    sample_title = "像素冒险游戏原声集"
    sample_formats = ("MP3",)

    async def fetch_albums(self, query, filters, page, settings: AppSettings) -> list[MediaItem]:
        """分页读取专辑，在有界并发下将详情页解析成引擎可用的文件树。"""
        async with build_http_client(settings) as client:
            response = await client.get(f"{BASE}/search", params={"search": query})
            soup = html_page(response)
            albums = {}
            for a in soup.select("a[href]"):
                url = http_url(BASE, a["href"])
                title = a.get_text(" ", strip=True)
                if not url or not title or urlsplit(url).hostname != urlsplit(BASE).hostname:
                    continue
                path = urlsplit(url).path.rstrip("/")
                if path.startswith(ALBUM_PATH) and "/" not in path[len(ALBUM_PATH):]:
                    albums.setdefault(BASE + path, title)
            if soup.select_one("#songlist"):
                heading = soup.select_one("#pageContent h2, h2")
                albums = {str(response.url): heading.get_text(strip=True) if heading else query}
            # 站点一次返回完整列表，每页限制专辑数以控制逐曲解析请求量。
            window = list(albums.items())[(page - 1) * 4:page * 4]
            slots = asyncio.Semaphore(4)

            async def load(url):
                """限制详情页请求的并发数。"""
                async with slots:
                    return html_page(await client.get(url))

            async def album(url, title):
                """读取曲目表，优先选择每首曲目的无损直链。"""
                detail = soup if url == str(response.url) else await load(url)
                table = detail.select_one("#songlist")
                if table is None:
                    raise ValueError("未找到专辑曲目表")
                rows = []
                for row in table.select("tr"):
                    links = []
                    for a in row.select("a[href]"):
                        target = http_url(url, a["href"])
                        if target and (media_link(target) or target.startswith(url.rstrip("/") + "/")):
                            links.append(target)
                    if links:
                        rows.append(links)

                async def track(index, links):
                    """解析一首曲目的媒体地址和归档文件名。"""
                    direct = [link for link in links if media_link(link)]
                    if not direct:
                        song = await load(links[0])
                        for node in song.select("a[href], audio[src], audio source[src]"):
                            target = http_url(links[0], node.get("href") or node.get("src"))
                            if target and media_link(target):
                                direct.append(target)
                    if not direct:
                        raise ValueError("曲目缺少可用直链")
                    media = next((u for u in direct if urlsplit(u).path.lower().endswith(".flac")), direct[0])
                    filename = sanitize_filename(unquote(PurePosixPath(urlsplit(media).path).name))
                    return {"path": f"{index:02d} - {filename}", "url": media}

                # 某首曲目被限流时，结束同专辑的其余请求，再交由搜索入口报告降级。
                try:
                    async with asyncio.TaskGroup() as group:
                        tracks = [group.create_task(track(i, row)) for i, row in enumerate(rows, 1)]
                except ExceptionGroup as errors:
                    raise errors.exceptions[0] from errors
                files = [t.result() for t in tracks]
                if not files:
                    raise ValueError("专辑曲目表为空")
                formats = sorted({PurePosixPath(f["path"]).suffix[1:].upper() for f in files})
                cover = detail.select_one(".albumImage img, #albumImage img")
                return MediaItem(
                    id=item_id(self.name, url), provider=self.name, category=MediaCategory.AUDIO,
                    subtype=self.subtype, title=title, subtitle=f"{len(files)} 首曲目",
                    cover_url=http_url(url, cover.get("src")) if cover else None,
                    quality_tags=formats, metadata={"formats": formats},
                    preferred_engine=self.preferred_engine, download_payload={"url": url, "files": files},
                )

            return [await album(url, title) for url, title in window]
