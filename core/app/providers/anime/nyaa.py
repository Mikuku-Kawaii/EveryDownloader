"""Nyaa 动画 RSS 与动画发行版的共享解析规则。"""

import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, urlsplit
from xml.etree.ElementTree import Element, ParseError

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from app.core.models import (
    AppSettings,
    EngineType,
    MediaCategory,
    MediaDownloadPayload,
    MediaItem,
    MediaMetadata,
    ProviderHealth,
)
from app.providers.base import BaseProvider, build_http_client

_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_LOCAL_ZONE = timezone(timedelta(hours=8))
_PAGE_SIZE = 25
_DAY_LABEL = re.compile(r"(?:周|週|星期)[一二三四五六日天]|周末|週末")
_COMPLETE = re.compile(r"完[结結]|合集|\bbatch\b|(?<!\d)(?:0?1)\s*[-~～]\s*\d{1,3}(?!\d)", re.I)
_RESOLUTIONS = (
    ("4K", r"2160p|4k"),
    ("1080P", r"1080p"),
    ("720P", r"720p"),
)
_FORMATS = (
    ("HEVC", r"hevc|[hx][. ]?265"),
    ("10bit", r"10[. _-]?bit|ma10p"),
    ("BDRip", r"bd[. _-]?rip|blu[. _-]?ray"),
    ("WEB-DL", r"web[. _-]?dl"),
    ("WebRip", r"web[. _-]?rip"),
    ("FLAC", r"flac"),
    ("外挂", r"外[挂掛]|softsub"),
    ("Raw", r"raw|生肉"),
)
_SIMPLIFIED = r"简体|簡體|简中|簡中|简日|簡日|\b(?:chs|gb|zh-cn)\b"
_TRADITIONAL = r"繁体|繁體|繁中|繁日|\b(?:cht|big5|zh-tw)\b"


def _rss_items(content: bytes) -> list[Element]:
    """安全解析 RSS，区分正常空订阅和其他响应。"""
    channel = ElementTree.fromstring(content).find("{*}channel")
    if channel is None:
        raise ValueError("响应缺少 RSS 频道")
    return channel.findall("{*}item")


def _text(item: Element, field: str) -> str:
    """读取普通或带命名空间的 RSS 字段。"""
    return (item.findtext(f"{{*}}{field}") or "").strip()


def _nonnegative_int(value: object) -> int | None:
    """读取非负整数字段，缺失或无效时返回空值。"""
    try:
        number = int(str(value))
    except ValueError:
        return None
    return number if number >= 0 else None


def _rss_size(size: str) -> int | None:
    """将 RSS 中带有 IEC 或常用缩写的体积换算为字节。"""
    match = re.fullmatch(r"([\d,.]+)\s*([kmgt]?i?b)", size, re.I)
    if match is None:
        return None
    amount, unit = match.groups()
    power = ("b", "k", "m", "g", "t").index(unit[0].lower())
    try:
        return round(float(amount.replace(",", "")) * 1024**power)
    except (ValueError, OverflowError):
        return None


def _published_at(value: str) -> datetime | None:
    """解析 RSS 日期和 Mikan 使用的 ISO / 斜杠日期（兼容非零填充月日时）。"""
    text = value.strip()
    if not text:
        return None
    normalized = text.replace("/", "-")
    match = re.fullmatch(
        r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?",
        normalized,
    )
    if match:
        year, month, day, hour, minute, second = match.groups()
        try:
            return datetime(
                int(year), int(month), int(day),
                int(hour or 0), int(minute or 0), int(second or 0),
                tzinfo=_LOCAL_ZONE,
            )
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        try:
            parsed = parsedate_to_datetime(text)
        except ValueError:
            return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=_LOCAL_ZONE)


def _matches_pattern(pattern: str, text: str) -> bool:
    """识别发行名中的技术缩写，允许它们与中文或括号相邻。"""
    return re.search(rf"(?<![a-z0-9])(?:{pattern})(?![a-z0-9])", text, re.I) is not None


def _day_value(value: str) -> str | None:
    """将中文和英文星期标签转换为界面筛选值。"""
    value = value.strip().casefold()
    if value in ("weekend", "周末", "週末"):
        return "weekend"
    match = re.fullmatch(r"(?:周|週|星期)([一二三四五六日天])", value)
    if match:
        return _DAYS["一二三四五六日".index(match[1].replace("天", "日"))]
    return value[:3] if value[:3] in _DAYS else None


def _http_url(value: str) -> str | None:
    """只保留可直接访问的 HTTP 和 HTTPS 链接。"""
    if value.startswith(("https://", "http://")):
        return value
    return None


def _magnet(info_hash: str, title: str, trackers: tuple[str, ...] = ()) -> str | None:
    """将有效的 BT 信息哈希和发行标题编码为 Magnet URI。"""
    if not re.fullmatch(r"(?:[a-f0-9]{40}|[a-z2-7]{32})", info_hash, re.I):
        return None
    if info_hash == "0" * 40:
        return None
    uri = f"magnet:?xt=urn:btih:{info_hash.lower()}&dn={quote(title, safe='')}"
    return uri + "".join(f"&tr={quote(tracker, safe='')}" for tracker in trackers)


