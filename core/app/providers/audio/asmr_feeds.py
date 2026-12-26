"""ASMR 创作者频道、动态 iTunes 播客搜索与公开订阅。"""

import re
from itertools import zip_longest
from urllib.parse import urlsplit

from defusedxml import ElementTree

from app.config import sanitize_filename
from app.core.models import AudioSubtype, EngineType, MediaCategory, MediaItem
from app.providers.anime.nyaa import _published_at, _text
from app.providers.audio import duration_text, http_url, item_id
from app.providers.public_catalog import CatalogProvider, page_items
from app.providers.streaming.sniffer import YOUTUBE_VIDEO_ID, has_asmr_hint

CHANNELS = {
    "UCDH70xAv1bBeaCt5Cc7a96A": "ASMR Bakery",
    "UCue0AhOm8SARARIcT-0mE1w": "Hatomugi ASMR",
    "UCz4jhqrCfthF8NnldZeK_rw": "Rica Ch. / 花宮莉歌",
    "UCE6acMV3m35znLcf0JGNn7Q": "Gibi ASMR",
    "UC6VLBHsXtXtEMA3HpwAM2Rw": "benio店長 / ASMR屋さん",
    "UCKpo1mAxgGLG6X4-EuhzaPw": "Coromo ASMR",
}
PODCASTS = {
    "1459683796": "https://www.spreaker.com/show/5347561/episodes/feed",
    "1496315862": "https://www.carnation.jp/archives/category/forsleep/feed/podcast",
}
# 按节目固定公开订阅，沿用播客目录的节目编号，避免依赖实时检索排名。
ASMR_FEEDS = {
    "ximalaya_asmr": ("喜马拉雅 ASMR", {
        "1748928079": "https://www.ximalaya.com/album/81988998.xml",
        "6795923546": "https://www.ximalaya.com/album/126218494.xml",
    }),
    "firstory_asmr": ("Firstory ASMR", {
        "1595781731": "https://feed.firstory.me/rss/user/ckvkq86621hms0995ph3hl7sx",
        "1567737918": "https://feed.firstory.me/rss/user/ckobm0jwi48j40828ygkglaee",
    }),
    "asmr_jp": ("日语 ASMR", {
        "1561785730": "https://anchor.fm/s/50cc6384/podcast/rss",
        "1724061892": "https://anchor.fm/s/f0152e80/podcast/rss",
        "1653736339": "https://anchor.fm/s/ca71125c/podcast/rss",
    }),
    "asmr_en": ("英语 ASMR", {
        "1508050037": "https://anchor.fm/s/1c698c20/podcast/rss",
        "1596046279": "https://anchor.fm/s/74a37e78/podcast/rss",
    }),
}
_TRIGGERS = (
    ("掏耳", "采耳", "採耳", "耳かき", "耳掻き", "ear cleaning"),
    ("低语", "低語", "轻语", "輕語", "耳语", "耳語", "囁き", "ささやき", "whisper"),
    ("敲击", "敲擊", "タッピング", "tapping"),
    ("键盘", "鍵盤", "打字", "キーボード", "typing", "keyboard"),
)
_ALIASES = {word: group for group in _TRIGGERS for word in group}
_ITUNES_SEARCH = "https://itunes.apple.com/search"


def asmr_matches(query: str, text: str) -> bool:
    """在作品标题和创作者中匹配关键词，兼容常用触发音的中日英称呼。"""
    text = text.casefold()
    return all(
        any(alias in text for alias in _ALIASES.get(word, (word,)))
        for word in query.casefold().split() if word != "asmr"
    )


def _duration(value: str) -> str | None:
    """兼容公开订阅中使用的秒数、分秒和时分秒。"""
    if not re.fullmatch(r"[0-9]{1,6}(?::[0-5][0-9]){0,2}", value):
        return None
    seconds = 0
    for part in value.split(":"):
        seconds = seconds * 60 + int(part)
    return duration_text(seconds)


