"""验证公开来源的分页、真实下载载荷与直播回放识别。"""

import base64
import json
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from app.config import Settings
from app.core.models import AppSettings, MediaCategory, StreamParseRequest
from app.main import create_app
from app.providers.archive import ArchiveProvider
from app.providers.audio.asmr_feeds import AsmrFeedProvider, CHANNELS, PODCASTS
from app.providers.audio.bandcamp import BandcampProvider
from app.providers.audio.nyaa_audio import NyaaAudioProvider
from app.providers.movie.catalogs import BlenderProvider, YtsProvider
from app.providers.streaming.sniffer import StreamSniffer
from app.providers.torrent_feeds import bt_hash
from test_core_api import open_api, set_download_settings, wait_for_task

pytestmark = pytest.mark.asyncio
SETTINGS = AppSettings()


async def test_discover_cursor_pages_and_end(respx_mock):
    """首页和下一页使用不同游标，连续翻页不重复请求已缓存的页面。"""
    def batch(request):
        cursor = json.loads(request.content)["cursor"]
        return httpx.Response(200, json={"results": [{"title": cursor, "itemUrl": "https://test.bandcamp.com/album/" + cursor}],
                                         "cursor": "next" if cursor == "*" else None})

    route = respx_mock.post("https://bandcamp.com/api/discover/1/discover_web").mock(side_effect=batch)
    source = BandcampProvider()
    for page, titles in [(1, ["*"]), (2, ["next"]), (3, []), (1, ["*"])]:
        items, health = await source.search("", {}, page, SETTINGS)
        assert [item.title for item in items] == titles and health.ok
    assert route.call_count == 2


async def test_nyaa_audio_pages_share_one_rss(respx_mock, monkeypatch):
    """Nyaa 的整份 RSS 本地分页，第二页从第 25 条开始。"""
    entries = "".join(f"<item><title>专辑 {i}</title><link>https://nyaa.si/download/{i}.torrent</link></item>" for i in range(26))
    route = respx_mock.get("https://nyaa.si/").respond(text=f"<rss><channel>{entries}</channel></rss>")
    monkeypatch.setattr("app.providers.audio.nyaa_audio._fill_covers", AsyncMock())
    source = NyaaAudioProvider()
    first, _ = await source.search("", {}, 1, SETTINGS)
    second, _ = await source.search("", {}, 2, SETTINGS)
    assert len(first) == 24 and [i.title for i in second] == ["专辑 24", "专辑 25"]
    assert route.call_count == 1


@pytest.mark.parametrize(("state", "title", "label", "asmr"), [
    ("was_live", "【ASMR】耳かき", "YouTube · 直播回放", True),
    ("is_live", "今日新闻", "YouTube · 正在直播", False),
    ("is_upcoming", "明天开播", "YouTube · 预约直播", False),
    (None, "今日新闻", "YouTube", False),
])
async def test_shared_live_link(monkeypatch, state, title, label, asmr):
    """同一种分享路径可指向回放、直播或预约，只按真实元数据判断状态与 ASMR。"""
    reader = AsyncMock(return_value={"title": title, "channel": "Rica Ch. / 花宮莉歌", "duration": 4530, "live_status": state})
    monkeypatch.setattr("app.providers.streaming.sniffer.ytdlp_info", reader)
    service = StreamSniffer()
    url = "https://www.youtube.com/live/EiCPf_Jht9w?si=example"
    canonical = "https://www.youtube.com/watch?v=EiCPf_Jht9w"
    sniff = await service.sniff("分享 " + url, SETTINGS)
    parsed = await service.parse(StreamParseRequest(url=url), SETTINGS)
    assert sniff.normalized_url == parsed.url == canonical and sniff.code == "EiCPf_Jht9w"
    assert (parsed.platform_tag, parsed.is_asmr_hint, parsed.duration_text) == (label, asmr, "01:15:30")
    assert reader.await_args.args[0] == canonical


