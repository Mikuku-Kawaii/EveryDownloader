"""音频搜索、ASMR 文件树与流媒体解析的离线验收。"""

import asyncio
import json
import os
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from app.config import Settings
from app.core.models import AppSettings, AsmrNodeKind, AudioSubtype, EngineType, StreamParseRequest
from app.engines import manager
from app.engines.ytdlp_engine import YtDlpEngine
from app.main import create_app
from app.providers.audio import register_audio_providers
from app.providers.audio.asmr_feeds import ASMR_FEEDS
from app.providers.audio.japanese_asmr import CATALOG
from app.providers.audio.asmr_one import AsmrOneProvider, MIRRORS
from app.providers.audio.bandcamp import BandcampProvider
from app.providers.audio.khinsider import KhinsiderProvider
from app.providers.audio.nyaa_audio import NyaaAudioProvider
from app.providers.audio.slskd_search import SlskdSearchProvider
from app.providers.base import ProviderRegistry
from app.providers.streaming import StreamSniffer
from app.providers.streaming import sniffer

SETTINGS = AppSettings()
ASMR = {"subtype": AudioSubtype.ASMR}
WORK = {"id": 1184290, "title": "森林夜雨", "circle": {"name": "林间"},
        "vas": [{"name": "小雨"}], "duration": 3601, "has_subtitle": True}
YT_VIDEO = {"id": "a1B2c3D4e_5", "title": "雨夜耳语", "channel": "小雨", "duration": 602, "ie_key": "Youtube"}


@pytest.mark.asyncio
@pytest.mark.parametrize(("quality", "category"), [("无损 FLAC", "2_1"), ("有损 MP3", "2_2")])
async def test_nyaa_audio(respx_mock, quality, category):
    """校验分类、标题标签、容量、种子和磁力载荷。"""
    rss = """<rss xmlns:nyaa="https://nyaa.si/xmlns/nyaa"><channel><item>
      <title>森林 OST [FLAC 24-bit MP3 Booklet CUE]</title><guid>id42</guid>
      <link>https://nyaa.si/download/42.torrent</link><nyaa:seeders>26</nyaa:seeders>
      <nyaa:size>1.5 GiB</nyaa:size><nyaa:infoHash>aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</nyaa:infoHash>
      </item></channel></rss>"""
    route = respx_mock.get("https://nyaa.si/", params={"page": "rss", "q": "森林", "c": category}).respond(text=rss)
    respx_mock.get("https://itunes.apple.com/search").mock(side_effect=httpx.ConnectTimeout("离线"))
    items, status = await NyaaAudioProvider().search("森林", {"quality": quality}, 1, SETTINGS)
    assert route.called and status.ok and status.count == 1
    item = items[0]
    assert item.quality_tags == ["FLAC", "24bit", "MP3", "Booklet", "CUE"]
    assert item.size_bytes == 3 * 2**29 and item.seeders == 26
    assert item.subtype == AudioSubtype.OST and item.preferred_engine == EngineType.ARIA2
    assert item.download_payload.magnet.endswith("a" * 40)
    assert item.download_payload.torrent_url == "https://nyaa.si/download/42.torrent"


@pytest.mark.asyncio
async def test_khinsider_tree(respx_mock):
    """KHInsider 默认熔断降级避免 400 次请求风暴，单次探针可检测 CF 403。"""
    items, status = await KhinsiderProvider().search("森林", {}, 1, SETTINGS)
    assert items == [] and not status.ok and status.count == 0
    assert "403" in (status.message or "") and len(respx_mock.calls) == 0

    probe_route = respx_mock.get("https://downloads.khinsider.com/top40").respond(
        403, headers={"cf-mitigated": "challenge"},
    )
    _, probe_status = await KhinsiderProvider().probe(SETTINGS)
    assert probe_route.call_count == 1 and not probe_status.ok and "403" in (probe_status.message or "")


