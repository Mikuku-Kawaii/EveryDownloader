"""Nyaa Audio 的有损和无损专辑 RSS。"""

import asyncio
import re
from urllib.parse import quote
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml.ElementTree import fromstring
from pydantic import BaseModel

from app.core.models import AppSettings, AudioSubtype, EngineType, MediaCategory, MediaItem
from app.providers.base import build_http_client
from app.core.cache import ApiResponseCache, api_cache_key
from app.providers.public_catalog import CatalogReader
from . import AlbumProvider, http_url, item_id

_ITUNES = "https://itunes.apple.com/search"
_BANGUMI = "https://api.bgm.tv/search/subject"
_COVER_TIMEOUT = 7.0
_PAGE_SIZE = 24
_THEMES = ("plum", "slate", "sage", "stone", "sand")


class _AudioCoverEntry(BaseModel):
    """托管于 ApiResponseCache 的专辑封面缓存项。"""

    url: str | None = None
_FORMAT_GROUP = re.compile(
    r"(?:[\s/+&,.-]|FLAC|MP3|APE|ALAC|AAC|WAV|Hi[ -]?Res|WEB(?:[ -]?DL)?|CDRip|"
    r"Lossless|ReMix|V0|(?:\d+\s*)?CD(?:\s*\d+)?|Disc\s*\d+|"
    r"\d+(?:\.\d+)?[ -]*(?:bits?|kHz|kbps|K))+",
    re.I,
)
_NOISE_SUFFIX = re.compile(
    r"(?:\b(?:FLAC|MP3|320\s*kbps|V0|Lossless|WEB(?:[ -]?DL)?|CDRip|24bit|16bit|CUE|Booklet)\b)+",
    re.I,
)
_SOUNDTRACK = re.compile(
    r"(?:Original\s+)?Sound\s*track|(?:オリジナル[・\s]*)?サウンドトラック|"
    r"(?<![a-z0-9])OST(?![a-z0-9])", re.I,
)


def _album_term(title: str) -> str:
    """去掉发行组、格式和日期标签，保留专辑及艺术家名称。"""
    term = re.sub(r"\[[^\]]*\]|【[^】]*】", " ", title)
    term = re.sub(r"(?<!\d)(?:19|20)\d\d[-./]\d{1,2}[-./]\d{1,2}(?!\d)", " ", term)
    term = re.sub(
        r"[(（]([^()（）]*)[)）]",
        lambda match: " " if _FORMAT_GROUP.fullmatch(match[1]) else match[0], term,
    )
    term = _NOISE_SUFFIX.sub(" ", term)
    term = re.sub(r"\s+[-–—]\s+", " ", term)
    return " ".join(term.split()).strip(" -–—")


def _ost_fallback_terms(title: str) -> list[str]:
    """提取作品名和原声专辑名，普通英文专辑跳过重复检索。"""
    term = _album_term(title)
    quoted = re.search(r"[「『]([^」』]+)[」』]", term)
    soundtrack = _SOUNDTRACK.search(term)
    album = re.sub(r"\b(?:Vol(?:ume)?|Disc)\.?\s*\d+\b|\((?:19|20)\d{2}\)", " ", term, flags=re.I)
    if quoted:
        album = quoted[1] + (" " + soundtrack[0] if soundtrack else "")
    core = _SOUNDTRACK.sub(" ", album)
    terms = []
    for candidate in (album, core):
        candidate = re.sub(r"\(\s*\)|（\s*）", " ", candidate)
        candidate = " ".join(candidate.split()).strip(" -–—・")
        if candidate and candidate not in terms:
            terms.append(candidate)
    if soundtrack or re.search(r"[\u3040-\u30ff\u3400-\u9fff]", term) or any(c != term for c in terms):
        return terms
    return []


