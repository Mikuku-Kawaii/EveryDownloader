"""通过默认 Sidecar 装配验证媒体查找、任务下载、归档与调度。"""

import asyncio
import shutil
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from app.config import Settings
from app.main import create_app
from test_core_api import open_api, open_websocket, receive_event, set_download_settings, wait_for_task

pytestmark = pytest.mark.asyncio

_WORK_ID = "RJ01184290"
_ASMR_API = "https://api.asmr-200.com/api"
_WORK = {"id": 1184290, "title": "森林夜雨", "circle": {"name": "林间"}, "has_subtitle": True}
_DUNE = "Dune: Part Two"
_IMDB = "tt15239678"


@pytest.fixture
def default_app(tmp_path):
    """隔离运行目录，保留 Sidecar 的全部默认组件。"""
    config = Settings(data_dir=tmp_path, db_path=tmp_path / "core.sqlite", bin_dir=tmp_path / "bin", session_token="")
    return create_app(config), config


async def test_default_video_search(default_app, respx_mock):
    """默认目录聚合动画和电影，在多个站点收录同一种子时保留各站回执。"""
    app, _ = default_app
    respx_mock.get("https://share.dmhy.org/topics/rss/sort_id/2/rss.xml").respond(text="<rss><channel/></rss>")
    respx_mock.get("https://dmhy.anoneko.com/topics/rss/sort_id/2/rss.xml").respond(text="<rss><channel/></rss>")
    respx_mock.get("https://dmhy.anoneko.com/topics/rss/rss.xml").respond(text="<rss><channel/></rss>")
    respx_mock.get("https://bangumi.moe/rss/latest").respond(text="<rss><channel/></rss>")
    respx_mock.get("https://acg.rip/.xml").respond(text="<rss><channel/></rss>")
    respx_mock.get("https://www.tokyotosho.info/rss.php").respond(text="<rss><channel/></rss>")
    respx_mock.get("https://subsplease.org/api/").respond(json={})
    respx_mock.get("https://share.acgnx.se/rss.xml").respond(text="<rss><channel/></rss>")
    respx_mock.get("https://kisssub.org/rss.xml").respond(text="<rss><channel/></rss>")
    respx_mock.get("https://comicat.org/rss.xml").respond(text="<rss><channel/></rss>")
    respx_mock.get("https://nyaa.si/", params={"page": "rss", "c": "4_0", "q": _DUNE}).respond(text="<rss><channel/></rss>")
    respx_mock.get("https://images-api.nasa.gov/search").respond(json={"collection": {"items": []}})
    respx_mock.get("https://movies-api.accel.li/api/v2/list_movies.json").respond(json={"status": "ok", "data": {"movies": [{
        "title_long": "Dune: Part Two (2024)", "torrents": [{"hash": "AB" * 20, "quality": "2160p"}],
    }]}})
    respx_mock.get("https://eztvx.to/api/get-torrents").respond(json={"torrents": []})
    respx_mock.get("https://torrents-csv.com/service/search").respond(json={"torrents": []})
    respx_mock.post("https://api.knaben.org/v1").respond(json={"hits": []})
    respx_mock.get("https://archive.org/advancedsearch.php").respond(json={"response": {"docs": []}})
    respx_mock.get("https://video.blender.org/api/v1/search/videos").respond(json={"data": []})
    respx_mock.get("https://nyaa.si/", params={"page": "rss", "c": "1_2", "q": "青之箱"}).respond(text="""
        <rss><channel><item><title>[ANi] 青之箱 - 06 [1080p]</title>
          <link>https://nyaa.si/download/42.torrent</link>
        </item></channel></rss>
    """)
    respx_mock.get("https://mikanani.me/RSS/Search", params={"searchstr": "青之箱"}).respond(text="""
        <rss><channel><item><title>[北宇治] 青之箱 - 06 [1080p]</title>
          <enclosure url="/Download/42.torrent" length="2048"/>
        </item></channel></rss>
    """)
    respx_mock.get("https://apibay.org/q.php", params={"q": _DUNE, "cat": "200"}).respond(json=[{
        "id": "42", "name": "Dune.Part.Two.2024.2160p.WEB-DL", "info_hash": "ab" * 20, "seeders": "40",
    }])

    async with open_api(app) as client:
        anime = (await client.get("/api/search", params={
            "category": "anime", "provider": "all", "q": "青之箱",
        })).raise_for_status().json()
        movie = (await client.get("/api/search", params={
            "category": "movie", "provider": "all", "q": _DUNE,
        })).raise_for_status().json()

    assert anime["total"] == 2 and not anime["is_fallback"]
    assert set(anime["provider_status"]) == {
        "nyaa", "mikan", "subsplease", "dmhy", "bangumi_moe", "acgrip", "tokyotosho",
        "acgnx", "kisssub", "comicat", "knaben_anime",
    }
    assert {item["download_payload"]["torrent_url"] for item in anime["items"]} == {
        "https://nyaa.si/download/42.torrent", "https://mikanani.me/Download/42.torrent",
    }
    assert movie["total"] == 1 and not movie["is_fallback"]
    assert set(movie["provider_status"]) == {
        "tpb", "yts", "knaben", "eztv", "torrents_csv", "knaben_tv",
        "archive_movies", "blender", "nyaa_live", "nasa",
    }
    assert movie["provider_status"]["yts"]["count"] == 1 and movie["provider_status"]["tpb"]["count"] == 1
    assert movie["items"][0]["download_payload"]["magnet"].startswith(f"magnet:?xt=urn:btih:{'ab' * 20}")