@pytest.mark.asyncio
async def test_bandcamp(respx_mock):
    """Bandcamp 改走官方 Discover API，标注 discover_only 并清理链接参数。"""
    respx_mock.post("https://bandcamp.com/api/discover/1/discover_web").respond(json={
        "results": [{"title": "天空", "albumArtist": "青石", "itemUrl": "https://rain.bandcamp.com/album/sky?from=s"}],
        "cursor": None,
    })
    items, status = await BandcampProvider().search("rain", {}, 1, SETTINGS)
    assert status.ok and items[0].metadata.artist == "青石"
    assert items[0].metadata.model_extra.get("access_mode") == "discover_only"
    assert items[0].download_payload.url == "https://rain.bandcamp.com/album/sky"


@pytest.mark.asyncio
async def test_slskd(respx_mock, monkeypatch):
    """等待完成状态，再按用户和目录归并多首 FLAC。"""
    base = "http://127.0.0.1:5030/api/v0/searches"
    monkeypatch.setattr("app.providers.audio.slskd_search.uuid4", lambda: "search-id")
    post = respx_mock.post(base).respond(201)
    state = respx_mock.get(base + "/search-id").mock(side_effect=[
        httpx.Response(200, json={"isComplete": False}), httpx.Response(200, json={"isComplete": True})])
    respx_mock.get(base + "/search-id/responses").respond(json=[
        {"username": "听众", "files": [{"filename": "音乐\\雨\\1.FLAC", "size": 8},
                                     {"filename": "音乐\\雨\\2.flac", "size": 20},
                                     {"filename": "音乐\\雨\\1.mp3", "size": 3}]}])
    items, status = await SlskdSearchProvider().search("雨", {}, 1, AppSettings(slskd_api_key="test-key"))
    assert post.calls.last.request.headers["X-API-Key"] == "test-key" and state.call_count == 2
    assert status.ok and items[0].size_bytes == 28 and items[0].title == "雨"
    assert len(items[0].download_payload.files) == 2 and items[0].download_payload.username == "听众"


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [NyaaAudioProvider(), BandcampProvider(), SlskdSearchProvider()])
async def test_album_fallback_and_channel(respx_mock, source):
    """普通专辑源仅在所属频道发起请求，故障时报告快照状态。"""
    items, status = await source.search("", ASMR, 1, SETTINGS)
    assert items == [] and status.ok
    if source.name == "bandcamp":
        respx_mock.post("https://bandcamp.com/api/discover/1/discover_web").mock(side_effect=httpx.ConnectTimeout("离线"))
    elif source.name != "slskd":
        respx_mock.get().mock(side_effect=httpx.ConnectTimeout("离线"))
    items, status = await source.search("", {"subtype": "album"}, 1, SETTINGS)
    assert not status.ok and status.count == 1 and status.message
    assert "离线示例" in items[0].title


@pytest.mark.asyncio
@pytest.mark.parametrize(("sort", "order"), [("好评率优先", "rate_average_2dp"), ("最新上架", "create_date"),
                                              ("销量 / 热度优先", "dl_count")])
async def test_kikoeru_search(respx_mock, sort, order):
    """保留 RJ 前导零，将排序和字幕筛选传给 Kikoeru。"""
    respx_mock.get(MIRRORS[0] + "/search/RJ01184290", params={
        "page": 1, "order": order, "sort": "desc", "subtitle": 1,
    }).respond(json={"works": [WORK, dict(WORK, id=223344, has_subtitle=False)]})
    items, status = await AsmrOneProvider().search("RJ01184290", {**ASMR, "sort": sort, "has_lrc_only": True},
                                                  1, SETTINGS)
    assert status.ok and status.count == 1 and items[0].metadata.rj_code == "RJ01184290"
    assert items[0].metadata.circle == "林间" and items[0].metadata.cv_list == ["小雨"]
    assert items[0].download_payload.work_id == "RJ01184290"


