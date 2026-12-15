"""验证公开音乐权限、目录翻页和文件库的实际下载交接。"""

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.core.models import AppSettings, MediaCategory
from app.main import create_app
from app.providers.audio.chinese_music import ChineseMusicProvider, resolve_music_file
from app.providers.audio.youtube_music import YoutubeMusicProvider
from app.providers.audio import SourceUnavailable
from app.providers.cloud.link_parser import extract_links
from app.providers.cloud.public_libraries import PublicLibraryDriver
from app.providers.cloud.transport import CloudError
from app.providers.torrent_feeds import AnimeFeedProvider
from test_core_api import open_api, set_download_settings, wait_for_task

pytestmark = pytest.mark.asyncio


async def test_netease_task_refreshes_url_and_excludes_preview(tmp_path, respx_mock):
    """同名曲目的权限独立，实际任务使用重新签发的地址。"""
    base = "https://music.163.com/api/"
    cdn = "https://m1.music.126.net/"
    respx_mock.get(base + "search/get").respond(json={"code": 200, "result": {
        "songs": [{"id": i, "name": "同名歌曲"} for i in (11, 12, 13)]}})
    respx_mock.get(base + "v3/song/detail").respond(json={
        "code": 200,
        "songs": [{"id": 11, "al": {"picUrl": "http://p1.music.126.net/demo/cover.jpg"}}],
        "privileges": [{"id": i, "st": 0, "dl": 128000 if i != 13 else 0} for i in (11, 12, 13)],
    })

    def player(request):
        """每次请求签发不同链接，第二首仅有试听权限。"""
        ids = json.loads(request.url.params["ids"])
        suffix = "new.mp3" if ids == [11] else "old.mp3"
        return httpx.Response(200, json={"code": 200, "data": [
            {"id": i, "code": 200, "type": "mp3", "url": cdn + suffix, "freeTrialInfo": {"end": 30} if i == 12 else None}
            for i in ids]})

    respx_mock.get(base + "song/enhance/player/url").mock(side_effect=player)
    respx_mock.get(cdn + "new.mp3").respond(content=b"ID3-track", headers={"content-type": "audio/mpeg"})
    config = Settings(data_dir=tmp_path, session_token="")
    async with open_api(create_app(config)) as api:
        await set_download_settings(api, config)
        results = (await api.get("/api/search", params={
            "category": "audio", "subtype": "album", "q": "歌曲", "provider": "netease"})).json()["items"]
        assert [r["metadata"]["access_mode"] for r in results] == ["download", "preview", "platform"]
        assert all(not any(r["download_payload"].values()) for r in results[1:])
        from urllib.parse import unquote
        row = results[0]
        assert "p1.music.126.net/demo/cover.jpg?param=400y400" in unquote(row["cover_url"] or "")
        assert row["download_payload"]["music_id"] == "11" and not row["download_payload"]["url"]
        task = (await api.post("/api/tasks", json={
            "title": row["title"], "category": "audio", "subtype": "single", "provider": "netease",
            "engine": "http_tree", "payload": row["download_payload"]})).raise_for_status().json()
        saved = Path((await wait_for_task(api, task["id"], "completed"))["save_path"])
        assert "[11]" in saved.stem and saved.read_bytes() == b"ID3-track"


