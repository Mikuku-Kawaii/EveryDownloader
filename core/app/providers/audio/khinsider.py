"""KHInsider 游戏原声专辑（Cloudflare 403 熔断降级，引导至 Zophar / OC ReMix / Nyaa Audio）。"""

from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit

from bs4 import Tag

from app.core.models import AppSettings, AudioSubtype, EngineType, MediaCategory, MediaItem, ProviderHealth
from app.providers.runtime import build_health
from . import AlbumProvider, html_page, http_url

BASE = "https://downloads.khinsider.com"
ALBUM_PATH = "/game-soundtracks/album/"
AUDIO_EXTENSIONS = (".flac", ".mp3", ".ogg", ".m4a", ".wav")
_BLOCKED_MSG = (
    "KHInsider 已启用 Cloudflare 人机校验（HTTP 403），已熔断降级（不再触发批量请求）。"
    "请改用 Zophar、OC ReMix 或 Nyaa Audio 获取游戏原声"
)


def media_link(url: str) -> bool:
    """区分专辑站内的曲目详情页与实际媒体链接。"""
    parts = urlsplit(url)
    detail_page = parts.hostname == urlsplit(BASE).hostname and parts.path.startswith(ALBUM_PATH)
    return parts.path.lower().endswith(AUDIO_EXTENSIONS) and not detail_page


def _cover_url(page_url: str, node: Tag) -> str | None:
    """优先读取缩略图链接指向的原图，否则补全图片地址并去除缩略目录。"""
    reference = node.get("content") if node.name == "meta" else node.get("src")
    link = node.find_parent("a", href=True)
    try:
        if link:
            path = urlsplit(link["href"]).path
            if path.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                reference = link["href"]
            elif path.startswith(ALBUM_PATH) and urlsplit(page_url).path.startswith(ALBUM_PATH):
                if path.rstrip("/") != urlsplit(page_url).path.rstrip("/"):
                    return None
        url = http_url(page_url, reference)
        if url:
            parts = urlsplit(url)
            return parts._replace(path=parts.path.replace("/thumbs_small/", "/")).geturl()
    except ValueError:
        pass
    return None


def _detail_cover(detail: Tag, url: str) -> str | None:
    """依次检查专辑画廊、页面元数据和站点图片 CDN。"""
    for selector in (
        ".albumImage img, #albumImage img",
        'meta[property="og:image"]',
        'img[src*="vgmsite"], img[src*="vgmtreasurechest"]',
    ):
        for node in detail.select(selector):
            if cover := _cover_url(url, node):
                return cover
    return None


class KhinsiderProvider(AlbumProvider):
    """KHInsider 数据源；因 Cloudflare 强制拦截默认熔断返回 blocked 状态。"""

    name = "khinsider"
    display_name = "KHInsider"
    subtype = AudioSubtype.OST
    preferred_engine = EngineType.HTTP_TREE
    sample_title = "像素冒险游戏原声集"
    sample_formats = ("MP3",)

    async def search(
        self, query: str, filters: dict[str, Any], page: int, settings: AppSettings
    ) -> tuple[list[MediaItem], ProviderHealth]:
        """默认直接返回 blocked 熔断回执，杜绝触发 400 次无效详情页请求风暴。"""
        if filters.get("subtype") == AudioSubtype.ASMR:
            return [], build_health(ok=True, count=0, status="healthy")
        return [], build_health(
            ok=False,
            count=0,
            status="blocked",
            error_code="ANTI_BOT_BLOCKED",
            message=_BLOCKED_MSG,
        )

    async def probe(self, settings: AppSettings) -> tuple[list[MediaItem], ProviderHealth]:
        """仅发起单次轻量首页请求探测 Cloudflare 拦截状态。"""
        from app.providers.base import build_http_client
        import httpx

        try:
            async with build_http_client(settings, timeout=6.0) as client:
                response = await client.get(f"{BASE}/top40")
                if response.status_code in (401, 403) or response.headers.get("cf-mitigated") == "challenge":
                    return [], build_health(
                        ok=False, count=0, status="blocked", error_code="ANTI_BOT_BLOCKED", message=_BLOCKED_MSG,
                    )
                html_page(response)
                return [], build_health(ok=True, count=0, status="healthy", message="KHInsider 首页可访问")
        except (httpx.HTTPError, ValueError):
            return [], build_health(
                ok=False, count=0, status="blocked", error_code="ANTI_BOT_BLOCKED", message=_BLOCKED_MSG,
            )

    async def fetch_albums(self, query, filters, page, settings: AppSettings) -> list[MediaItem]:
        """保留抽象接口实现，常规搜索由熔断器短路。"""
        return []