@pytest.mark.asyncio
async def test_asmr_channel_routing(respx_mock, ytdlp_process):
    """覆盖实际注册表以及聚合调用显式指定来源的情况。"""
    registry = ProviderRegistry()
    register_audio_providers(registry)
    source = registry.asmr_provider
    skipped, status = await source.search("雨", {}, 1, SETTINGS)
    assert skipped == [] and status.ok
    youtube = registry.get("youtube")
    process, spawn, _ = ytdlp_process
    process.communicate.return_value = (json.dumps({"entries": [
        None, YT_VIDEO, YT_VIDEO, dict(YT_VIDEO, id="bad"),
        dict(YT_VIDEO, id="bbBB22BB22B", title="普通新闻"),
        dict(YT_VIDEO, id="ccCC33CC33C", _type="playlist"),
        dict(YT_VIDEO, id="ddDD44DD44D", availability="private"),
    ]}).encode(), b"")
    items, health = await youtube.search("雨", ASMR, 1, SETTINGS)
    assert health.ok and health.count == 1
    args = spawn.call_args.args
    assert args[-2:] == ("--", "ytsearch8:ASMR 雨")
    assert "--flat-playlist" in args and "--skip-download" in args and "--no-warnings" in args
    assert items[0].download_payload.url == "https://www.youtube.com/watch?v=a1B2c3D4e_5"
    assert items[0].title == "雨夜耳语" and items[0].metadata.artist == "小雨"
    assert items[0].metadata.duration_text == "10:02" and YT_VIDEO["id"] in items[0].cover_url
    assert items[0].preferred_engine == EngineType.YTDLP and items[0].subtype == AudioSubtype.ASMR
    only_youtube, _ = await source.search("雨", {**ASMR, "provider": "youtube"}, 1, SETTINGS)
    assert only_youtube == items
    respx_mock.get(MIRRORS[0] + "/search/雨").respond(json={"works": [WORK]})
    merged, status = await source.search("雨", {**ASMR, "provider": "all"}, 1, SETTINGS)
    assert [item.provider for item in merged] == ["asmr_one", "youtube"] and status.count == 2


@pytest.mark.asyncio
async def test_youtube_search_empty_failure_and_filters(ytdlp_process, monkeypatch):
    """无匹配、来源受限、无引擎和不适用的筛选分别报告真实状态。"""
    registry = ProviderRegistry()
    register_audio_providers(registry)
    youtube = registry.get("youtube")
    process, spawn, _ = ytdlp_process
    for filters, page in [({}, 1), ({**ASMR, "has_lrc_only": True}, 1), (ASMR, 2)]:
        items, health = await youtube.search("", filters, page, SETTINGS)
        assert items == [] and health.ok
    spawn.assert_not_called()
    process.communicate.return_value = (b'{"entries":[]}', b"")
    items, health = await youtube.search("aSmR rain", ASMR, 1, SETTINGS)
    assert items == [] and health.ok and spawn.call_args.args[-1] == "ytsearch8:aSmR rain"
    process.communicate.return_value = (b'{"entries":[]}', b"WARNING: Unable to download API page")
    items, health = await youtube.search("", ASMR, 1, SETTINGS)
    assert items == [] and not health.ok and "代理" in health.message
    process.returncode = 1
    process.communicate.return_value = (b"", b"ERROR: Unable to connect to proxy")
    items, health = await youtube.search("", ASMR, 1, AppSettings(proxy_enabled=True, proxy_url="http://proxy:8080"))
    assert items == [] and not health.ok and "直连" in health.message
    args = spawn.call_args.args
    assert args[args.index("--proxy") + 1] == "http://proxy:8080"
    process.communicate.return_value = (b"", b"ERROR: Sign in to confirm you're not a bot")
    items, health = await youtube.search("", ASMR, 1, SETTINGS)
    assert items == [] and not health.ok and "验证" in health.message
    monkeypatch.setattr(sniffer.shutil, "which", lambda name: None)
    items, health = await youtube.search("", ASMR, 1, SETTINGS)
    assert items == [] and not health.ok and "安装" in health.message