class AsmrFeedProvider(CatalogProvider):
    supported_categories = [MediaCategory.AUDIO]
    audio_subtypes = (AudioSubtype.ASMR,)

    def __init__(self, name, cache=None):
        """分别注册视频频道、精选音声订阅与可动态检索的播客。"""
        super().__init__(cache)
        self.name = name
        self.video = name == "youtube_channels"
        self.display_name, self.feeds = ASMR_FEEDS.get(name, ("YouTube 频道" if self.video else "播客发现", {}))
        self.preferred_engine = EngineType.YTDLP if self.video else EngineType.HTTP_TREE

    async def fetch(self, reader, query, filters, page):
        """交错展示各节目，在完整精选目录上筛选和分页。"""
        dynamic_feeds = {}
        if self.video:
            feeds = await reader.gather(self._channel(reader, key) for key in CHANNELS)
        else:
            if query and not self.feeds:
                dynamic_feeds = await self._discover_podcasts(reader, query)
            target_feeds = self.feeds or dynamic_feeds or PODCASTS
            feeds = await reader.gather(self._podcast(reader, key, url) for key, url in target_feeds.items())
        items = [
            item for group in zip_longest(*feeds) for item in group
            if item and (dynamic_feeds or asmr_matches(query, f"{item.title} {item.subtitle}"))
        ]
        if filters.get("sort") in ("最新发布时间", "最新发布", "最新上架", "published_at"):
            items.sort(key=lambda item: item.published_at.timestamp() if item.published_at else 0, reverse=True)
        return page_items(items, page)

    async def _discover_podcasts(self, reader, query: str) -> dict[str, str]:
        """调用 iTunes Podcasts Search API 动态获取匹配播客的 RSS feedUrl。"""
        resp = await reader.get(_ITUNES_SEARCH, {"term": query, "entity": "podcast", "limit": 8})
        rows = resp.json().get("results") or []
        discovered: dict[str, str] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            feed_url = http_url(_ITUNES_SEARCH, row.get("feedUrl"))
            cid = str(row.get("collectionId") or row.get("trackId") or "").strip()
            if feed_url and cid and cid not in discovered:
                discovered[cid] = feed_url
            if len(discovered) >= 5:
                break
        return discovered

    async def _channel(self, reader, key):
        """按频道 ID 核验视频来源，只采信作品和频道元数据中的 ASMR 线索。"""
        response = await reader.get("https://www.youtube.com/feeds/videos.xml", {"channel_id": key})
        root = ElementTree.fromstring(response.content)
        if not root.tag.endswith("}feed"):
            raise ValueError("YouTube 频道订阅响应无效")
        items = []
        for entry in root.findall("{*}entry"):
            vid, title = _text(entry, "videoId"), _text(entry, "title")
            if not YOUTUBE_VIDEO_ID.fullmatch(vid) or _text(entry, "channelId") != key or not title:
                continue
            creator = entry.findtext("{*}author/{*}name") or CHANNELS[key]
            description = entry.findtext("{*}group/{*}description") or ""
            if not has_asmr_hint({"title": title, "channel": creator, "description": description}):
                continue
            items.append(MediaItem(
                id=item_id("youtube", vid), provider=self.name, category=MediaCategory.AUDIO,
                subtype=AudioSubtype.ASMR, title=title, subtitle=creator, metadata={"artist": creator},
                cover_url=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", published_at=_published_at(_text(entry, "published")),
                preferred_engine=self.preferred_engine, download_payload={"url": f"https://www.youtube.com/watch?v={vid}"},
            ))
        return items

    async def _podcast(self, reader, key, url):
        """给每一期保留发布者的音频附件，文件后缀按真实媒体类型生成。"""
        response = await reader.get(url)
        channel = ElementTree.fromstring(response.content).find("{*}channel")
        if channel is None:
            raise ValueError("播客缺少 RSS 频道")
        show = _text(channel, "title")
        img = channel.find("{http://www.itunes.com/dtds/podcast-1.0.dtd}image")
        cover = http_url(url, img.get("href") if img is not None else channel.findtext("image/url"))
        formats = {
            "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/mp4": "m4a", "audio/x-m4a": "m4a",
            "audio/ogg": "ogg", "audio/flac": "flac", "audio/aac": "aac",
        }
        items = []
        seen = set()
        rows = channel.findall("{*}item")
        if not self.feeds:
            rows = rows[:15]
        for row in rows:
            enc = row.find("{*}enclosure")
            title = _text(row, "title")
            if enc is None or not title:
                continue
            ext = formats.get(enc.get("type", "").partition(";")[0].lower())
            media = http_url(url, enc.get("url"))
            if not ext or not media or (self.feeds and not media.startswith("https://")):
                continue
            identity = item_id(self.name, key + "/" + (_text(row, "guid") or media))
            if identity in seen:
                continue
            seen.add(identity)
            # 双后缀的格式到落盘时再确认。订阅标称长度可能是转码前的大小，以 HTTP 响应为准。
            ambiguous = self.name == "ximalaya_asmr" and urlsplit(media).path.lower().endswith(".mp3.m4a")
            filename = sanitize_filename(title[:80] if self.feeds else title)
            if self.feeds:
                filename += f" [{identity[-8:]}]"
            episode = _text(row, "episode")
            items.append(MediaItem(
                id=identity, provider=self.name, category=MediaCategory.AUDIO, subtype=AudioSubtype.ASMR,
                title=title, subtitle=show, cover_url=cover, published_at=_published_at(_text(row, "pubDate")),
                metadata={"artist": show, "formats": [] if ambiguous else [ext.upper()],
                          "language": _text(channel, "language") or None,
                          "episode": int(episode) if episode and episode.isdecimal() and len(episode) < 9 else None,
                          "duration_text": _duration(_text(row, "duration"))},
                preferred_engine=self.preferred_engine,
                download_payload={"url": media, "filename": f"{filename}.{ext}"},
            ))
        return items