async def test_default_audio_channels(default_app, respx_mock, monkeypatch):
    """使用前端的筛选参数验证专辑、原声与 ASMR 条目不会串台。"""
    app, config = default_app
    from app.providers.audio.asmr_feeds import ASMR_FEEDS, PODCASTS
    from app.providers.audio.japanese_asmr import CATALOG

    respx_mock.get("https://music.163.com/api/search/get").respond(json={"code": 200, "result": {"songs": []}})
    respx_mock.get("https://c.y.qq.com/soso/fcgi-bin/client_search_cp").respond(json={"code": 0, "data": {"song": {"list": []}}})
    respx_mock.post("https://music.youtube.com/youtubei/v1/search").respond(json={"contents": {"musicShelfRenderer": {"contents": []}}})
    respx_mock.get("https://share.dmhy.org/topics/rss/sort_id/43/rss.xml").respond(text="<rss><channel/></rss>")
    respx_mock.get("https://archive.org/advancedsearch.php").respond(json={"response": {"docs": []}})
    respx_mock.get("https://www.zophar.net/music/search").respond(text="<html></html>")
    respx_mock.get("https://bt.ocremix.org/").respond(text="<html></html>")
    respx_mock.get("https://www.youtube.com/feeds/videos.xml").respond(text='<feed xmlns="http://www.w3.org/2005/Atom"/>')
    for url in PODCASTS.values():
        respx_mock.get(url).respond(text="<rss><channel/></rss>")
    for _, feeds in ASMR_FEEDS.values():
        for url in feeds.values():
            respx_mock.get(url).respond(text="<rss><channel/></rss>")
    for suffix in ("", "page/2/", "page/3/"):
        respx_mock.get(CATALOG + suffix).respond(text='<ul class="site-archive-posts"></ul>')
    nyaa_audio = respx_mock.get("https://nyaa.si/", params={"page": "rss", "c": "2_1", "q": "雨"}).respond(text="""
        <rss><channel><item><title>雨声专辑 [FLAC]</title>
          <link>https://nyaa.si/download/43.torrent</link>
        </item></channel></rss>
    """)
    respx_mock.get("https://itunes.apple.com/search").respond(json={"results": []})
    respx_mock.get("https://api.deezer.com/search/album").respond(json={"data": []})
    respx_mock.get("https://api.openverse.org/v1/audio/").respond(json={"results": []})
    respx_mock.get("https://api-v2.hearthis.at/search/").respond(json=[])
    respx_mock.post("https://api.knaben.org/v1").respond(json={"hits": []})
    respx_mock.get("https://librivox.org/api/feed/audiobooks").respond(json={"books": []})
    respx_mock.post("https://bandcamp.com/api/discover/1/discover_web").respond(json={
        "results": [{"title": "雨夜电台", "band_name": "青石", "item_url": "https://rain.bandcamp.com/album/sky"}],
        "cursor": None,
    })
    slskd = "http://127.0.0.1:5030/api/v0/searches"
    respx_mock.post(slskd).respond(201)
    respx_mock.get(url__regex=rf"^{slskd}/[0-9a-f-]+$").respond(json={"isComplete": True})
    respx_mock.get(url__regex=rf"^{slskd}/[0-9a-f-]+/responses$").respond(json=[
        {"username": "听众", "files": [{"filename": "雨声\\01.flac", "size": 8}]},
    ])
    asmr_search = respx_mock.get(f"{_ASMR_API}/search/%E9%9B%A8").respond(json={"works": [_WORK]})
    config.bin_dir.mkdir()
    (config.bin_dir / "yt-dlp.exe").touch(mode=0o755)
    video_search = AsyncMock(return_value={"entries": [
        {"id": "a1B2c3D4e_5", "title": "ASMR 雨夜", "channel": "白露"},
        {"id": "n9M8l7K6j_5", "title": "耳かき", "channel": "星野"},
    ]})
    monkeypatch.setattr("app.providers.audio.asmr_one.ytdlp_info", video_search)
    selected_url = "https://www.youtube.com/watch?v=n9M8l7K6j_5"

    async def run_youtube(args, output, name, consume):
        """验证下载使用选中的第二个视频，并模拟生成试听文件。"""
        assert name == "yt-dlp" and args[-2:] == ["--", selected_url] and "-x" in args
        output.mkdir(parents=True)
        track = output / "试听.flac"
        track.write_bytes(b"audio")
        await consume(f"ED_FILE:{track}")

    monkeypatch.setattr("app.engines.ytdlp_engine.run_cli", run_youtube)

    async with open_api(app) as client:
        await set_download_settings(client, config, slskd_api_key="test-key")
        audio = {"category": "audio", "q": "雨"}
        albums = (await client.get("/api/search", params={**audio, "subtype": "album", "provider": "all"})).raise_for_status().json()
        assert not asmr_search.called
        asmr = {**audio, "subtype": "asmr"}
        all_asmr = (await client.get("/api/search", params={**asmr, "provider": "all"})).raise_for_status().json()
        one_asmr = (await client.get("/api/search", params={**asmr, "provider": "asmr_one"})).raise_for_status().json()
        youtube = (await client.get("/api/search", params={**asmr, "provider": "youtube"})).raise_for_status().json()
        item = youtube["items"][1]
        created = (await client.post("/api/tasks", json={
            "title": item["title"], "category": item["category"], "subtype": item["subtype"],
            "provider": item["provider"], "engine": item["preferred_engine"], "payload": item["download_payload"],
            "options": {"audio_only": True, "route_to_asmr": True, "author": item["metadata"]["artist"]},
        })).raise_for_status().json()
        downloaded = await wait_for_task(client, created["id"], "completed")
        assert Path(downloaded["save_path"]).read_bytes() == b"audio"
        assert Path(downloaded["save_path"]).parent.parts[-4:] == ("Audio", "ASMR", "YouTube", "星野")

    assert not albums["is_fallback"] and nyaa_audio.call_count == 1
    assert {(item["provider"], item["subtype"]) for item in albums["items"]} == {
        ("nyaa_audio", "album"), ("bandcamp", "album"), ("slskd", "album"),
    }
    assert albums["provider_status"]["khinsider"]["status"] == "blocked"
    for response, sources in [(all_asmr, {"asmr_one", "youtube"}), (one_asmr, {"asmr_one"}), (youtube, {"youtube"})]:
        assert not response["is_fallback"] and response["total"] == len(sources) + int("youtube" in sources)
        assert {item["provider"] for item in response["items"]} == sources
        assert {item["subtype"] for item in response["items"]} == {"asmr"}
    assert asmr_search.call_count == 1
    assert youtube["provider_status"]["youtube"]["ok"]
    assert item["title"] == "耳かき" and item["download_payload"]["url"] == selected_url
    video_search.assert_awaited_once()
    assert video_search.await_args.args[0] == "ytsearch8:ASMR 雨"
    assert video_search.await_args.args[2] == config.bin_dir and video_search.await_args.kwargs["flat_playlist"]