@pytest.mark.asyncio
async def test_kikoeru_nested_tracks(respx_mock):
    """验证双站回退、递归展平、文件名清理、容量与默认勾选。"""
    respx_mock.get(MIRRORS[0] + "/work/1184290").respond(503)
    respx_mock.get(MIRRORS[1] + "/work/1184290").respond(json=WORK)
    nodes = [{"title": "音轨", "children": [{"title": "原:盘", "children": [
        {"title": name, "size": 100, "mediaDownloadUrl": "https://cdn.example/" + str(i)}
        for i, name in enumerate(["01.FLAC", "01.wav", "01.lrc", "01.MP3", "封面.JPG", "说明.txt"])]}]}]
    respx_mock.get(MIRRORS[0] + "/tracks/1184290").respond(json=nodes)
    result = await AsmrOneProvider().get_work_tracks("RJ01184290", SETTINGS)
    assert result.work_id == "RJ01184290" and result.title == WORK["title"]
    assert result.duration_text == "01:00:01" and result.has_lrc
    groups = {g.kind: g for g in result.groups}
    assert set(groups) == set(AsmrNodeKind)
    assert {g.kind.value for g in result.groups if g.default_selected} == {"flac", "lrc", "img"}
    assert all(g.size_bytes == 100 and g.file_count == 1 for g in result.groups)
    assert groups["flac"].files[0].path == "音轨/原_盘/01.FLAC"


@pytest.mark.asyncio
async def test_asmr_offline(respx_mock):
    """两个站点都超时时，不伪造 example.invalid 假链接，返回空分组与可读提示。"""
    respx_mock.get().mock(side_effect=httpx.ReadTimeout("离线"))
    items, health = await AsmrOneProvider().search("", ASMR, 1, SETTINGS)
    assert not health.ok
    detail = await AsmrOneProvider().get_tracks(items[0].download_payload.work_id, SETTINGS)
    assert "离线示例" in detail.title and detail.groups == []
    with pytest.raises(ValueError, match="格式无效|正整数"):
        await AsmrOneProvider().get_tracks("invalid-work-id", SETTINGS)


@pytest.mark.asyncio
async def test_registered_http_routes(tmp_path, respx_mock, ytdlp_process):
    """使用现有应用装配入口验证来源选择、聚合降级标记和嗅探响应。"""
    registry = ProviderRegistry()
    register_audio_providers(registry)
    registry.stream_sniffer = StreamSniffer()
    process, spawn, _ = ytdlp_process
    process.communicate.return_value = (json.dumps({"entries": [YT_VIDEO]}).encode(), b"")
    app = create_app(Settings(data_dir=tmp_path, session_token=""), providers=registry)
    for base in MIRRORS:
        respx_mock.get(base + "/works").respond(503)
    respx_mock.get("https://www.youtube.com/feeds/videos.xml").respond(text='<feed xmlns="http://www.w3.org/2005/Atom"/>')
    respx_mock.get("https://www.spreaker.com/show/5347561/episodes/feed").respond(text="<rss><channel/></rss>")
    respx_mock.get("https://www.carnation.jp/archives/category/forsleep/feed/podcast").respond(text="<rss><channel/></rss>")
    for _, feeds in ASMR_FEEDS.values():
        for url in feeds.values():
            respx_mock.get(url).respond(text="<rss><channel/></rss>")
    respx_mock.get(CATALOG).respond(text='<ul class="site-archive-posts"></ul>')
    respx_mock.get("https://librivox.org/api/feed/audiobooks").respond(json={"books": []})
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            query = {"category": "audio", "subtype": "asmr"}
            aggregate = (await api.get("/api/search", params=query)).raise_for_status().json()
            single = (await api.get("/api/search", params={**query, "provider": "youtube"})).raise_for_status().json()
            sniff = (await api.post("/api/sniff", json={"text": "RJ01184290"})).raise_for_status().json()
    assert [i["provider"] for i in aggregate["items"]] == ["asmr_one", "youtube"]
    assert not aggregate["is_fallback"] and not aggregate["provider_status"]["asmr_one"]["ok"]
    assert single["total"] == 1 and not single["is_fallback"] and single["items"][0]["provider"] == "youtube"
    spawn.assert_awaited_once()
    assert sniff["engine"] == "http_tree" and sniff["code"] == "RJ01184290"