async def test_author_feed_and_partial_failure(respx_mock):
    """混合内容频道仅展示 ASMR，另一份订阅失败时仍能使用健康源。"""
    feed = "https://www.youtube.com/feeds/videos.xml"
    rica = "UCz4jhqrCfthF8NnldZeK_rw"
    for channel in CHANNELS:
        route = respx_mock.get(feed, params={"channel_id": channel})
        if channel != rica:
            route.respond(403)
            continue
        entries = "".join(f"<entry><yt:videoId>{vid}</yt:videoId><yt:channelId>{owner}</yt:channelId>"
                          f"<title>{title}</title><author><name>花宮莉歌</name></author></entry>"
                          for vid, owner, title in [("EiCPf_Jht9w", rica, "ASMR 耳かき"),
                          ("ABCDEFGHIJK", rica, "普通游戏回顾"), ("12345678901", "他人", "ASMR")])
        route.respond(text=f'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="urn:yt">{entries}</feed>')
    items, health = await AsmrFeedProvider("youtube_channels").search("花宮", {"subtype": "asmr"}, 1, SETTINGS)
    assert health.ok and "403" in health.message
    assert [i.download_payload.url for i in items] == ["https://www.youtube.com/watch?v=EiCPf_Jht9w"]


async def test_podcast_download_and_archive(tmp_path, respx_mock):
    """从前端使用的搜索回执建任务，通过 HTTP 引擎下载附件并归档。"""
    config = Settings(data_dir=tmp_path, session_token="")
    app = create_app(config)
    media = "https://audio.example.org/episodes/12"
    for key, url in PODCASTS.items():
        rss = f'<item><title>雨夜/助眠</title><guid>ep12</guid><enclosure type="audio/mpeg" url="{media}"/></item>'
        respx_mock.get(url).respond(text=f"<rss><channel><title>雨声</title>{rss if key == '1459683796' else ''}</channel></rss>")
    respx_mock.get(media).respond(content=b"ID3-audio", headers={"Content-Type": "audio/mpeg"})
    async with open_api(app) as client:
        await set_download_settings(client, config)
        params = {"category": "audio", "subtype": "asmr", "provider": "podcasts"}
        data = (await client.get("/api/search", params=params)).raise_for_status().json()
        item, = data["items"]
        assert item["download_payload"]["filename"] == "雨夜_助眠.mp3"
        assert not (await client.get("/api/search", params={**params, "has_lrc_only": True})).json()["items"]
        task = (await client.post("/api/tasks", json={"title": item["title"], "category": "audio", "subtype": "asmr",
                 "provider": "podcasts", "engine": item["preferred_engine"], "payload": item["download_payload"]})).raise_for_status().json()
        complete = await wait_for_task(client, task["id"], "completed")
        path = Path(complete["save_path"])
        assert "ASMR" in path.parts and next(path.rglob("*.mp3"), path).read_bytes() == b"ID3-audio"


async def test_archive_files_and_blender_download_permission(respx_mock):
    """公开片目只暴露普通媒体文件，尊重条目和频道的下载权限。"""
    respx_mock.get("https://archive.org/advancedsearch.php").respond(json={"response": {"docs": [{"identifier": "feature"}]}})
    respx_mock.get("https://archive.org/metadata/feature").respond(json={
        "metadata": {"title": "公开影片"}, "files": [{"name": "../skip.mp4"}, {"name": "locked.mp4", "private": "true"},
                                                {"name": "Open Movie.mp4", "size": "1024"}]})
    archive, health = await ArchiveProvider(MediaCategory.MOVIE).search("", {}, 1, SETTINGS)
    assert health.ok and archive[0].download_payload.url == "https://archive.org/download/feature/Open%20Movie.mp4"
    base = "https://video.blender.org"
    respx_mock.get(base + "/api/v1/search/videos").respond(json={"data": [{"uuid": "abc", "channel": {"name": "blender_open_movies"}}]})
    respx_mock.get(base + "/api/v1/videos/abc").respond(json={"downloadEnabled": False, "files": [{"fileUrl": base + "/x.mp4"}]})
    blender, health = await BlenderProvider().search("片名", {}, 1, SETTINGS)
    assert health.ok and not blender


async def test_yts_verification_stops_and_hash_normalization(respx_mock):
    """新官方端点要求验证时上报状态（不重复请求备镜），磁链编码不同仍能识别同一种子。"""
    respx_mock.get("https://movies-api.accel.li/api/v2/list_movies.json").respond(403)
    backup = respx_mock.get("https://yts.rs/api/v2/list_movies.json")
    items, health = await YtsProvider().search("影片", {}, 1, SETTINGS)
    assert not items and not health.ok and "403" in health.message and not backup.called
    digest = bytes.fromhex("ab" * 20)
    assert bt_hash("magnet:?xt=urn:btih:" + base64.b32encode(digest).decode()) == digest.hex()