async def test_qq_chart_reuses_all_pages_and_rechecks_download(respx_mock):
    """分页复用一次榜单，付费或后来撤销权限的曲目不能触发下载。"""
    items = [{"data": {"songmid": f"mid{i}", "songname": f"歌 {i}", "pay": {"payplay": 0, "paydownload": int(i != 0)}}}
             for i in range(26)]
    chart = respx_mock.get("https://c.y.qq.com/v8/fcg-bin/fcg_v8_toplist_cp.fcg").respond(json={"code": 0, "songlist": items})

    def rpc(request):
        """目录允许第一首，下载时官网已收回该版本权限。"""
        query = json.loads(request.url.params["data"])["request"]
        if query["method"] == "CgiGetVkey":
            assert query["param"]["songmid"] == ["mid0"]
            data = {"sip": ["https://stream.qqmusic.qq.com/"], "midurlinfo": [{"result": 0, "purl": "song.m4a", "songmid": "mid0"}]}
        else:
            data = {"track_info": {"mid": "mid0", "pay": {"pay_play": 0, "pay_down": 1}}}
        return httpx.Response(200, json={"code": 0, "request": {"code": 0, "data": data}})

    respx_mock.get("https://u.y.qq.com/cgi-bin/musicu.fcg").mock(side_effect=rpc)
    provider = ChineseMusicProvider("qqmusic")
    (one, _), (two, _) = await asyncio.gather(*(provider.search("", {}, page, AppSettings()) for page in (1, 2)))
    assert chart.call_count == 1 and len(one) == 20 and len(two) == 6 and one[0].metadata.access_mode == "download"
    assert not ({item.id for item in one} & {item.id for item in two})
    assert two[0].metadata.access_mode == "platform"
    async with httpx.AsyncClient() as client:
        with pytest.raises(SourceUnavailable, match="未提供公开下载"):
            await resolve_music_file(client, "qqmusic", "mid0", "歌曲")


async def test_youtube_music_continuation_and_stable_song_links(respx_mock):
    """下一页沿用歌曲结果的延续标识，保留独立的音乐链接。"""
    def page(request):
        """模拟音乐服务的两种分页响应。"""
        body = json.loads(request.content)
        first = "query" in body
        if not first:
            assert body["continuation"] == "next"
        row = {
            "playlistItemData": {"videoId": "abcdefghijk" if first else "zyxwvutsrqp"},
            "thumbnail": {"musicThumbnailRenderer": {"thumbnail": {"thumbnails": [
                {"url": "https://lh3.googleusercontent.com/demo=w120-h120-s-l90-rj"}
            ]}}},
            "flexColumns": [{"musicResponsiveListItemFlexColumnRenderer": {"text": {"runs": [{"text": "单曲"}]}}}],
        }
        block = {"contents": [{"musicResponsiveListItemRenderer": row}]}
        if first:
            block["continuations"] = [{"nextContinuationData": {"continuation": "next"}}]
        return httpx.Response(200, json={"contents" if first else "continuationContents": block})

    route = respx_mock.post("https://music.youtube.com/youtubei/v1/search").mock(side_effect=page)
    provider = YoutubeMusicProvider()
    for number, vid in [(1, "abcdefghijk"), (2, "zyxwvutsrqp"), (3, None)]:
        items, status = await provider.search("曲", {"subtype": "single"}, number, AppSettings())
        assert status.ok
        assert [i.download_payload.url for i in items] == (["https://music.youtube.com/watch?v=" + vid] if vid else [])
    assert route.call_count == 2


async def test_youtube_music_restricted_track_has_official_account_entry(respx_mock):
    """保留目录中受限的曲目，准确交接官网账号并隐藏公开提取操作。"""
    row = {"playlistItemData": {"videoId": "abcdefghijk"},
           "musicItemRendererDisplayPolicy": "MUSIC_ITEM_RENDERER_DISPLAY_POLICY_GREY_OUT",
           "flexColumns": [{"musicResponsiveListItemFlexColumnRenderer": {"text": {"runs": [{"text": "受限曲目"}]}}}]}
    respx_mock.post("https://music.youtube.com/youtubei/v1/search").respond(json={
        "contents": [{"musicResponsiveListItemRenderer": row}]})
    items, status = await YoutubeMusicProvider().search("曲", {"subtype": "single"}, 1, AppSettings())
    track, = items
    assert status.ok and track.metadata.access_mode == "platform"
    assert track.metadata.source_url == "https://music.youtube.com/watch?v=abcdefghijk"
    assert not any(track.download_payload.model_dump().values())