@pytest.mark.asyncio
@pytest.mark.parametrize(("text", "kind", "provider", "engine"), [
    ("分享 https://www.bilibili.com/video/BV1xx411c7mD 。", "stream", "bilibili", "bbdown"),
    ("https://b23.tv/abc", "stream", "bilibili", "bbdown"),
    ("BV1xx411c7mD", "stream", "bilibili", "bbdown"),
    ("作品 rj01184290", "asmr", "asmr_one", "http_tree"),
    ("https://asmr.one/work/RJ01184290", "asmr", "asmr_one", "http_tree"),
    ("magnet:?xt=urn:btih:abc", "magnet", "magnet", "qbit"),
    ("https://youtu.be/asdf", "stream", "youtube", "ytdlp"),
    ("https://www.youtube.com/watch?v=123", "stream", "youtube", "ytdlp"),
    ("https://artist.bandcamp.com/album/rain", "stream", "bandcamp", "ytdlp"),
    ("https://www.twitch.tv/test", "stream", "twitch", "ytdlp"),
    ("https://x.com/a/status/1", "stream", "x", "ytdlp"),
    ("森林原声", "search", None, None),
    ("https://youtube.com.example.org/RJ01184290", "search", None, None),
    ("https://example.org/?v=BV1xx411c7mD", "search", None, None),
    ("magnet:?dn=无效", "search", None, None),
])
async def test_sniff_routes(text, kind, provider, engine):
    """按真实主机名、编号和已配置 BT 引擎路由。"""
    result = await StreamSniffer().sniff(text, AppSettings(bt_engine=EngineType.QBIT))
    assert (result.kind, result.provider, result.engine) == (kind, provider, engine)
    assert result.matched == (kind != "search")


@pytest.mark.asyncio
async def test_bili_view(respx_mock):
    """B站短链解析出真实作者、封面、时长和两集标题。"""
    url = "https://www.bilibili.com/video/BV1xx411c7mD"
    respx_mock.get("https://b23.tv/forest").respond(302, headers={"Location": url})
    respx_mock.get("https://api.bilibili.com/x/web-interface/view", params={"bvid": "BV1xx411c7mD"}).respond(
        json={"code": 0, "data": {"title": "森林 ASMR", "owner": {"name": "小雨"}, "duration": 95,
                                  "pic": "http://example.org/cover", "pubdate": 1704067200,
                                  "pages": [{"page": 1, "part": "晨", "duration": 45},
                                            {"page": 2, "part": "夜", "duration": 50}]}})
    result = await StreamSniffer().parse(StreamParseRequest(url="https://b23.tv/forest"), SETTINGS)
    assert result.title == "森林 ASMR" and result.is_asmr_hint and result.author == "小雨"
    assert result.cover_url == "https://example.org/cover" and result.publish_date == "2024-01-01"
    assert [(e.id, e.title, e.default_selected) for e in result.episodes] == [("p1", "晨", True), ("p2", "夜", False)]
    assert result.duration_text == "01:35"


@pytest.fixture
def ytdlp_process(monkeypatch):
    """替换进程和平台回收操作，保留真实的进程作用域。"""
    process = Mock(pid=42, returncode=0, stdout=None, communicate=AsyncMock())
    spawn = AsyncMock(return_value=process)
    reap_tree = Mock()
    monkeypatch.setattr(sniffer.shutil, "which", lambda name: "yt-dlp")
    monkeypatch.setattr(manager.asyncio, "create_subprocess_exec", spawn)
    if os.name == "nt":
        monkeypatch.setattr(manager, "_windows_job", lambda pid: reap_tree)
    else:
        monkeypatch.setattr(manager.os, "killpg", reap_tree)
    return process, spawn, reap_tree


