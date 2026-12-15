"""检索 YouTube Music 的歌曲分类和区域音乐榜单。"""

import re
from datetime import UTC, datetime

from app.core.models import AudioSubtype, EngineType, MediaCategory, MediaItem
from app.providers.audio import SourceUnavailable, item_id
from app.providers.public_catalog import CatalogProvider, audio_matches, page_items
from app.providers.streaming.sniffer import YOUTUBE_VIDEO_ID


def _values(node, key):
    """遍历音乐目录的区块及延续页，读取指定组件。"""
    if isinstance(node, dict):
        for name, child in node.items():
            if name == key:
                yield child
            else:
                yield from _values(child, key)
    elif isinstance(node, list):
        for child in node:
            yield from _values(child, key)


class YoutubeMusicProvider(CatalogProvider):
    name = "youtube_music"
    display_name = "YouTube Music"
    supported_categories = [MediaCategory.AUDIO]
    audio_subtypes = (AudioSubtype.ALBUM, AudioSubtype.SINGLE)
    preferred_engine = EngineType.YTDLP

    async def _request(self, reader, endpoint, body, continuation=""):
        """通过匿名音乐客户端读取歌曲、榜单或下一页。"""
        version = datetime.now(UTC).strftime("1.%Y%m%d.01.00")
        context = {"client": {"clientName": "WEB_REMIX", "clientVersion": version, "hl": "en"}}
        url = "https://music.youtube.com/youtubei/v1/" + endpoint
        if continuation:
            body = {"continuation": continuation}
        data = (await reader.post(url, {"context": context, **body})).json()
        if not any(key in data for key in ("contents", "continuationContents", "onResponseReceivedActions")):
            raise SourceUnavailable("YouTube Music 暂未开放这份目录，请检查当前网络或稍后重试")
        return data

    async def fetch(self, reader, query, filters, page):
        """关键词只检索歌曲，无关键词时打开当前地区的官方音乐榜单。"""
        if query:
            if page > 10:
                return []
            data = await self._request(reader, "search", {"query": query, "params": "EgWKAQIIAWoKEAkQChAFEAMQBA=="})
            seen = set()
            for _ in range(1, page):
                token = next(_values(data, "nextContinuationData"), {}).get("continuation")
                if not token or token in seen:
                    return []
                seen.add(token)
                data = await self._request(reader, "search", {}, token)
        else:
            charts = await self._request(reader, "browse", {"browseId": "FEmusic_charts"})
            playlists = []
            for card in _values(charts, "musicTwoRowItemRenderer"):
                browse_id = card.get("navigationEndpoint", {}).get("browseEndpoint", {}).get("browseId", "")
                if browse_id.startswith("VL"):
                    title = " ".join(_values(card.get("title"), "text"))
                    playlists.append((title, browse_id))
            if not playlists:
                raise SourceUnavailable("YouTube Music 暂未提供此地区的音乐榜单，可输入歌手或曲名搜索")
            chart = next((key for title, key in playlists if "daily top music" in title.lower()), playlists[0][1])
            data = await self._request(reader, "browse", {"browseId": chart})
        items = {}
        for row in _values(data, "musicResponsiveListItemRenderer"):
            item = self._track(row)
            if item and audio_matches(filters, item.title + " " + item.subtitle):
                items[item.id] = item
        return list(items.values()) if query else page_items(list(items.values()), page, 20)

    def _track(self, row):
        """从歌曲行提取稳定视频编号、艺人、时长和封面。"""
        video = (row.get("playlistItemData") or {}).get("videoId", "")
        columns = [col.get("musicResponsiveListItemFlexColumnRenderer", {}).get("text", {}).get("runs", [])
                   for col in row.get("flexColumns", [])]
        if not YOUTUBE_VIDEO_ID.fullmatch(video) or not columns or not columns[0]:
            return None
        title = columns[0][0].get("text")
        if not title:
            return None
        platform_only = row.get("musicItemRendererDisplayPolicy") == "MUSIC_ITEM_RENDERER_DISPLAY_POLICY_GREY_OUT"
        artists = []
        for column in columns[1:]:
            for run in column:
                browse = run.get("navigationEndpoint", {}).get("browseEndpoint", {})
                if browse.get("browseId", "").startswith("UC") and run.get("text"):
                    artists.append(run["text"])
        duration = next((value for value in _values([columns, row.get("fixedColumns")], "text")
                         if isinstance(value, str) and re.fullmatch(r"(?:\d+:)?\d+:\d{2}", value)), None)
        covers = next(_values(row.get("thumbnail"), "thumbnails"), [])
        raw_cover = covers[-1].get("url") if covers else None
        if isinstance(raw_cover, str) and "googleusercontent.com" in raw_cover:
            raw_cover = re.sub(r"=w\d+-h\d+[^&]*", "=w544-h544-l90-rj", raw_cover)
        url = "https://music.youtube.com/watch?v=" + video
        artist = "、".join(dict.fromkeys(artists))
        return MediaItem(id=item_id(self.name, video), provider=self.name, category=MediaCategory.AUDIO,
                         subtype=AudioSubtype.SINGLE, title=title, subtitle=artist, preferred_engine=self.preferred_engine,
                         cover_url=raw_cover, quality_tags=["单曲"],
                         metadata={"artist": artist, "duration_text": duration, "source_url": url,
                                   "access_mode": "platform" if platform_only else "download"},
                         download_payload={} if platform_only else {"url": url})