async def test_default_metadata_subtitles_and_streaming(default_app, respx_mock):
    """验证 TMDB、字幕主备、人机校验提示及 B 站嗅探和解析。"""
    app, config = default_app
    tmdb = "https://api.themoviedb.org/3"
    respx_mock.get(tmdb + "/search/movie", params={"api_key": "test-key", "query": _DUNE, "language": "zh-CN"}).respond(
        json={"results": [{"id": 693134, "title": "沙丘 2", "original_title": _DUNE, "release_date": "2024-02-27"}]},
    )
    respx_mock.get(tmdb + "/movie/693134/external_ids", params={"api_key": "test-key"}).respond(json={"imdb_id": _IMDB})
    respx_mock.get(f"https://opensubtitles-v3.strem.io/subtitles/movie/{_IMDB}.json").mock(side_effect=[
        httpx.Response(200, json={"subtitles": []}),
        httpx.Response(503),
    ])
    respx_mock.get("https://yifysubtitles.ch/movie-imdb/" + _IMDB).respond(503)
    xunlei = respx_mock.get("https://api-shoulei-ssl.xunlei.com/oracle/subtitle").mock(side_effect=[
        httpx.Response(200, json={"code": 0, "data": [{
            "name": "Dune.Part.Two.简英双语.ass", "ext": "ass", "url": "https://sub.xunlei.example/dune.ass",
            "languages": ["简体中文", "英语"],
        }]}),
        httpx.Response(503),
    ])
    primary = respx_mock.get("https://subhd.tv/search/Dune%3A%20Part%20Two").respond(403, text='<html><form id="challenge-form">请输入验证码</form></html>')
    bvid = "BV1xx411c7mD"
    bili_url = f"https://www.bilibili.com/video/{bvid}"
    respx_mock.get("https://api.bilibili.com/x/web-interface/view", params={"bvid": bvid}).respond(json={
        "code": 0, "data": {"title": "森林 ASMR", "owner": {"name": "小雨"}, "duration": 30,
                            "pages": [{"page": 1, "part": "夜雨", "duration": 30}]},
    })

    async with open_api(app) as client:
        await set_download_settings(client, config, tmdb_api_key="test-key")
        meta = (await client.get("/api/movies/meta", params={"q": _DUNE})).raise_for_status().json()
        assert meta["imdb_id"] == _IMDB and meta["year"] == 2024 and not meta["is_fallback"]
        params = {"q": _DUNE, "imdb_id": meta["imdb_id"], "source": "all", "lang": "zh_en"}
        direct = (await client.get("/api/subtitles/search", params=params)).raise_for_status().json()
        assert direct["primary_source"] == "迅雷公开字幕" and not direct["is_fallback"]
        assert direct["items"][0]["direct_download"] is True and not direct["provider_status"]["subhd"]["ok"]
        assert "人机验证" in direct["provider_status"]["subhd"]["message"]
        fallback = (await client.get("/api/subtitles/search", params=params)).raise_for_status().json()
        assert fallback["is_fallback"] and xunlei.call_count == 2 and primary.call_count == 2
        assert fallback["provider_status"]["zimuku"]["status"] == "blocked"
        sniff = (await client.post("/api/sniff", json={"text": f"链接 {bili_url}"})).raise_for_status().json()
        assert sniff["matched"] and sniff["engine"] == "bbdown" and sniff["normalized_url"] == bili_url
        parsed = (await client.post("/api/streaming/parse", json={"url": sniff["normalized_url"]})).raise_for_status().json()
        assert parsed["engine"] == "bbdown" and parsed["title"] == "森林 ASMR" and parsed["author"] == "小雨"
        assert [episode["title"] for episode in parsed["episodes"]] == ["夜雨"]