@pytest.mark.asyncio
@pytest.mark.parametrize("playlist", [False, True])
async def test_ytdlp_real_formats(ytdlp_process, tmp_path, playlist):
    """实际格式和分集位置可从探测结果直接传入下载引擎。"""
    url = "https://artist.bandcamp.com/album/rain" if playlist else "https://youtu.be/forest"
    video = {"id": "track1", "title": "耳语", "formats": [
        {"format_id": "audio-1", "ext": "mp3", "vcodec": "none", "acodec": "mp3", "filesize": 1024}]}
    data = {"title": "夜雨", "uploader": "云", "entries": [None, video]} if playlist else video
    process, spawn, reap_tree = ytdlp_process
    process.communicate.return_value = (json.dumps(data).encode(), None)
    result = await StreamSniffer().parse_stream(url, "AV1", "Opus", "强制直连",
                                               AppSettings(proxy_enabled=True, proxy_url="http://proxy"))
    assert spawn.call_args.args[-2:] == ("--", url) and "--dump-single-json" in spawn.call_args.args
    assert spawn.call_args.args[spawn.call_args.args.index("--proxy") + 1] == ""
    assert result.is_asmr_hint and result.codec_badge == "AV1" and result.audio_badge == "Opus"
    assert [(q.id, q.audio_only, q.est_size_text) for q in result.quality_options] == [("audio-1", True, "1 KiB")]
    assert [(e.id, e.index_label, e.default_selected) for e in result.episodes] == [
        ("2", "P02", True) if playlist else ("p1", "P01", True),
    ]
    quality = result.quality_options[0]
    engine = YtDlpEngine(manager.EngineManager(tmp_path / "bin"))
    args = engine.build_command(
        Path("yt-dlp"), result.url, tmp_path,
        {"episodes": [result.episodes[0].id], "quality_id": quality.id}, {"audio_only": quality.audio_only}, SETTINGS,
    )
    assert args[args.index("-f") + 1] == "audio-1"
    if playlist:
        assert args[args.index("--playlist-items") + 1] == "2"
    else:
        assert "--no-playlist" in args and "--playlist-items" not in args
    if os.name == "nt":
        reap_tree.assert_called_once_with()


@pytest.mark.asyncio
async def test_bili_offline_keeps_requested_page(respx_mock):
    """公开接口不可用时仍保留链接选定的分 P。"""
    respx_mock.get("https://api.bilibili.com/x/web-interface/view").respond(412)
    url = "https://www.bilibili.com/video/BV1xx411c7mD?p=3"
    result = await StreamSniffer().parse(StreamParseRequest(url=url), SETTINGS)
    assert result.episodes[0].id == "p3" and result.episodes[0].index_label == "P03"
    assert result.episodes[0].default_selected and len(result.quality_options) == 4


@pytest.mark.asyncio
async def test_parse_without_engine(monkeypatch, respx_mock):
    """无引擎时以公开元数据识别 ASMR，并保留四种预设。"""
    monkeypatch.setattr(sniffer.shutil, "which", lambda name: None)
    respx_mock.get("https://www.youtube.com/oembed").respond(json={"title": "森林雨夜", "author_name": "小雨 ASMR"})
    result = await StreamSniffer().parse(StreamParseRequest(url="https://youtu.be/a1B2c3D4e_5"), SETTINGS)
    assert result.is_asmr_hint and result.engine == EngineType.YTDLP and result.cookie_hint
    assert len(result.quality_options) == 4 and result.quality_options[-1].audio_only
    assert result.episodes[0].id == "p1" and result.episodes[0].default_selected


@pytest.mark.asyncio
@pytest.mark.parametrize(("extra", "asmr"), [
    ({"tags": ["耳かき"]}, True), ({"channel": "Gentle Whispering ASMR"}, True),
    ({"description": "今晚的录音 #ASMR"}, True), ({"uploader": "新闻频道"}, False),
])
async def test_youtube_metadata_identifies_asmr(ytdlp_process, extra, asmr):
    """分享编号、来源参数和推荐列表不影响单视频的归档判断。"""
    process, spawn, _ = ytdlp_process
    process.communicate.return_value = (json.dumps({"title": "深夜录音", **extra}).encode(), None)
    result = await StreamSniffer().parse(StreamParseRequest(
        url="https://youtu.be/ASMRabcdef0?si=ASMR&list=example"), SETTINGS)
    assert result.is_asmr_hint is asmr
    assert result.url == spawn.call_args.args[-1] == "https://www.youtube.com/watch?v=ASMRabcdef0"


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_interrupted_parse_reaps_process_tree(ytdlp_process, cancel):
    """超时和取消都会终止进程树并等待输出管道回收。"""
    process, _, reap_tree = ytdlp_process
    process.returncode = None
    reading = asyncio.Event()

    async def communicate():
        """首次读取可超时或取消，清理阶段读取至关闭。"""
        if reading.is_set():
            reap_tree.assert_called_once()
            return b"", None
        reading.set()
        if not cancel:
            raise TimeoutError
        await asyncio.Future()

    process.communicate.side_effect = communicate
    parse = StreamSniffer().parse(StreamParseRequest(url="https://youtu.be/forest"), SETTINGS)
    if cancel:
        async with asyncio.timeout(3):
            task = asyncio.create_task(parse)
            await reading.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
    else:
        result = await parse
        assert len(result.quality_options) == 4 and not result.is_asmr_hint
    process.kill.assert_called_once()
    assert process.communicate.await_count == 2