async def _itunes_album(client: httpx.AsyncClient, term: str, *, japan: bool = False) -> tuple[str | None, bool]:
    """返回首张专辑的高清封面，并区分空结果与有条目但缺图的情况。"""
    params = {"term": term, "entity": "album", "limit": 1}
    if japan:
        params["country"] = "jp"
    response = await client.get(_ITUNES, params=params)
    rows = response.raise_for_status().json()["results"]
    if rows == []:
        return None, True
    artwork = rows[0].get("artworkUrl100")
    cover = http_url(_ITUNES, artwork) if isinstance(artwork, str) else None
    if cover:
        cover = re.sub(r"/\d+x\d+bb\.[^/?#]+", "/600x600bb.jpg", cover)
    return cover, False


async def _ost_cover(client: httpx.AsyncClient, terms: list[str]) -> str | None:
    """先在 iTunes 日区查找两个候选词，再查询 Bangumi 音乐条目。"""
    for term in terms:
        try:
            cover, _ = await _itunes_album(client, term, japan=True)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            break
        if cover:
            return cover
    for term in terms:
        response = await client.get(f"{_BANGUMI}/{quote(term, safe='')}", params={"type": 3, "responseGroup": "small"})
        if response.status_code == 404:
            continue
        rows = response.raise_for_status().json().get("list") or []
        if rows:
            images = rows[0].get("images") or {}
            for size in ("large", "common", "medium"):
                image = images.get(size)
                if isinstance(image, str) and (cover := http_url(_BANGUMI, image)):
                    return cover
    # 兜底尝试 MusicBrainz + Cover Art Archive
    try:
        mb = await client.get(
            "https://musicbrainz.org/ws/2/release-group/",
            params={"query": terms[0], "fmt": "json", "limit": 1},
        )
        groups = mb.raise_for_status().json().get("release-groups") or []
        if groups and isinstance(groups[0], dict) and (mbid := str(groups[0].get("id") or "")):
            caa = await client.get(f"https://coverartarchive.org/release-group/{quote(mbid, safe='')}")
            if caa.status_code == 200:
                for img in caa.json().get("images") or []:
                    if isinstance(img, dict) and (img.get("front") or True):
                        thumbs = img.get("thumbnails") if isinstance(img.get("thumbnails"), dict) else {}
                        raw = thumbs.get("500") or thumbs.get("large") or img.get("image")
                        if cover := http_url("https://coverartarchive.org", raw):
                            return cover
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, IndexError):
        pass
    return None


async def _fill_covers(
    items: list[MediaItem], settings: AppSettings, cache: ApiResponseCache[BaseModel] | None = None,
) -> None:
    """在整页预算内并发补全封面，相同关键词复用统一缓存。"""
    pending: dict[str, list[MediaItem]] = {}
    for item in [item for item in items if not item.cover_url][:_PAGE_SIZE]:
        term = _album_term(item.title)
        if not term:
            continue
        key = term.casefold()
        cached = cache.get("audio-cover", api_cache_key(settings, key)) if cache is not None else None
        if isinstance(cached, _AudioCoverEntry):
            item.cover_url = cached.url
        else:
            pending.setdefault(key, []).append(item)
    if not pending:
        return

    slots = asyncio.Semaphore(4)
    try:
        async with asyncio.timeout(_COVER_TIMEOUT), build_http_client(settings, timeout=_COVER_TIMEOUT) as client:
            async def find_cover(key: str, albums: list[MediaItem]) -> None:
                """读取首张匹配专辑的高清封面，远端异常时保留原条目。"""
                title = albums[0].title
                async with slots:
                    cover, empty = await _itunes_album(client, _album_term(title))
                    if empty:
                        terms = _ost_fallback_terms(title)
                        # 对含破折号的双语/副标题拆分主干词兜底检索
                        if " - " in title:
                            for seg in title.split(" - "):
                                seg_clean = _album_term(seg)
                                if seg_clean and len(seg_clean) >= 3 and seg_clean not in terms:
                                    terms.append(seg_clean)
                        if terms:
                            cover = await _ost_cover(client, terms[:4])
                if cache is not None:
                    cache.set(
                        "audio-cover",
                        api_cache_key(settings, key),
                        _AudioCoverEntry(url=cover),
                        ttl_seconds=1800,
                    )
                for album in albums:
                    album.cover_url = cover

            await asyncio.gather(*(find_cover(key, albums) for key, albums in pending.items()), return_exceptions=True)
    except (TimeoutError, httpx.InvalidURL, ValueError):
        pass