def _anime_item(
    provider: str,
    identifier: str,
    title: str,
    *,
    size_bytes: int | None,
    size_text: str,
    seeders: int | None = None,
    published_at: datetime | None = None,
    day: str = "",
    subtitle_text: str = "",
    payload: MediaDownloadPayload | None = None,
) -> MediaItem:
    """从动画标题和 RSS 字段生成搜索条目。"""
    subgroup_match = re.match(r"^\s*[\[【〖［]([^\]】〗］]+)[\]】〗］]", title)
    subgroup = subgroup_match[1].strip() if subgroup_match else None
    if subgroup and _matches_pattern(r"raw|2160p|1080p|720p|4k", subgroup):
        subgroup = None
    language_text = f"{title} {subtitle_text}"
    simplified = re.search(_SIMPLIFIED, language_text, re.I)
    traditional = re.search(_TRADITIONAL, language_text, re.I)
    languages = []
    if (simplified and traditional) or re.search(r"简繁|簡繁|繁简|繁簡|\bchs\s*[&+]\s*cht\b", language_text, re.I):
        languages.append("简繁双语")
    elif simplified:
        languages.append("简中")
    elif traditional:
        languages.append("繁中")
    elif re.search(r"\b(?:eng|english)\b|英文|英语", language_text, re.I):
        languages.append("英文")
    tags = [tag for tag, pattern in (*_RESOLUTIONS, *_FORMATS) if _matches_pattern(pattern, title)]
    if "1080P" in tags and "HEVC" in tags:
        tags[tags.index("1080P")] = "1080P HEVC"
        tags.remove("HEVC")
    weekday = _day_value(day)
    if weekday is None and (label := _DAY_LABEL.search(language_text)):
        weekday = _day_value(label[0])
    if weekday is None and published_at is not None:
        weekday = _DAYS[published_at.astimezone(_LOCAL_ZONE).weekday()]
    tags.extend(languages)
    if _COMPLETE.search(title) or day in ("completed", "完结", "完結"):
        tags.append("完结")
    return MediaItem(
        id=f"{provider}-{identifier}",
        provider=provider,
        category=MediaCategory.ANIME,
        title=title,
        subtitle=" · ".join(filter(None, [subgroup, *languages])),
        size_bytes=size_bytes,
        size_text=size_text,
        seeders=seeders,
        quality_tags=([subgroup] if subgroup else []) + tags,
        day_of_week=weekday,
        published_at=published_at,
        preferred_engine=EngineType.ARIA2,
        metadata=MediaMetadata(subgroup=subgroup),
        download_payload=payload or MediaDownloadPayload(),
    )


def _quality_matches(item: MediaItem, value: str) -> bool:
    """匹配复合画质标签和界面提供的画质选项（同时兼顾标题规范与剧集合集识别）。"""
    quality = value.casefold().strip()
    if not quality or quality == "all" or quality.startswith("全部"):
        return True
    if quality in {"剧集合集", "series", "collection"}:
        combined = " ".join([item.title, *item.quality_tags])
        return bool(re.search(r"合集|全集|剧集|complete|season|S\d{1,2}\b", combined, re.I))
    raw_text = " ".join([*item.quality_tags, item.title]).casefold()
    text = (
        raw_text.replace("x265", "hevc")
        .replace("h.265", "hevc")
        .replace("h265", "hevc")
        .replace("2160p", "4k")
        .replace("uhd", "4k")
        .replace("blu-ray", "bluray")
        .replace("bdrip", "bluray")
        .replace("brrip", "bluray")
        .replace("webrip", "web-dl")
    )
    text = re.sub(r"\bweb(?:[. _-]+dl)?\b", "web-dl", text)
    quality = {"720p 轻量": "720p", "2160p uhd remux / dv": "4k remux"}.get(quality, quality)
    quality = quality.replace("h.265", "hevc").replace("h265", "hevc").replace("x265", "hevc")
    quality = quality.replace("2160p", "4k").replace("uhd", "4k").replace("hevc-10bit", "hevc 10bit")
    return all(term in text for term in re.findall(r"[\w.-]+", quality))