async def test_default_engine_center(default_app, respx_mock):
    """使用持久化地址探测 RPC 服务，并核对外部工具的本机路径与更新回执。"""
    app, config = default_app
    aria2_url = "http://127.0.0.1:16800/jsonrpc"
    qbit_url = "http://127.0.0.1:18080"
    slskd_url = "http://127.0.0.1:15030"
    respx_mock.post(aria2_url).respond(json={"result": {"version": "1.37.0"}})
    respx_mock.get(qbit_url + "/api/v2/app/version").respond(text="v5.0.0")
    respx_mock.get(slskd_url + "/api/v0/application/version").respond(text="0.22.0")
    repos = {"aria2c": "aria2/aria2", "yt-dlp": "yt-dlp/yt-dlp", "BBDown": "nilaoda/BBDown",
             "qBittorrent": "qbittorrent/qBittorrent", "slskd": "slskd/slskd"}
    releases = {name: respx_mock.get(f"https://api.github.com/repos/{repo}/releases/latest").respond(
        json={"tag_name": "v99.0.0", "assets": []},
    ) for name, repo in repos.items()}

    async with open_api(app) as client:
        await set_download_settings(client, config, aria2_rpc_url=aria2_url, qbit_url=qbit_url, slskd_url=slskd_url)
        result = (await client.get("/api/engines")).raise_for_status().json()
        engines = {engine["name"]: engine for engine in result["engines"]}
        assert set(engines) == set(repos) | {"ffmpeg"}
        for name in ("aria2c", "qBittorrent", "slskd"):
            assert engines[name]["installed"] and engines[name]["status_text"].endswith("已连接")
        for name in ("yt-dlp", "BBDown", "ffmpeg"):
            executable = shutil.which(name)
            expected = Path(executable).absolute() if executable and Path(executable).suffix.lower() not in {".bat", ".cmd", ".ps1"} else None
            assert engines[name]["installed"] is (expected is not None)
            assert engines[name]["path"] == (str(expected) if expected is not None else None)

        check = (await client.post("/api/engines/check-updates")).raise_for_status().json()
        assert check["message"] == "引擎更新检查完成"
        assert {engine["name"] for engine in check["engines"] if engine["latest_version"] == "99.0.0"} == set(repos)
        update = await client.post("/api/engines/ytdlp/update")
        assert update.status_code == 502 and update.json()["code"] == "ENGINE_UPDATE_FAILED"
        assert "暂无可验证的自动安装包" in update.json()["detail"] and releases["yt-dlp"].call_count == 2