class NyaaAudioProvider(AlbumProvider):
    name = "nyaa_audio"
    display_name = "Nyaa Audio"
    preferred_engine = EngineType.ARIA2
    sample_title = "星海交响曲"
    sample_formats = ("FLAC", "24bit", "Booklet", "CUE")

    def __init__(self, cache=None):
        """分页和筛选共用站点当前订阅，避免为后续页再次请求首页。"""
        self.cache = cache if cache is not None else ApiResponseCache()

    async def fetch_albums(self, query, filters, page, settings: AppSettings) -> list[MediaItem]:
        """解析 RSS 种子、做种数及标题中的音频规格。"""
        quality = str(filters.get("quality") or "").casefold()
        lossy = any(tag in quality for tag in ("有损", "lossy", "mp3", "aac"))
        if not query and filters.get("subtype") == AudioSubtype.OST:
            query = "OST"
        params = {"page": "rss", "c": "2_2" if lossy else "2_1", "q": query}
        async with build_http_client(settings) as client:
            reader = CatalogReader(client, self.cache, settings, filters.get("refresh", False))
            response = await reader.get("https://nyaa.si/", params)
        try:
            root = fromstring(response.content)
        except ParseError as exc:
            raise ValueError("RSS 格式无效") from exc
        if root.find("channel") is None:
            raise ValueError("未找到 RSS 频道")
        items = []
        for entry in root.findall("./channel/item"):
            title = entry.findtext("title") or ""
            link = entry.findtext("link")
            enclosure = entry.find("enclosure")
            if not link and enclosure is not None:
                link = enclosure.get("url")
            info_hash = entry.findtext("{*}infoHash") or ""
            magnet = link if link and link.startswith("magnet:?") else None
            if not magnet and re.fullmatch(r"[0-9a-fA-F]{40}", info_hash):
                magnet = f"magnet:?xt=urn:btih:{info_hash}"
            torrent = http_url("https://nyaa.si/", link)
            if not title or not (magnet or torrent):
                continue
            seeders = entry.findtext("{*}seeders") or ""
            seeders = int(seeders) if seeders.isdecimal() else None
            if (seeders or 0) < (filters.get("min_seeders") or 0):
                continue
            tags = [label for label, pattern in (
                ("FLAC", "flac"), ("24bit", r"24[\s-]*bit"), ("MP3", "mp3"),
                ("Booklet", "booklet"), ("CUE", r"\bcue\b"),
            ) if re.search(pattern, title, re.I)]
            size = entry.findtext("{*}size") or ""
            match = re.fullmatch(r"([\d.]+)\s*([KMGT]i?B|B)", size, re.I)
            size_bytes = None
            if match:
                unit = match[2].upper()
                power = "BKMGT".index(unit[0])
                size_bytes = round(float(match[1]) * (1024 if "I" in unit else 1000) ** power)
            album_id = item_id(self.name, entry.findtext("guid") or magnet or torrent)
            items.append(MediaItem(
                id=album_id,
                provider=self.name, category=MediaCategory.AUDIO,
                subtype=AudioSubtype.OST if _SOUNDTRACK.search(title) else self.subtype,
                title=title, preferred_engine=self.preferred_engine, quality_tags=tags,
                cover_theme=_THEMES[int(album_id[-8:], 16) % len(_THEMES)],
                cover_word=(_album_term(title) or "Nyaa Audio").upper()[:14],
                seeders=seeders, size_text=size, size_bytes=size_bytes,
                metadata={"formats": tags}, download_payload={"torrent_url": torrent, "magnet": magnet},
            ))
        items = items[(page - 1) * _PAGE_SIZE:page * _PAGE_SIZE]
        await _fill_covers(items, settings, self.cache)
        return items
