"""覆盖 ASMR 订阅、Japanese ASMR 目录和实际下载任务的衔接。"""

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.config import Settings
from app.core.models import AppSettings, DownloadTask
from app.engines.base import EngineError
from app.engines.http_tree_engine import HttpTreeEngine
from app.engines.manager import EngineManager, task_directory
from app.engines.ytdlp_engine import YtDlpEngine
from app.main import create_app
from app.providers.audio import SourceUnavailable
from app.providers.audio.asmr_feeds import ASMR_FEEDS, AsmrFeedProvider
from app.providers.audio.japanese_asmr import (
    CATALOG, JapaneseAsmrProvider, japanese_work_url, resolve_japanese_asmr,
)
from app.providers.streaming.sniffer import StreamSniffer
from test_core_api import open_api, set_download_settings, wait_for_task

pytestmark = pytest.mark.asyncio
ASMR = {"subtype": "asmr"}
SETTINGS = AppSettings()
WORK = "https://japaneseasmr.com/123456/"
HLS = "https://v.weeab0o.xyz/RJ01234567.m3u8"
SUMMARY = """
<p class="entry-tagline"><time datetime="2026-12-21"></time></p>
<p><strong>[261221][雨声社] 雨夜 [RJ01234567]</strong></p><p>CV: 星野</p>
<img src="data:image/svg+xml," data-src="https://pic.weeabo0.xyz/RJ01234567_img_main.jpg">
"""
DETAIL = f"""<div><h1 class="page-title">雨夜</h1><div class="entry-content">{SUMMARY}
<audio src="{HLS}"></audio></div></div>"""
MANIFEST = "#EXTM3U\n#EXTINF:3,\nRJ01234567/track_001.ts\n#EXT-X-ENDLIST\n"


async def _progress(update):
    """引擎测试不需要向桌面端发布进度。"""


def _task(provider, engine):
    """生成隔离的 ASMR 任务。"""
    now = datetime.now(UTC)
    return DownloadTask(id="case", title="雨夜", category="audio", subtype="asmr", provider=provider,
                        engine=engine, created_at=now, updated_at=now)


@pytest.mark.parametrize("name", ASMR_FEEDS)
async def test_feed_paging_duration_and_partial_failure(name, respx_mock):
    """主节目超过 15 期时仍可检索历史，另一档不可用时保留成功回执。"""
    first, *others = ASMR_FEEDS[name][1].values()
    episodes = "".join(
        f'<item><title>Typing / {n}</title><guid>{n}</guid><itunes:duration>{value}</itunes:duration>'
        f'<enclosure type="audio/mpeg" length="9999" url="https://audio.example/{n}.mp3"/></item>'
        for n, value in enumerate(["125", "02:05", "1:02:05", "未知"] + ["60"] * 21)
    )
    feed = f'<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel><title>雨声</title>{episodes}</channel></rss>'
    route = respx_mock.get(first).respond(text=feed)
    for url in others:
        respx_mock.get(url).respond(503)
    source = AsmrFeedProvider(name)
    assert not (await source.search("", {"subtype": "album"}, 1, SETTINGS))[0]
    assert not (await source.search("", {**ASMR, "has_lrc_only": True}, 1, SETTINGS))[0]
    assert not route.called
    items, health = await source.search("键盘 雨声", ASMR, 1, SETTINGS)
    assert health.ok and "503" in health.message and len(items) == 24
    assert [i.metadata.duration_text for i in items[:4]] == ["02:05", "02:05", "01:02:05", None]
    last, = (await source.search("typing", ASMR, 2, SETTINGS))[0]
    assert last.title == "Typing / 24" and last.preferred_engine == "http_tree"
    assert last.download_payload.url.endswith("/24.mp3") and "/" not in last.download_payload.filename
    assert "size_bytes" not in last.download_payload.model_dump() and route.call_count == 1


@pytest.mark.parametrize(("filename", "audio", "suffix"), [
    ("雨夜.m4a", b"ID3-voice", ".mp3"),
    ("雨夜.mp3", b"\x00\x00\x00 ftypisom", ".m4a"),
])
async def test_ximalaya_resume_and_format(tmp_path, respx_mock, filename, audio, suffix):
    """即使文件名、响应类型和内容不一致，也用完整的文件头判断续传后的后缀。"""
    task = _task("ximalaya_asmr", "http_tree")
    settings = AppSettings(download_dir=str(tmp_path))
    folder = task_directory(task, settings)
    folder.mkdir()
    partial = folder / (filename + ".part")
    partial.write_bytes(audio[:4])
    url = "https://jt.ximalaya.com/sample.mp3.m4a"
    route = respx_mock.get(url).respond(206, content=audio[4:], headers={
        "Content-Range": f"bytes 4-{len(audio)-1}/{len(audio)}", "Content-Type": "audio/mpeg",
    })
    path = await HttpTreeEngine().download(task, {"url": url, "filename": filename}, {}, settings,
                                           _progress, asyncio.Event(), asyncio.Event())
    assert route.calls.last.request.headers["range"] == "bytes=4-"
    assert path.suffix == suffix and path.read_bytes() == audio and not partial.exists()