def _filter_anime(items: list[MediaItem], filters: dict[str, Any], page: int) -> list[MediaItem]:
    """按星期、画质、字幕语言和排序条件截取 RSS 当前页。"""
    day = str(filters.get("day") or "").strip().casefold()
    lang = str(filters.get("subtitle_lang") or "").strip().casefold()
    language_tags = {
        "简繁双语内封": ("简繁双语",), "简繁双语": ("简繁双语",), "zh_dual": ("简繁双语",),
        "仅简体中文": ("简中",), "简体中文": ("简中",), "chs": ("简中",), "zh-cn": ("简中",),
        "繁体中文": ("繁中",), "cht": ("繁中",), "zh-tw": ("繁中",),
        "外挂 / 生肉 raw": ("外挂", "Raw"), "raw": ("Raw",), "en": ("英文",),
    }
    if day in ("completed", "完结", "完结合集"):
        items = [item for item in items if "完结" in item.quality_tags]
    elif _day_value(day) == "weekend":
        items = [item for item in items if item.day_of_week in ("sat", "sun", "weekend")]
    elif weekday := _day_value(day):
        items = [item for item in items if item.day_of_week == weekday]
    if lang and lang not in ("all", "全部字幕", "不限"):
        expected = language_tags.get(lang, (lang,))
        items = [item for item in items if any(tag in item.quality_tags for tag in expected)]
    items = [item for item in items if _quality_matches(item, filters.get("quality") or "")]
    if minimum := filters.get("min_seeders"):
        items = [item for item in items if item.seeders is not None and item.seeders >= minimum]
    sort = filters.get("sort")
    if sort in ("seeders", "seeders_desc", "做种数优先"):
        items.sort(key=lambda item: item.seeders if item.seeders is not None else -1, reverse=True)
    elif sort in ("latest", "date", "published_at", "最新发布时间"):
        items.sort(key=lambda item: item.published_at.timestamp() if item.published_at else float("-inf"), reverse=True)
    elif sort in ("size", "size_asc", "文件体积升序"):
        items.sort(key=lambda item: item.size_bytes if item.size_bytes is not None else float("inf"))
    start = (page - 1) * _PAGE_SIZE
    return items[start:start + _PAGE_SIZE]


def _snapshot_matches(title: str, query: str) -> bool:
    """离线快照只返回与检索词相关的样本。"""
    candidates = re.sub(r"[^\w]+", " ", title.casefold())
    return all(word in candidates for word in re.findall(r"\w+", query.casefold()))


def _anime_snapshot(
    provider: str,
    rows: tuple[tuple[str, str, str, int, str], ...],
    query: str,
    filters: dict[str, Any],
    page: int,
) -> list[MediaItem]:
    """将原型示例转换为带离线标记的动画搜索结果。"""
    items = []
    for identifier, title, size, seeders, day in rows:
        if _snapshot_matches(title, query):
            item = _anime_item(
                provider, f"offline-{identifier}", title, size_bytes=_rss_size(size),
                size_text=size, seeders=seeders, day=day,
            )
            item.metadata = MediaMetadata(subgroup=item.metadata.subgroup, is_fallback=True)
            items.append(item)
    return _filter_anime(items, filters, page)


_SNAPSHOT = (
    ("frieren", "[LoliHouse] 葬送的芙莉莲 / Sousou no Frieren - 01-28 [WebRip 1080p HEVC-10bit 简繁内封]", "14.6 GiB", 428, "fri"),
    ("bocchi", "[VCB-Studio] 孤独摇滚！ / Bocchi the Rock! [Ma10p_1080p][BDRip][FLAC]", "22.4 GiB", 276, "completed"),
)


class NyaaProvider(BaseProvider):
    """查询 Nyaa 的动画字幕分类。"""

    name = "nyaa"
    display_name = "Nyaa"
    supported_categories = [MediaCategory.ANIME]
    preferred_engine = EngineType.ARIA2

    async def search(
        self, query: str, filters: dict[str, Any], page: int, settings: AppSettings
    ) -> tuple[list[MediaItem], ProviderHealth]:
        """请求 Nyaa RSS，无法读取时提供离线快照。"""
        try:
            async with build_http_client(settings) as client:
                response = await client.get("https://nyaa.si/", params={"page": "rss", "c": "1_2", "q": query})
                response.raise_for_status()
            items = [item for node in _rss_items(response.content) if (item := self.parse_release(node, self.name))]
        except (httpx.HTTPError, ParseError, DefusedXmlException, ValueError):
            items = _anime_snapshot(self.name, _SNAPSHOT, query, filters, page)
            return items, ProviderHealth(ok=False, count=len(items), message="无法读取 Nyaa RSS，已切换至离线快照。请检查网络或代理设置")
        items = _filter_anime(items, filters, page)
        return items, ProviderHealth(ok=True, count=len(items))

    @staticmethod
    def parse_release(node: Element, source: str) -> MediaItem | None:
        """读取 Nyaa RSS 条目的做种数、体积和下载参数。"""
        title = _text(node, "title")
        info_hash = _text(node, "infoHash")
        magnet = _magnet(info_hash, title)
        link = _text(node, "link")
        torrent_url = _http_url(link) if urlsplit(link).path.endswith(".torrent") else None
        if not title or not (magnet or torrent_url):
            return None
        identifier = re.search(r"/(?:view|download)/(\d+)", _text(node, "guid") or link)
        size = _text(node, "size")
        return _anime_item(
            source, identifier[1] if identifier else info_hash.lower() or urlsplit(link).path.rsplit("/", 1)[-1],
            title, size_bytes=_rss_size(size), size_text=size, seeders=_nonnegative_int(_text(node, "seeders")),
            published_at=_published_at(_text(node, "pubDate")), day=_text(node, "dayOfWeek") or _text(node, "day"),
            payload=MediaDownloadPayload(magnet=magnet, torrent_url=torrent_url),
        )