async def test_default_rss_scheduler(default_app, respx_mock):
    """通过设置更新实际的定时作业，再手动同步 RSS 派发一条任务。"""
    app, config = default_app
    feed_url = "https://mikan.example/RSS/Bangumi"
    feed = respx_mock.get(feed_url).respond(text="""
        <rss><channel><item><title>[ANi] 青之箱 - 06 [1080p]</title><guid>episode-06</guid>
          <enclosure url="/Download/42.torrent"/>
        </item></channel></rss>
    """)
    respx_mock.get("http://127.0.0.1:8080/api/v2/app/version").respond(503)

    async with open_api(app) as client:
        scheduler = app.state.services.rss_scheduler
        job = scheduler._scheduler.get_job("mikan-rss")
        assert job.trigger.interval.total_seconds() == 30 * 60
        await set_download_settings(client, config, rss_interval_minutes=7, bt_engine="qbit")
        assert job.trigger.interval.total_seconds() == 7 * 60
        (await client.post("/api/rss/subscriptions", json={"title": "青之箱", "feed_url": feed_url})).raise_for_status()
        first = (await client.post("/api/rss/sync")).raise_for_status().json()
        second = (await client.post("/api/rss/sync")).raise_for_status().json()
        assert first["synced_count"] == second["synced_count"] == 1
        assert first["new_tasks"] == 1 and second["new_tasks"] == 0 and feed.call_count == 2
        tasks = (await client.get("/api/tasks")).raise_for_status().json()["tasks"]
        assert len(tasks) == 1 and tasks[0]["provider"] == "mikan" and tasks[0]["engine"] == "qbit"

    assert scheduler._scheduler is None