async def test_japanese_catalog_and_links(respx_mock):
    """关键词仅匹配公开目录，编号与声优能定位同一作品，失效播放器降级到原页。"""
    home = await StreamSniffer().sniff("https://japaneseasmr.com/", SETTINGS)
    assert home.provider == "japanese_asmr" and home.code is None
    card = f'<li class="site-archive-post tag-ear-cleaning"><h2 class="entry-title"><a href="{WORK}">雨夜</a></h2>{SUMMARY}</li>'
    first = respx_mock.get(CATALOG).respond(text=card)
    respx_mock.get(CATALOG + "page/2/").respond(text=card)
    respx_mock.get(CATALOG + "page/3/").respond(403)
    respx_mock.get(WORK).respond(text=DETAIL.replace(HLS, "https://example.org/wrong.m3u8"))
    source = JapaneseAsmrProvider()
    for query in ("", "星野", "RJ01234567", "掏耳"):
        items, status = await source.search(query, ASMR, 1, SETTINGS)
        item, = items
        assert status.ok and item.metadata.circle == "雨声社" and item.metadata.cv_list == ["星野"]
        assert item.metadata.rj_code == "RJ01234567" and item.published_at.day == 21
        assert item.download_payload.url == WORK and item.cover_url.endswith(".jpg")
    assert first.call_count == 1
    assert not (await source.search("无关", ASMR, 1, SETTINGS))[0]
    external, = (await source.search(WORK, ASMR, 1, SETTINGS))[0]
    assert external.metadata.access_mode == "platform" and not external.download_payload.url
    assert not (await source.search(WORK, ASMR, 2, SETTINGS))[0]
    assert not (await source.search("", {**ASMR, "has_lrc_only": True}, 1, SETTINGS))[0]
    for url in ("https://japaneseasmr.com.example/123/", "https://japaneseasmr.com/../123/", "https://x@japaneseasmr.com/123/"):
        assert not japanese_work_url(url) and not (await StreamSniffer().sniff(url, SETTINGS)).matched


async def test_japanese_download_and_archive(tmp_path, respx_mock, monkeypatch):
    """验证粘贴链接、搜索、队列、下载参数与最终 ASMR 归档目录。"""
    config = Settings(data_dir=tmp_path, bin_dir=tmp_path / "bin", session_token="")
    config.bin_dir.mkdir()
    for binary in ("yt-dlp.exe", "ffmpeg.exe"):
        (config.bin_dir / binary).touch(mode=0o755)
    detail = respx_mock.get(WORK).respond(text=DETAIL)
    playlist = respx_mock.get(HLS).respond(text=MANIFEST)

    async def run(args, output, name, consume):
        """检查播放页与音频分片参数，模拟已封装的媒体文件。"""
        assert name == "yt-dlp" and args[-2:] == ["--", HLS]
        assert args[args.index("--referer") + 1] == WORK
        assert "--continue" in args and "--abort-on-unavailable-fragments" in args
        assert args[args.index("--audio-format") + 1] == "m4a" and "--cookies" not in args
        output.mkdir(parents=True, exist_ok=True)
        target = output / "RJ01234567.m4a"
        target.write_bytes(b"voice")
        await consume(f"ED_FILE:{target}")

    monkeypatch.setattr("app.engines.ytdlp_engine.run_cli", run)
    async with open_api(create_app(config)) as client:
        await set_download_settings(client, config)
        sniff = (await client.post("/api/sniff", json={"text": WORK + "?ref=share"})).raise_for_status().json()
        assert sniff["normalized_url"] == WORK and sniff["code"] == "123456" and sniff["kind"] == "asmr"
        params = {"category": "audio", "subtype": "asmr", "provider": sniff["provider"], "q": WORK}
        item, = (await client.get("/api/search", params=params)).raise_for_status().json()["items"]
        task = (await client.post("/api/tasks", json={
            "category": "audio", "subtype": "asmr", "provider": item["provider"], "title": item["title"],
            "engine": item["preferred_engine"], "payload": item["download_payload"],
            "options": {"audio_only": True, "rj_code": item["metadata"]["rj_code"], "circle": "雨声社"},
        })).raise_for_status().json()
        done = await wait_for_task(client, task["id"], "completed")
        path = Path(done["save_path"])
        assert path.parent.parts[-3:] == ("Audio", "ASMR", "RJ01234567 - 雨夜 [雨声社]")
        assert path.read_bytes() == b"voice"
    assert detail.call_count == 2 and playlist.calls.last.request.headers["Referer"] == WORK


@pytest.mark.parametrize("data", [
    MANIFEST.replace("RJ01234567/", "https://example.org/"),
    MANIFEST.replace("RJ01234567/", "../"),
    MANIFEST.replace("#EXT-X-ENDLIST", ""),
    MANIFEST.replace("#EXT-X-ENDLIST", "#EXTINF:3,\n#EXT-X-ENDLIST"),
    MANIFEST.replace("#EXTINF:", "#EXT-X-KEY:METHOD=AES-128\n#EXTINF:"),
])
async def test_japanese_reject_invalid_playlists(data, respx_mock):
    """不处理跨站分片、越界路径、未完结和加密的播放列表。"""
    respx_mock.get(WORK).respond(text=DETAIL)
    respx_mock.get(HLS).respond(text=data)
    with pytest.raises(SourceUnavailable, match="播放列表"):
        await resolve_japanese_asmr(WORK, SETTINGS)


async def test_japanese_challenge_and_missing_ffmpeg(tmp_path, respx_mock, monkeypatch):
    """被拦截和缺少 FFmpeg 都给出可恢复错误。"""
    respx_mock.get(WORK).respond(403)
    with pytest.raises(SourceUnavailable, match="403"):
        await resolve_japanese_asmr(WORK, SETTINGS)
    engine = YtDlpEngine(EngineManager(tmp_path))
    monkeypatch.setattr(engine.manager, "find_binary", lambda name: tmp_path / name if name == "yt-dlp" else None)
    with pytest.raises(EngineError, match="FFmpeg") as error:
        await engine.download(_task("japanese_asmr", "ytdlp"), {"url": WORK}, {},
                              AppSettings(download_dir=str(tmp_path)), _progress, asyncio.Event(), asyncio.Event())
    assert error.value.error_code == "ENGINE_MISSING"
