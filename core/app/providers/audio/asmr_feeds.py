"""ASMR 创作者频道、动态 iTunes 播客搜索与公开订阅。"""

from itertools import zip_longest

from defusedxml import ElementTree

from app.config import sanitize_filename
from app.core.models import AudioSubtype, EngineType, MediaCategory, MediaItem
from app.providers.anime.nyaa import _published_at, _text
from app.providers.audio import http_url, item_id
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
_ITUNES_SEARCH = "https://itunes.apple.com/search"


class AsmrFeedProvider(CatalogProvider):
    supported_categories = [MediaCategory.AUDIO]
    audio_subtypes = (AudioSubtype.ASMR,)

    def __init__(self, name, cache=None):
        """分别注册视频频道和可动态检索的全网播客音频。"""
        super().__init__(cache)
        self.name = name
        self.video = name == "youtube_channels"
        self.display_name = "YouTube 频道" if self.video else "播客发现"
        self.preferred_engine = EngineType.YTDLP if self.video else EngineType.HTTP_TREE

    async def fetch(self, reader, query, filters, page):
        """视频频道读公开订阅；播客在有关键词时通过 iTunes Podcasts API 动态搜全网 feedUrl。"""
        if self.video:
            feeds = await reader.gather(self._channel(reader, key) for key in CHANNELS)
            words = [w for w in query.casefold().split() if w != "asmr"]
            items = [
                item
                for group in zip_longest(*feeds)
                for item in group
                if item and all(word in (item.title + " " + item.subtitle).casefold() for word in words)
            ]
        else:
            dynamic_feeds = await self._discover_podcasts(reader, query) if query else {}
            target_feeds = dynamic_feeds or PODCASTS
            feeds = await reader.gather(self._podcast(reader, key, url) for key, url in target_feeds.items())
            if dynamic_feeds:
                items = [item for group in zip_longest(*feeds) for item in group if item]
            else:
                words = [w for w in query.casefold().split() if w != "asmr"]
                items = [
                    item
                    for group in zip_longest(*feeds)
                    for item in group
                    if item and all(word in (item.title + " " + item.subtitle).casefold() for word in words)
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
        for row in channel.findall("{*}item")[:15]:
            enc = row.find("{*}enclosure")
            title = _text(row, "title")
            if enc is None or not title:
                continue
            ext = formats.get(enc.get("type", "").partition(";")[0].lower())
            media = http_url(url, enc.get("url"))
            if not ext or not media:
                continue
            identity = item_id(self.name, key + "/" + (_text(row, "guid") or media))
            items.append(MediaItem(
                id=identity, provider=self.name, category=MediaCategory.AUDIO, subtype=AudioSubtype.ASMR,
                title=title, subtitle=show, cover_url=cover, published_at=_published_at(_text(row, "pubDate")),
                metadata={"artist": show, "formats": [ext.upper()]}, preferred_engine=self.preferred_engine,
                download_payload={"url": media, "filename": sanitize_filename(title) + "." + ext},
            ))
        return items