async def test_default_asmr_download_and_archive(default_app, respx_mock):
    """从 ASMR 文件树下单，验证并发传输、分类归档及 WebSocket 完成回执。"""
    app, config = default_app
    media = {"/01.flac": b"audio", "/01.lrc": b"[00:00.00]rain"}
    base = "https://media.example.org"
    respx_mock.get(f"{_ASMR_API}/work/1184290").respond(json=_WORK)
    respx_mock.get(f"{_ASMR_API}/tracks/1184290").respond(json=[
        {"title": "FLAC", "children": [{"title": "01 雨声.flac", "url": base + "/01.flac", "size": len(media["/01.flac"])}]},
        {"title": "字幕", "children": [{"title": "01 雨声.lrc", "url": base + "/01.lrc", "size": len(media["/01.lrc"])}]},
    ])
    started = set()
    both_started = asyncio.Event()

    async def serve_file(request):
        """等两个请求都在进行中后再返回内容，以验证文件下载并发。"""
        started.add(request.url.path)
        if started == set(media):
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=3)
        return httpx.Response(200, content=media[request.url.path])

    downloads = respx_mock.get(host="media.example.org").mock(side_effect=serve_file)
    async with open_api(app) as client, open_websocket(app) as receive:
        settings = await set_download_settings(client, config)
        assert (await receive())["type"] == "websocket.accept"
        assert (await receive_event(receive, "snapshot"))["tasks"] == []
        work = (await client.get(f"/api/asmr/{_WORK_ID}/tracks")).raise_for_status().json()
        assert work["work_id"] == _WORK_ID and work["title"] == _WORK["title"] and work["has_lrc"]
        assert {group["kind"] for group in work["groups"]} == {"flac", "lrc"}
        files = [file for group in work["groups"] if group["default_selected"] for file in group["files"]]
        created = await client.post("/api/tasks", json={
            "title": work["title"], "category": "audio", "subtype": "asmr", "provider": "asmr_one",
            "engine": "http_tree", "engine_badge": "HTTP 文件树", "payload": {"files": files},
            "options": {"work_id": work["work_id"], "circle": work["circle"]},
        })
        assert created.status_code == 201 and created.json()["status"] == "queued"
        task_id = created.json()["id"]
        statuses = []
        async with asyncio.timeout(5):
            while True:
                event = await receive_event(receive, "task_update")
                task = event["task"]
                assert task["id"] == task_id and task["status"] != "failed", task["error_message"]
                statuses.append(task["status"])
                if task["status"] == "completed":
                    break
        persisted = await wait_for_task(client, task_id, "completed")

    assert statuses[:3] == ["queued", "resolving", "downloading"]
    assert statuses[-2:] == ["postprocessing", "completed"]
    assert downloads.call_count == 2 and both_started.is_set()
    assert task == persisted and task["progress"] == 100 and task["files_done"] == task["files_total"] == 2
    assert task["downloaded_bytes"] == sum(map(len, media.values()))
    archive = Path(settings["download_dir"]) / "Audio" / "ASMR" / f"{_WORK_ID} - 森林夜雨 [林间]"
    assert Path(task["save_path"]) == archive
    assert (archive / "FLAC" / "01 雨声.flac").read_bytes() == media["/01.flac"]
    assert (archive / "字幕" / "01 雨声.lrc").read_bytes() == media["/01.lrc"]
