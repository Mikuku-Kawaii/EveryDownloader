"""流媒体站内发现：Bilibili 无登录搜索/热门、NicoNico Snapshot v2 与 PeerTube SepiaSearch。"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

import httpx
from pydantic import BaseModel

from app.core.cache import ApiResponseCache, api_cache_key
from app.core.models import AppSettings, EngineType, MediaCategory, MediaItem
from app.providers.audio import duration_text, http_url, item_id
from app.providers.base import build_http_client
from app.providers.runtime import build_health, classify_error

_HTML_EM = re.compile(r"</?em[^>]*>", re.I)
_BILI_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
_BILI_SPI = "https://api.bilibili.com/x/frontend/finger/spi"
_BILI_SEARCH = "https://api.bilibili.com/x/web-interface/search/type"
_BILI_POPULAR = "https://api.bilibili.com/x/web-interface/popular"
_NICO_SEARCH = "https://snapshot.search.nicovideo.jp/api/v2/snapshot/video/contents/search"
_PEERTUBE_SEARCH = "https://sepiasearch.org/api/v1/search/videos"


class _BuvidToken(BaseModel):
    """短期缓存 Bilibili 匿名 buvid3 访客标识。"""

    buvid3: str


def _clean_bili_title(value: Any) -> str:
    """清除 Bilibili 搜索结果标题中的高亮 HTML 标签。"""
    return _HTML_EM.sub("", str(value or "")).strip()


def _parse_bili_duration(value: Any) -> str | None:
    """将 B站字符串时长（如 14:28）或整数秒数统一格式化。"""
    if isinstance(value, (int, float)):
        return duration_text(value)
    text = str(value or "").strip()
    return text if re.fullmatch(r"\d+(?::\d{1,2}){1,2}", text) else None


def _https_cover(url: Any) -> str | None:
    """规范 B站/NicoNico 封面地址为 HTTPS。"""
    if not isinstance(url, str):
        return None
    raw = url.strip()
    if raw.startswith("//"):
        raw = "https:" + raw
    elif raw.startswith("http://"):
        raw = "https://" + raw[7:]
    return raw if raw.startswith("https://") else None


async def _bili_buvid3(client: httpx.AsyncClient, settings: AppSettings, cache: ApiResponseCache[BaseModel] | None) -> str:
    """获取并短期缓存 Bilibili 匿名访问所需的 buvid3 Cookie。"""
    key = api_cache_key(settings, "bili-buvid3")
    if cache is not None:
        cached = cache.get("streaming-buvid", key)
        if isinstance(cached, _BuvidToken) and cached.buvid3:
            return cached.buvid3
    try:
        resp = await client.get(_BILI_SPI, headers={"User-Agent": _BILI_UA, "Referer": "https://www.bilibili.com/"})
        b3 = str(((resp.json() or {}).get("data") or {}).get("b_3") or "").strip()
        if b3 and cache is not None:
            cache.set("streaming-buvid", key, _BuvidToken(buvid3=b3), ttl_seconds=3600)
        return b3
    except (httpx.HTTPError, ValueError):
        return ""


async def _discover_bilibili(
    query: str, page: int, settings: AppSettings, cache: ApiResponseCache[BaseModel] | None
) -> list[MediaItem]:
    """查询 Bilibili 热门榜或无登录视频搜索。"""
    headers = {"User-Agent": _BILI_UA, "Referer": "https://www.bilibili.com/"}
    async with build_http_client(settings, timeout=8.0) as client:
        if query:
            if buvid3 := await _bili_buvid3(client, settings, cache):
                headers["Cookie"] = f"buvid3={buvid3}"
            resp = await client.get(
                _BILI_SEARCH,
                params={"search_type": "video", "keyword": query, "page": page},
                headers=headers,
            )
            resp.raise_for_status()
            rows = ((resp.json().get("data") or {}).get("result")) or []
        else:
            resp = await client.get(_BILI_POPULAR, params={"ps": 20, "pn": page}, headers=headers)
            resp.raise_for_status()
            rows = ((resp.json().get("data") or {}).get("list")) or []

    items: list[MediaItem] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        bvid = str(row.get("bvid") or "").strip()
        title = _clean_bili_title(row.get("title"))
        if not bvid or not title:
            continue
        author = str(row.get("author") or (row.get("owner") or {}).get("name") or "").strip() or None
        dur = _parse_bili_duration(row.get("duration"))
        pub_ts = row.get("pubdate")
        published = datetime.fromtimestamp(pub_ts, timezone.utc) if isinstance(pub_ts, (int, float)) and pub_ts > 0 else None
        url = f"https://www.bilibili.com/video/{bvid}"
        items.append(MediaItem(
            id=item_id("bilibili", bvid),
            provider="bilibili",
            category=MediaCategory.STREAMING,
            title=title,
            subtitle=" · ".join(filter(None, (author, dur, "Bilibili"))),
            cover_url=_https_cover(row.get("pic")),
            cover_word=bvid[:12],
            cover_theme="plum",
            published_at=published,
            quality_tags=["Bilibili", "BBDown"],
            preferred_engine=EngineType.BBDOWN,
            metadata={"artist": author, "duration_text": dur, "source_url": url},
            download_payload={"url": url},
        ))
    return items


async def _discover_niconico(query: str, page: int, settings: AppSettings) -> list[MediaItem]:
    """查询 NicoNico Snapshot Search v2 官方公开视频搜索。"""
    params = {
        "q": query or "ASMR",
        "targets": "title,tags",
        "_sort": "-viewCounter",
        "fields": "contentId,title,viewCounter,lengthSeconds,thumbnailUrl,userId",
        "_limit": 20,
        "_offset": (page - 1) * 20,
        "_context": "EveryDownloader",
    }
    async with build_http_client(settings, timeout=10.0) as client:
        resp = await client.get(_NICO_SEARCH, params=params)
        resp.raise_for_status()
        rows = resp.json().get("data") or []

    items: list[MediaItem] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("contentId") or "").strip()
        title = str(row.get("title") or "").strip()
        if not cid or not title:
            continue
        dur = duration_text(row.get("lengthSeconds"))
        views = row.get("viewCounter")
        url = f"https://www.nicovideo.jp/watch/{cid}"
        items.append(MediaItem(
            id=item_id("niconico", cid),
            provider="niconico",
            category=MediaCategory.STREAMING,
            title=title,
            subtitle=" · ".join(filter(None, (dur, f"{views} 播放" if isinstance(views, int) else None, "NicoNico"))),
            cover_url=_https_cover(row.get("thumbnailUrl")),
            cover_word=cid,
            cover_theme="slate",
            quality_tags=["NicoNico", "yt-dlp"],
            preferred_engine=EngineType.YTDLP,
            metadata={"duration_text": dur, "source_url": url},
            download_payload={"url": url},
        ))
    return items


async def _discover_peertube(query: str, page: int, settings: AppSettings) -> list[MediaItem]:
    """查询 PeerTube SepiaSearch 去中心化开源视频全网搜索。"""
    params = {"search": query or "blender", "count": 20, "start": (page - 1) * 20}
    async with build_http_client(settings, timeout=10.0) as client:
        resp = await client.get(_PEERTUBE_SEARCH, params=params)
        resp.raise_for_status()
        rows = resp.json().get("data") or []

    items: list[MediaItem] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        uid = str(row.get("uuid") or row.get("id") or "").strip()
        title = str(row.get("name") or "").strip()
        video_url = http_url("https://sepiasearch.org/", row.get("url"))
        if not uid or not title or not video_url:
            continue
        channel = row.get("channel") if isinstance(row.get("channel"), dict) else {}
        author = str(channel.get("displayName") or channel.get("name") or "").strip() or None
        dur = duration_text(row.get("duration"))
        items.append(MediaItem(
            id=item_id("peertube", uid),
            provider="peertube",
            category=MediaCategory.STREAMING,
            title=title,
            subtitle=" · ".join(filter(None, (author, dur, "PeerTube"))),
            cover_url=_https_cover(row.get("thumbnailUrl")),
            cover_word=title[:14],
            cover_theme="sage",
            quality_tags=["PeerTube", "yt-dlp"],
            preferred_engine=EngineType.YTDLP,
            metadata={"artist": author, "duration_text": dur, "source_url": video_url},
            download_payload={"url": video_url},
        ))
    return items


async def discover_streaming(
    source: str = "bilibili",
    q: str = "",
    page: int = 1,
    settings: AppSettings | None = None,
    *,
    cache: ApiResponseCache[BaseModel] | None = None,
) -> dict[str, Any]:
    """站内流媒体发现统一入口，对应契约 GET /api/streaming/discover。"""
    src = source.strip().casefold() or "bilibili"
    cfg = settings or AppSettings()
    keyword = q.strip()
    page_num = max(1, page)

    try:
        if src == "bilibili":
            items = await _discover_bilibili(keyword, page_num, cfg, cache)
        elif src == "niconico":
            items = await _discover_niconico(keyword, page_num, cfg)
        elif src == "peertube":
            items = await _discover_peertube(keyword, page_num, cfg)
        else:
            health = build_health(
                ok=False, count=0, status="offline", error_code="UNKNOWN_SOURCE",
                message=f"暂不支持流媒体发现源：{source}",
            )
            return {"source": src, "items": [], "total": 0, "provider_status": {src: health}}
    except Exception as exc:
        status, code, msg = classify_error(exc, cfg)
        health = build_health(ok=False, count=0, status=status, error_code=code, message=msg)
        return {"source": src, "items": [], "total": 0, "provider_status": {src: health}}

    health = build_health(ok=True, count=len(items), status="healthy")
    return {
        "source": src,
        "items": items,
        "total": len(items),
        "provider_status": {src: health},
    }