async def test_tokyo_ignores_webpages_and_queries_history(respx_mock):
    """即使详情页排在种子之前也只交接真正的附件。"""
    url = "https://www.tokyotosho.info/rss.php?filter=1"
    route = respx_mock.get("https://www.tokyotosho.info/rss.php").respond(text="""<rss><channel>
      <item><title>历史番剧</title><link>https://nyaa.si/view/233</link></item>
      <item><title>历史番剧</title><link>https://nyaa.si/download/233.torrent</link></item></channel></rss>""")
    items, status = await AnimeFeedProvider("tokyotosho", "Tokyo Toshokan", url, MediaCategory.ANIME).search("历史", {}, 1, AppSettings())
    assert route.calls.last.request.url.params["terms"] == "历史" and status.ok
    assert [i.download_payload.torrent_url for i in items] == ["https://nyaa.si/download/233.torrent"]


async def test_dmhy_ignores_1byte_placeholder_size(respx_mock):
    """动漫花园缺省 length=1 不应展示为 1 B。"""
    url = "https://share.dmhy.org/topics/rss/sort_id/2/rss.xml"
    respx_mock.get("https://share.dmhy.org/topics/rss/sort_id/2/rss.xml").respond(text="""<rss><channel>
      <item><title>[Test] Demo - 01</title><enclosure url="magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567" length="1"/></item>
    </channel></rss>""")
    items, status = await AnimeFeedProvider("dmhy", "动漫花园", url, MediaCategory.ANIME).search("", {}, 1, AppSettings())
    assert status.ok and len(items) == 1
    assert items[0].size_bytes is None and items[0].size_text == ""


async def test_youtube_music_upgrades_cover_resolution(respx_mock):
    """YouTube Music 的 120px 缩略图自动升级为 544px 高清封面。"""
    row = {
        "playlistItemData": {"videoId": "abcdefghijk"},
        "thumbnail": {"musicThumbnailRenderer": {"thumbnail": {"thumbnails": [
            {"url": "https://lh3.googleusercontent.com/abc=w120-h120-s-l90-rj"}
        ]}}},
        "flexColumns": [{"musicResponsiveListItemFlexColumnRenderer": {"text": {"runs": [{"text": "晴天"}]}}}],
    }
    respx_mock.post("https://music.youtube.com/youtubei/v1/search").respond(json={
        "contents": [{"musicResponsiveListItemRenderer": row}]
    })
    items, status = await YoutubeMusicProvider().search("晴天", {"subtype": "single"}, 1, AppSettings())
    assert status.ok and items[0].cover_url == "https://lh3.googleusercontent.com/abc=w544-h544-l90-rj"


async def test_public_libraries_hide_private_and_bind_file_to_share(respx_mock):
    """馆藏不公开的文件不可解析，数据集下载固定到当前提交。"""
    archive, hub = extract_links("https://archive.org/details/TestItem https://huggingface.co/datasets/org/test")
    respx_mock.get("https://archive.org/metadata/TestItem").respond(json={"metadata": {"title": "测试"}, "files": [
        {"name": "a/song.ogg", "size": "21"}, {"name": "a/paid.ogg", "private": "true"}, {"name": "../escape"}]})
    base, revision = "https://huggingface.co/api/datasets/org/test", "f" * 40
    respx_mock.get(base).respond(json={"id": "org/test", "sha": revision, "gated": False})
    respx_mock.get(base + "/tree/" + revision).respond(json=[{"type": "file", "path": "说明.md", "size": 8}])
    async with httpx.AsyncClient() as client:
        driver = PublicLibraryDriver(client)
        assert [(r.name, r.is_dir) for r in (await driver.parse(archive, "")).items] == [("a", True)]
        song, = (await driver.parse(archive, "a")).items
        assert (await driver.resolve(archive, song)).download_url == "https://archive.org/download/TestItem/a/song.ogg"
        with pytest.raises(CloudError, match="不再公开"):
            await driver.resolve(archive, song.model_copy(update={"id": "a/paid.ogg"}))
        doc, = (await driver.parse(hub, "")).items
        assert (await driver.resolve(hub, doc)).download_url.endswith("/" + revision + "/%E8%AF%B4%E6%98%8E.md")
        respx_mock.get(base).respond(json={"id": "org/test", "sha": revision, "gated": "manual"})
        with pytest.raises(CloudError, match="权限"):
            await driver.resolve(hub, doc)
