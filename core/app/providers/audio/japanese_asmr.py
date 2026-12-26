"""Japanese ASMR 公开目录、作品链接与播放器解析。"""

import re

import httpx
from bs4 import BeautifulSoup, Tag

from app.core.models import AppSettings, AudioSubtype, EngineType, MediaCategory, MediaItem
from app.providers.anime.nyaa import _published_at
from app.providers.audio import SourceUnavailable, failure_message, html_page, http_url
from app.providers.audio.asmr_feeds import asmr_matches
from app.providers.base import build_http_client
from app.providers.public_catalog import CatalogProvider

SITE = "https://japaneseasmr.com/"
CATALOG = SITE + "category/rating/sfw/"
_WORK = re.compile(r"https?://(?:www\.)?japaneseasmr\.com/([0-9]{1,10})/?(?:[?#]\S*)?", re.I)
_PLAYLIST = re.compile(r"https://v\.weeab0o\.xyz/[\w-]+\.m3u8", re.ASCII)
_SEGMENT = re.compile(r"(?:[\w-]+/)*[\w-]+\.ts", re.ASCII)


def japanese_work_url(value: str) -> str | None:
    """只接受本站数字作品页，去掉分享参数并固定 HTTPS 域名。"""
    match = _WORK.fullmatch(value)
    return f"{SITE}{match[1]}/" if match else None


def _player(page: BeautifulSoup) -> str | None:
    """仅采信作品正文中已知播放器的公开地址，忽略广告和第三方跳转。"""
    for node in page.select(".entry-content audio[src], .entry-content video source[src]"):
        url = node["src"]
        if _PLAYLIST.fullmatch(url):
            return url
    return None


async def resolve_japanese_asmr(url: str, settings: AppSettings) -> str:
    """下载时重新读取播放器，只处理完整且未加密的点播音频。"""
    work = japanese_work_url(url)
    if not work or work != url:
        raise SourceUnavailable("Japanese ASMR 作品链接无效，请重新选择作品")
    try:
        async with build_http_client(settings) as client:
            page = html_page(await client.get(work, follow_redirects=False))
            playlist = _player(page)
            if not playlist:
                raise SourceUnavailable("此作品没有可用的公开音频，请打开原页检查")
            response = await client.get(playlist, headers={"Referer": work}, follow_redirects=False)
            response.raise_for_status()
            manifest = response.text.strip()
            segments = [line for line in manifest.splitlines() if line and not line.startswith("#")]
            if (
                not manifest.startswith("#EXTM3U") or not manifest.endswith("#EXT-X-ENDLIST")
                or "#EXT-X-KEY" in manifest or "URI=" in manifest
                or not segments or len(segments) != manifest.count("#EXTINF:")
                or not all(_SEGMENT.fullmatch(line) for line in segments)
            ):
                raise SourceUnavailable("此作品的播放列表不完整或格式不受支持，请打开原页检查")
            return playlist
    except SourceUnavailable:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise SourceUnavailable(failure_message(exc)) from exc


def _item(node: Tag, url: str, title: str, *, playable: bool = True) -> MediaItem:
    """从列表卡片或单部作品提取相同的编号、社团、声优和封面。"""
    summary = node.select_one("strong")
    text = summary.get_text(" ", strip=True) if summary else title
    rj = re.search(r"\bRJ[0-9]{5,12}\b", text, re.I)
    circle = re.search(r"\[\d{6}\]\[([^\]]+)\]", text)
    artist = circle[1] if circle else "Japanese ASMR"
    cv = node.find("p", string=re.compile(r"^\s*CV\s*[:：]", re.I))
    when = node.select_one(".entry-tagline time[datetime]")
    img = node.select_one("img[data-src], img[src]")
    cover = http_url(SITE, img.get("data-src") or img.get("src")) if img else None
    return MediaItem(
        id=f"japanese_asmr-{url.split('/')[-2]}", provider="japanese_asmr",
        category=MediaCategory.AUDIO, subtype=AudioSubtype.ASMR,
        title=title, subtitle=artist, cover_url=cover,
        published_at=_published_at(when["datetime"]) if when else None,
        preferred_engine=EngineType.YTDLP,
        metadata={
            "artist": artist, "circle": artist, "rj_code": rj[0].upper() if rj else None,
            "cv_list": [re.split("[:：]", cv.get_text(strip=True), maxsplit=1)[1].strip()] if cv else [],
            "formats": ["M4A"] if playable else [], "source_url": url,
            **({} if playable else {"access_mode": "platform"}),
        },
        download_payload={"url": url} if playable else {},
    )


class JapaneseAsmrProvider(CatalogProvider):
    """浏览全年龄目录，支持从用户给出的作品链接直接定位。"""

    name = "japanese_asmr"
    display_name = "Japanese ASMR"
    preferred_engine = EngineType.YTDLP
    supported_categories = [MediaCategory.AUDIO]
    audio_subtypes = (AudioSubtype.ASMR,)

    async def fetch(self, reader, query, filters, page):
        """普通搜索只在公开目录中匹配，不请求需要人机验证的站内搜索接口。"""
        if work := japanese_work_url(query):
            if page != 1:
                return []
            response = await reader.get(work)
            doc = html_page(response)
            title = doc.select_one("h1.page-title")
            content = doc.select_one(".entry-content")
            if not title or not content or japanese_work_url(str(response.url)) != work:
                raise SourceUnavailable("未找到对应的 Japanese ASMR 作品，请检查链接")
            return [_item(content.parent, work, title.get_text(strip=True), playable=bool(_player(doc)))]
        if query in (SITE, SITE.rstrip("/"), CATALOG):
            query = ""
        if "://" in query:
            return []
        span = 3 if query and query.casefold() != "asmr" else 1
        start = (page - 1) * span + 1
        groups = await reader.gather(self._page(reader, n, query) for n in range(start, start + span))
        return list({item.id: item for group in groups for item in group}.values())

    @staticmethod
    async def _page(reader, number: int, query: str) -> list[MediaItem]:
        """按上游页码检查作品链接，保留匹配的社团、声优、标签与 RJ 编号。"""
        url = CATALOG if number == 1 else f"{CATALOG}page/{number}/"
        doc = html_page(await reader.get(url))
        posts = doc.select("li.site-archive-post")
        if not posts and not doc.select_one(".site-archive-posts"):
            raise SourceUnavailable("Japanese ASMR 未返回作品目录，请检查网络或访问验证")
        items = []
        for post in posts:
            link = post.select_one(".entry-title a[href]")
            if not link or not (work := japanese_work_url(link["href"])):
                continue
            tags = " ".join(post.get("class", [])).replace("-", " ")
            if asmr_matches(query, post.get_text(" ", strip=True) + " " + tags):
                items.append(_item(post, work, link.get_text(strip=True)))
        return items