def test_quality_options_dedupes_resolutions_and_pairs_best_audio():
    """多条同分辨率纯视频轨按清晰度去重聚合，自动配对最佳音频并仅保留 1 条最优纯音轨。"""
    from app.providers.streaming.sniffer import quality_options

    raw_formats = [
        {"format_id": "251", "ext": "webm", "vcodec": "none", "acodec": "opus", "abr": 160, "filesize": 4_000_000},
        {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128, "filesize": 3_000_000},
        {"format_id": "313", "ext": "webm", "height": 2160, "fps": 60, "vcodec": "vp09.00.51", "acodec": "none", "tbr": 18000, "filesize": 400_000_000},
        {"format_id": "401", "ext": "mp4", "height": 2160, "fps": 60, "vcodec": "av01.0.12M.08", "acodec": "none", "tbr": 16000, "filesize": 360_000_000},
        {"format_id": "137", "ext": "mp4", "height": 1080, "fps": 30, "vcodec": "avc1.640028", "acodec": "none", "tbr": 4200, "filesize": 96_000_000},
        {"format_id": "248", "ext": "webm", "height": 1080, "fps": 30, "vcodec": "vp9", "acodec": "none", "tbr": 3800, "filesize": 80_000_000},
        {"format_id": "22", "ext": "mp4", "height": 720, "fps": 30, "vcodec": "avc1.64001F", "acodec": "mp4a.40.2", "tbr": 1800, "filesize": 45_000_000},
        {"format_id": "136", "ext": "mp4", "height": 720, "fps": 30, "vcodec": "avc1.4d401f", "acodec": "none", "tbr": 1500, "filesize": 35_000_000},
    ]
    opts = quality_options(raw_formats)
    assert [o.label for o in opts] == ["4K 2160p", "1080p", "720p", "仅音频"]
    # 4K 与 1080p 纯视频轨均自动配对 +bestaudio，且预估体积包含最佳音轨
    assert opts[0].id == "401+bestaudio/401"
    assert "含音频自动混流" in opts[0].desc and "AV1" in opts[0].desc
    assert opts[0].est_size_bytes == 364_000_000
    assert opts[1].id == "137+bestaudio/137"
    assert "含音频自动混流" in opts[1].desc and "H.264" in opts[1].desc
    assert opts[1].est_size_bytes == 100_000_000
    # 720p 优先保留自带音频的音画合一轨
    assert opts[2].id == "22" and "音画合一" in opts[2].desc
    # 仅音频保留 1 条最高码率轨
    assert opts[3].id == "251" and opts[3].audio_only is True and "Opus" in opts[3].desc


@pytest.mark.asyncio
async def test_sniff_torrent_url_and_magnet_display_name():
    """嗅探器可识别 .torrent 链接，并从 magnet 的 dn 参数提取可读标题。"""
    sniffer = StreamSniffer()
    magnet = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=%5BLoliHouse%5D+Test+EP01"
    res_m = await sniffer.sniff(magnet, SETTINGS)
    assert res_m.matched is True and res_m.kind == "magnet"
    assert res_m.title == "[LoliHouse] Test EP01"

    torrent_url = "https://example.org/files/Movie.2026.1080p.torrent"
    res_t = await sniffer.sniff(torrent_url, SETTINGS)
    assert res_t.matched is True and res_t.kind == "torrent"
    assert res_t.title == "Movie.2026.1080p.torrent"
    assert res_t.normalized_url == torrent_url
