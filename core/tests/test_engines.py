"""验证下载引擎的协议、进度、停止行为与更新安全性。"""

import asyncio
import ctypes
import hashlib
import json
import os
import shutil
import sys
import zipfile
from contextlib import asynccontextmanager
from ctypes import wintypes
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from app.config import Settings
from app.core.models import AppSettings, DownloadTask, EngineStatus, EngineType, MediaCategory
from app.engines import manager as engine_manager_module
from app.engines.aria2_engine import Aria2Engine
from app.engines.base import EngineError, EngineRegistry, HttpTreeEngine as BasicHttpTreeEngine
from app.engines.bbdown_engine import BBDownEngine
from app.engines.http_tree_engine import HttpTreeEngine
from app.engines.manager import EngineManager, interruptible, register_default_engines, run_cli, task_directory
from app.engines.qbit_engine import QbitEngine
from app.engines.slskd_engine import SlskdEngine
from app.engines.ytdlp_engine import YtDlpEngine
from app.main import create_app


def make_task(engine=EngineType.HTTP_TREE):
    """准备与调度器一致的持久任务对象。"""
    now = datetime.now(UTC)
    return DownloadTask(
        id="tsk-test", title="下载测试", category=MediaCategory.AUDIO, provider="test",
        engine=engine, created_at=now, updated_at=now,
    )


class Progress:
    """在测试中收集进度并等待第一次有效传输。"""

    def __init__(self):
        self.updates = []
        self.started = asyncio.Event()

    async def __call__(self, update):
        self.updates.append(update)
        if update.downloaded_bytes or update.speed_bps:
            self.started.set()


@pytest.mark.skipif(os.name != "nt", reason="复现 Windows 版 aria2 的路径限制")
def test_aria2_short_directory_retries_metadata_and_keeps_partial_files(tmp_path):
    """新任务和只留下种子的失败任务使用短目录，有实际下载进度的旧任务仍可续传。"""
    settings = AppSettings(download_dir=str(tmp_path))
    task = make_task(EngineType.ARIA2).model_copy(update={"title": "长标题" * 28})
    short = tmp_path / task.id
    old = task_directory(task, settings, legacy=True)
    assert task_directory(task, settings) == short
    old.mkdir()
    (old / "source.torrent").write_bytes(b"meta")
    assert task_directory(task, settings) == short
    (old / "episode.mkv.aria2").write_bytes(b"partial")
    assert task_directory(task, settings) == old


@pytest.mark.asyncio
async def test_http_tree_downloads_four_files_concurrently(tmp_path):
    settings = AppSettings(download_dir=str(tmp_path))
    task = make_task()
    files = [
        {"path": f"FLAC/Track?{index}.flac", "url": f"https://media.example/{index}", "size_bytes": index}
        for index in range(1, 6)
    ]
    active = peak = 0
    four_started = asyncio.Event()

    async def send(request):
        """等待前四个请求同时入池，再返回各自的数据。"""
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        if active == 4:
            four_started.set()
        await four_started.wait()
        active -= 1
        return httpx.Response(200, content=b"a" * int(request.url.path[1:]))

    progress = Progress()
    with respx.mock as mock:
        route = mock.get(url__regex=r"https://media\.example/\d+").mock(side_effect=send)
        async with asyncio.timeout(3):
            path = await HttpTreeEngine().download(
                task, {"files": files}, {}, settings, progress, asyncio.Event(), asyncio.Event(),
            )
    assert peak == 4
    assert route.call_count == 5
    assert sorted(item.name for item in (path / "FLAC").iterdir()) == [f"Track_{i}.flac" for i in range(1, 6)]
    assert all((path / "FLAC" / f"Track_{i}.flac").read_bytes() == b"a" * i for i in range(1, 6))
    last = progress.updates[-1]
    assert (last.downloaded_bytes, last.total_bytes, last.files_done, last.files_total, last.progress) == (15, 15, 5, 5, 100)
    assert any(update.speed_bps > 0 for update in progress.updates)


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "content_range", "body"), [
    (206, "bytes 3-5/6", b"def"), (200, None, b"abcdef"), (416, "bytes */6", b""),
])
async def test_http_tree_range_resume(tmp_path, status, content_range, body):
    settings = AppSettings(download_dir=str(tmp_path))
    task = make_task()
    output = task_directory(task, settings)
    output.mkdir()
    partial = output / "Track.flac.part"
    partial.write_bytes(b"abcdef" if status == 416 else b"abc")
    url = "https://media.example/Track.flac"
    progress = Progress()
    with respx.mock as mock:
        headers = {"Content-Range": content_range} if content_range else {}
        route = mock.get(url).respond(status, headers=headers, content=body)
        path = await HttpTreeEngine().download(
            task, {"url": url, "size_bytes": 6}, {}, settings, progress, asyncio.Event(), asyncio.Event(),
        )
    assert route.calls.last.request.headers["Range"] == ("bytes=6-" if status == 416 else "bytes=3-")
    assert route.calls.last.request.headers["Accept-Encoding"] == "identity"
    assert path == output / "Track.flac"
    assert path.read_bytes() == b"abcdef"
    assert not partial.exists()
    assert progress.updates[-1].downloaded_bytes == 6


@pytest.mark.asyncio
async def test_http_tree_refuses_incorrect_content_range(tmp_path):
    settings, task = AppSettings(download_dir=str(tmp_path)), make_task()
    output = task_directory(task, settings)
    output.mkdir()
    part = output / "file.part"
    part.write_bytes(b"abc")
    url = "https://media.example/file"
    with respx.mock as mock:
        mock.get(url).respond(206, headers={"Content-Range": "bytes 2-5/6"}, content=b"cdef")
        with pytest.raises(EngineError, match="续传范围"):
            await HttpTreeEngine().download(
                task, {"url": url}, {}, settings, Progress(), asyncio.Event(), asyncio.Event(),
            )
    assert part.read_bytes() == b"abc"
    assert not (output / "file").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("engine_class", [BasicHttpTreeEngine, HttpTreeEngine])
@pytest.mark.parametrize(("status", "headers", "name", "url_name"), [
    (403, {"CF-Mitigated": "challenge"}, "download", "track"),
    (200, {"Content-Type": "text/html; charset=utf-8"}, "Track.FLAC", "track"),
    (200, {"Content-Type": "text/html"}, "download", "Track.mp3"),
])
async def test_http_download_rejects_challenge_pages(tmp_path, engine_class, status, headers, name, url_name):
    """两个 HTTP 入口均会提示恢复方式，且挑战页不会写入媒体路径。"""
    settings = AppSettings(download_dir=str(tmp_path))
    url = f"https://media.example/{url_name}?token=1"
    payload = {"files": [{"path": name, "url": url}]}
    progress = Progress()
    with respx.mock as mock, pytest.raises(EngineError, match="Cookie.*代理.*更换下载源"):
        mock.get(url).respond(status, headers=headers, content=b"<html>challenge</html>")
        await engine_class().download(make_task(), payload, {}, settings, progress, asyncio.Event(), asyncio.Event())
    assert not any(path.is_file() for path in tmp_path.rglob("*"))
    assert all(not update.files_done for update in progress.updates)


@pytest.mark.asyncio
@pytest.mark.parametrize("engine_class", [BasicHttpTreeEngine, HttpTreeEngine])
@pytest.mark.parametrize("status", [202, 204, 205])
async def test_http_download_waits_for_file_response(tmp_path, engine_class, status):
    """文件尚未就绪的成功状态不能写成成品，之后的正常响应能重试。"""
    settings = AppSettings(download_dir=str(tmp_path))
    task = make_task()
    url = "https://media.example/track.flac"
    payload = {"url": url}
    with respx.mock as mock:
        route = mock.get(url).respond(status, content=b"pending" if status == 202 else b"")
        with pytest.raises(EngineError, match=str(status)):
            await engine_class().download(task, payload, {}, settings, Progress(), asyncio.Event(), asyncio.Event())
        assert not any(path.is_file() for path in tmp_path.rglob("*"))
        route.respond(200, content=b"media")
        path = await engine_class().download(task, payload, {}, settings, Progress(), asyncio.Event(), asyncio.Event())
        assert path.read_bytes() == b"media"


@pytest.mark.asyncio
@pytest.mark.parametrize("engine_class", [BasicHttpTreeEngine, HttpTreeEngine])
@pytest.mark.parametrize(("body", "message"), [(b"abc", "不完整"), (b"abcdefg", "超出")])
async def test_http_download_checks_declared_size_against_body(tmp_path, engine_class, body, message):
    """缺少 Content-Length 时仍核对实际收到的字节数。"""
    settings = AppSettings(download_dir=str(tmp_path))
    url = "https://media.example/track"
    payload = {"files": [{"path": "Track.flac", "url": url, "size_bytes": 6}]}
    progress = Progress()
    with respx.mock as mock, pytest.raises(EngineError, match=message):
        mock.get(url).return_value = httpx.Response(200, stream=httpx.ByteStream(body))
        await engine_class().download(make_task(), payload, {}, settings, progress, asyncio.Event(), asyncio.Event())
    assert not list(tmp_path.rglob("Track.flac"))
    assert all(not update.files_done for update in progress.updates)


class BlockingStream(httpx.AsyncByteStream):
    """写入首块数据后阻塞，直到下载引擎关闭响应。"""

    def __init__(self):
        self.closed = False
        self.waiting = asyncio.Event()

    async def __aiter__(self):
        yield b"abc"
        self.waiting.set()
        await asyncio.Event().wait()

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", ["pause", "cancel"])
async def test_http_tree_stops_stream_and_preserves_partial_data(tmp_path, stop):
    settings = AppSettings(download_dir=str(tmp_path))
    task = make_task()
    engine = HttpTreeEngine()
    stream = BlockingStream()
    url = "https://media.example/track"
    payload = {"url": url}
    cancel, pause = asyncio.Event(), asyncio.Event()
    with respx.mock as mock, pytest.raises(asyncio.CancelledError):
        mock.get(url).return_value = httpx.Response(200, stream=stream)
        async with asyncio.timeout(3):
            worker = asyncio.create_task(engine.download(task, payload, {}, settings, Progress(), cancel, pause))
            await stream.waiting.wait()
            if stop == "pause":
                pause.set()
            else:
                await engine.cancel(task.id)
            await worker
    assert stream.closed
    output = task_directory(task, settings)
    assert (output / "track.part").read_bytes() == b"abc"
    assert not (output / "track").exists()
    with respx.mock as mock:
        route = mock.get(url).respond(206, headers={"Content-Range": "bytes 3-5/6"}, content=b"def")
        path = await engine.download(task, payload, {}, settings, Progress(), asyncio.Event(), asyncio.Event())
    assert route.calls.last.request.headers["Range"] == "bytes=3-"
    assert path.read_bytes() == b"abcdef"


@pytest.mark.asyncio
@pytest.mark.parametrize("paths", [["../../evil.txt"], ["FLAC", "FLAC/track"], ["one", "ONE.part"]])
async def test_http_tree_rejects_unsafe_paths_before_downloading(tmp_path, paths):
    with respx.mock, pytest.raises(EngineError, match="文件树"):
        await HttpTreeEngine().download(
            make_task(), {"files": [{"path": path, "url": "https://media.example/track"} for path in paths]},
            {}, AppSettings(download_dir=str(tmp_path)), Progress(), asyncio.Event(), asyncio.Event(),
        )
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_aria2_local_reports_magnet_wait_and_exact_payload_bytes(tmp_path, monkeypatch):
    """本地磁链没有百分比时也报告等待状态，下载结束补齐最后的字节数。"""
    engine = Aria2Engine(EngineManager(tmp_path))
    monkeypatch.setattr(engine, "require_binary", lambda: tmp_path / "aria2c")
    progress = Progress()

    async def transfer(args, output, name, consume):
        assert "--human-readable=false" in args
        await consume("[#aabbcc 0B/0B CN:0 SD:0 DL:0B]")
        await consume("[#abcd12 0B/655360B(0%) CN:0 SD:0 DL:0B]")
        await consume("[#abcd12 163840B/655360B(25%) CN:3 SD:1 DL:164004B ETA:2s]")

    monkeypatch.setattr("app.engines.aria2_engine.run_cli", transfer)
    await engine._download_local("magnet:?xt=urn:btih:" + "ab" * 20, tmp_path, AppSettings(), progress)
    metadata, idle, active, done = progress.updates
    assert metadata.speed_bps == 0 and "元数据" in metadata.detail_text
    assert idle.total_bytes == 655360 and "寻找可用节点" in idle.detail_text
    assert active.downloaded_bytes == 163840 and active.speed_bps == 164004 and active.progress == 25
    assert "3 个节点" in active.detail_text and "1 个做种" in active.detail_text
    assert done.downloaded_bytes == done.total_bytes == 655360


@pytest.mark.asyncio
async def test_aria2_rpc_resume_and_cancel(tmp_path, monkeypatch):
    monkeypatch.setattr("app.engines.aria2_engine._POLL_SECONDS", 0.01)
    settings = AppSettings(download_dir=str(tmp_path), aria2_rpc_secret="rpc-test-secret")
    engine = Aria2Engine(EngineManager(tmp_path / "bin"))
    task = make_task(EngineType.ARIA2)
    output = task_directory(task, settings)
    methods = []
    state = None
    url = "magnet:?xt=urn:btih:0987654321098765432109876543210987654321"

    def rpc(request):
        """模拟 aria2 下载任务在活动、暂停和移除之间转换。"""
        nonlocal state
        data = json.loads(request.content)
        assert data["jsonrpc"] == "2.0" and data["params"][0] == "token:rpc-test-secret"
        method, params = data["method"], data["params"][1:]
        methods.append(method)
        gid = engine._gid(task.id)
        if method == "aria2.getVersion":
            return httpx.Response(200, json={"result": {"version": "1.37.0"}})
        if method == "aria2.addUri":
            assert params[0] == [url] and params[1]["dir"] == str(output)
            assert params[1]["gid"] == gid
            state = "active"
        else:
            assert params[0] == gid
        if method == "aria2.tellStatus":
            if state is None:
                return httpx.Response(400, json={"error": {"code": 1, "message": f"GID {gid} is not found"}})
            return httpx.Response(200, json={"result": {
                "status": state, "totalLength": "20", "completedLength": "10",
                "downloadSpeed": "5", "files": [{"path": str(output / "track.flac")}],
            }})
        if method == "aria2.pause":
            state = "paused"
        if method == "aria2.unpause":
            state = "active"
        if method == "aria2.remove":
            state = "removed"
        return httpx.Response(200, json={"result": gid})

    with respx.mock as mock:
        mock.post(settings.aria2_rpc_url).mock(side_effect=rpc)
        for signal in ("external", "pause", "cancel"):
            progress = Progress()
            async with asyncio.timeout(4):
                worker = asyncio.create_task(engine.download(
                    task, {"magnet": url}, {}, settings, progress, asyncio.Event(), asyncio.Event(),
                ))
                await progress.started.wait()
                if signal == "external":
                    state = "paused"
                else:
                    await getattr(engine, signal)(task.id)
                with pytest.raises(asyncio.CancelledError):
                    await worker
            assert progress.updates[0].progress == 50
            assert progress.updates[0].speed_bps == 5
            assert progress.updates[0].eta_seconds == 2
            if signal == "external":
                assert progress.updates[-1].status_hint == "paused" and progress.updates[-1].speed_bps == 0
    assert methods.count("aria2.addUri") == 1
    assert {"aria2.pause", "aria2.unpause", "aria2.remove"} <= set(methods)
    assert state == "removed"


@pytest.mark.asyncio
async def test_aria2_lost_submission_reply_does_not_start_a_second_download(tmp_path, monkeypatch):
    """RPC 入队回执丢失时保留固定 GID 供重试接管，避免本地进程重复写盘。"""
    settings = AppSettings(download_dir=str(tmp_path))
    engine = Aria2Engine(EngineManager(tmp_path / "bin"))
    monkeypatch.setattr(engine.manager, "find_binary", lambda _: tmp_path / "aria2c.exe")
    local = AsyncMock()
    monkeypatch.setattr(engine, "_download_local", local)
    accepted = []

    def upstream(request):
        """模拟服务端接受任务后断开连接。"""
        body = json.loads(request.content)
        if body["method"] == "aria2.getVersion":
            return httpx.Response(200, json={"result": {"version": "1.37.0"}})
        if body["method"] == "aria2.addUri":
            accepted.append(body["params"][-1]["gid"])
            raise httpx.ReadError("回执丢失", request=request)
        if accepted:
            return httpx.Response(200, json={"result": {"status": "paused"}})
        return httpx.Response(400, json={"error": {"code": 1, "message": "GID is not found"}})

    task = make_task(EngineType.ARIA2)
    with respx.mock as mock:
        mock.post(settings.aria2_rpc_url).mock(side_effect=upstream)
        with pytest.raises(EngineError, match="RPC"):
            await engine.download(
                task, {"url": "https://example.test/audio.flac"}, {}, settings, Progress(),
                asyncio.Event(), asyncio.Event(),
            )
    assert accepted == [engine._gid(task.id)]
    local.assert_not_awaited()


@pytest.mark.asyncio
async def test_aria2_missing_binary_and_rpc(tmp_path):
    settings = AppSettings(download_dir=str(tmp_path))
    engine = Aria2Engine(EngineManager(tmp_path))
    with respx.mock as mock, pytest.MonkeyPatch.context() as patch:
        patch.setattr(engine.manager, "find_binary", lambda name: None)
        mock.post(settings.aria2_rpc_url).mock(side_effect=httpx.ConnectError("服务未启动"))
        with pytest.raises(EngineError, match="核心引擎池.*启动"):
            await engine.download(
                make_task(EngineType.ARIA2), {"url": "https://media.example/file"}, {},
                settings, Progress(), asyncio.Event(), asyncio.Event(),
            )


@pytest.mark.asyncio
async def test_qbit_webui_v2_tag_login_and_resume(tmp_path):
    settings = AppSettings(download_dir=str(tmp_path), qbit_username="tester", qbit_password="test-pass")
    engine = QbitEngine(EngineManager(tmp_path / "bin"))
    task = make_task(EngineType.QBIT)
    output = task_directory(task, settings)
    tag = f"ed-{task.id}"
    torrent_hash = "a" * 40
    url = "magnet:?xt=urn:btih:" + torrent_hash
    base = settings.qbit_url + "/api/v2"
    state = None

    def login(request):
        """模拟 WebUI 设置 SID 会话 Cookie。"""
        assert parse_qs(request.content.decode()) == {"username": ["tester"], "password": ["test-pass"]}
        return httpx.Response(200, text="Ok.", headers={"Set-Cookie": "SID=session; Path=/"})

    def add(request):
        nonlocal state
        assert request.headers["Cookie"] == "SID=session"
        values = parse_qs(request.content.decode())
        assert values["tags"] == [tag] and values["savepath"] == [str(output)] and values["urls"] == [url]
        assert values["autoTMM"] == ["false"]
        assert values["paused"] == values["stopped"] == ["false"]
        state = "downloading"
        return httpx.Response(200, text="Ok.")

    def info(request):
        assert request.url.params["tag"] == tag
        unrelated = {"tags": tag + "-other", "hash": "b" * 40}
        selected = {
            "state": state, "tags": f"library, {tag}", "hash": torrent_hash, "progress": 0.25,
            "dlspeed": 5, "total_size": 40, "completed": 10, "num_seeds": 4, "eta": 6,
            "save_path": str(output),
        }
        return httpx.Response(200, json=[unrelated, selected] if state else [unrelated])

    def change(request):
        nonlocal state
        values = parse_qs(request.content.decode())
        assert values["hashes"] == [torrent_hash]
        action = request.url.path.rsplit("/", 1)[-1]
        if action == "delete":
            assert values["deleteFiles"] == ["false"]
        state = {"pause": "pausedDL", "resume": "downloading", "delete": None}[action]
        return httpx.Response(200)

    with respx.mock as mock:
        mock.post(base + "/auth/login").mock(side_effect=login)
        queued = mock.post(base + "/torrents/add").mock(side_effect=add)
        mock.get(base + "/torrents/info").mock(side_effect=info)
        for action in ("pause", "resume", "delete"):
            mock.post(f"{base}/torrents/{action}").mock(side_effect=change)
        for signal in ("pause", "cancel"):
            progress = Progress()
            async with asyncio.timeout(4):
                worker = asyncio.create_task(engine.download(
                    task, {"magnet": url}, {}, settings, progress, asyncio.Event(), asyncio.Event(),
                ))
                await progress.started.wait()
                await getattr(engine, signal)(task.id)
                with pytest.raises(asyncio.CancelledError):
                    await worker
            update = progress.updates[0]
            assert (update.progress, update.speed_bps, update.eta_seconds) == (25, 5, 6)
            assert "做种数 4" in update.detail_text and str(output) in update.detail_text
        assert queued.call_count == 1
    assert state is None


@pytest.mark.asyncio
async def test_slskd_enqueue_and_poll(tmp_path, monkeypatch):
    monkeypatch.setattr("app.engines.slskd_engine._POLL_SECONDS", 0)
    settings = AppSettings(download_dir=str(tmp_path), slskd_api_key="slskd-test-key")
    file = tmp_path / "Album" / "Track.flac"
    file.parent.mkdir()
    file.write_bytes(b"flac")
    base = settings.slskd_url + "/api/v0"
    endpoint = base + "/transfers/downloads/test%20user"
    filename = r"Collection\Album\Track.flac"
    ident = "bf761fe2-75ea-4f08-a728-942c0abaacf2"
    progress = Progress()

    def enqueue(request):
        assert request.headers["X-API-Key"] == "slskd-test-key"
        assert json.loads(request.content) == [{"filename": filename, "size": 4}]
        return httpx.Response(201, json={"enqueued": [filename], "failed": []})

    def state(value, downloaded, speed):
        return httpx.Response(200, json={"directories": [{"files": [{
            "id": ident, "filename": filename, "size": 4, "state": value,
            "bytesTransferred": downloaded, "averageSpeed": speed,
        }]}]})

    with respx.mock as mock:
        mock.get(base + "/options").respond(200, json={"directories": {"downloads": str(tmp_path)}})
        mock.post(endpoint).mock(side_effect=enqueue)
        mock.get(endpoint).mock(side_effect=[httpx.Response(404), state("InProgress", 2, 10), state("Completed, Succeeded", 4, 0)])
        async with asyncio.timeout(3):
            path = await SlskdEngine().download(
                make_task(EngineType.SLSKD), {"username": "test user", "files": [{"path": filename, "size_bytes": 4}]},
                {}, settings, progress, asyncio.Event(), asyncio.Event(),
            )
    assert path == file
    assert [update.progress for update in progress.updates] == [50, 100]
    assert [update.files_done for update in progress.updates] == [0, 1]


def test_ytdlp_command_and_progress(tmp_path, monkeypatch):
    engine = YtDlpEngine(EngineManager(tmp_path / "bin"))
    ffmpeg = tmp_path / "ffmpeg.exe"
    monkeypatch.setattr(engine.manager, "find_binary", lambda name: ffmpeg if name == "ffmpeg" else None)
    settings = AppSettings(proxy_enabled=True, proxy_url="http://127.0.0.1:7897")
    url = "https://media.example/video"
    args = engine.build_command(
        tmp_path / "yt-dlp.exe", url, tmp_path, {"quality_id": "opus", "episodes": ["p1", "p3"]},
        {"audio_only": True, "audio_track": "251", "download_subtitles": True, "download_cover": True}, settings,
    )
    assert args[args.index("--audio-format") + 1] == "opus"
    assert args[args.index("--proxy") + 1] == settings.proxy_url
    assert args[args.index("--playlist-items") + 1] == "1,3"
    assert args[args.index("--ffmpeg-location") + 1] == str(ffmpeg)
    assert args[args.index("-f") + 1] == "251"
    assert {"-x", "--write-subs", "--embed-thumbnail", "--continue"} <= set(args)
    assert args[-2:] == ["--", url]
    update = engine.parse_progress("[download]  42.5% of 10.00MiB at 2.50MiB/s ETA 01:01:04")
    assert (update.progress, update.speed_bps, update.eta_seconds) == (42.5, 2.5 * 1024**2, 3664)
    assert engine.parse_progress("[info] 100% bitrate") is None
    with pytest.raises(EngineError, match="输出模板"):
        engine.build_command(Path("yt-dlp"), url, tmp_path, {}, {"output_template": "../%(title)s"}, settings)
    with pytest.raises(EngineError, match="输出模板"):
        engine.build_command(Path("yt-dlp"), url, tmp_path, {}, {"output_template": "%APPDATA%/%(title)s"}, settings)


@pytest.mark.parametrize(("quality", "selector_parts"), [
    ("4k_hdr", ("height<=2160", "dynamic_range!=SDR")),
    ("1080p60", ("height<=1080", "fps>30", "fps<=60")),
    ("1080p", ("height<=?1080",)),
    ("720p", ("height<=?720",)),
    ("audio_only", ("bestaudio/best",)),
    ("audio", ("bestaudio/best",)),
])
@pytest.mark.parametrize("episodes", [None, ["p1"], ["aBcDeFg1234"]])
def test_ytdlp_presets_and_single_video(tmp_path, quality, selector_parts, episodes):
    """画质预设转为格式选择器，单视频及旧的媒体 ID 不触发分集选择。"""
    engine = YtDlpEngine(EngineManager(tmp_path / "bin"))
    args = engine.build_command(
        Path("yt-dlp"), "https://youtu.be/aBcDeFg1234", tmp_path,
        {"quality_id": quality, "episodes": episodes}, {}, AppSettings(),
    )
    selector = args[args.index("-f") + 1]
    assert selector != quality and all(part in selector for part in selector_parts)
    assert ("-x" in args) == (quality in {"audio_only", "audio"})
    assert "--no-playlist" in args and not {"-I", "--playlist-items"}.intersection(args)


def test_ytdlp_single_video_format_appends_bestaudio_and_mp4_merge(tmp_path):
    """非纯音频任务传入单个纯视频轨道 ID 时自动补齐 +bestaudio 并合并为 MP4。"""
    engine = YtDlpEngine(EngineManager(tmp_path / "bin"))
    video_args = engine.build_command(
        Path("yt-dlp"), "https://youtu.be/aBcDeFg1234", tmp_path,
        {"quality_id": "137"}, {}, AppSettings(),
    )
    assert video_args[video_args.index("-f") + 1] == "137+bestaudio/137"
    assert video_args[video_args.index("--merge-output-format") + 1] == "mp4"

    paired_args = engine.build_command(
        Path("yt-dlp"), "https://youtu.be/aBcDeFg1234", tmp_path,
        {"quality_id": "401+bestaudio/401"}, {}, AppSettings(),
    )
    assert paired_args[paired_args.index("-f") + 1] == "401+bestaudio/401"
    assert paired_args[paired_args.index("--merge-output-format") + 1] == "mp4"

    audio_args = engine.build_command(
        Path("yt-dlp"), "https://youtu.be/aBcDeFg1234", tmp_path,
        {"quality_id": "251"}, {"audio_only": True}, AppSettings(),
    )
    assert audio_args[audio_args.index("-f") + 1] == "251"
    assert "--merge-output-format" not in audio_args


def test_bt_engines_extract_torrent_base64():
    """aria2 与 qBittorrent 均可校验并解析前端上传的 .torrent Base64 载荷。"""
    import base64

    raw = b"d8:announce15:http://t.local/e"
    b64 = base64.b64encode(raw).decode("ascii")
    assert Aria2Engine._extract_torrent_base64({"torrent_base64": b64}) == b64
    assert Aria2Engine._extract_torrent_base64({}) is None
    with pytest.raises(EngineError, match="无效"):
        Aria2Engine._extract_torrent_base64({"torrent_base64": "!!!not-base64!!!"})

    fname, decoded = QbitEngine._extract_torrent_file({
        "torrent_base64": b64, "torrent_filename": "demo",
    })
    assert fname == "demo.torrent" and decoded == raw
    assert QbitEngine._extract_torrent_file({}) is None


def test_bbdown_command_and_progress(tmp_path):
    engine = BBDownEngine(EngineManager(tmp_path / "bin"))
    settings = AppSettings(bilibili_cookie="SESSDATA=abc; other=xyz")
    url = "https://www.bilibili.com/video/BV1234567890"
    args = engine.build_command(
        tmp_path / "BBDown.exe", url, tmp_path, {"episodes": ["P1", "P3"], "quality_id": "80"},
        {"danmaku_to_ass": True, "audio_only": True, "prefer_codec": "hevc"}, settings,
    )
    assert args[1] == url
    values = {"-p": "1,3", "-q": "1080P 高清", "-e": "hevc", "-c": settings.bilibili_cookie, "--work-dir": str(tmp_path)}
    for flag, value in values.items():
        assert args[args.index(flag) + 1] == value
    assert {"-dd", "--audio-only"} <= set(args)
    update = engine.parse_progress("[########----------------]  25.5% / - 2.25 MB/s")
    assert (update.progress, update.speed_bps) == (25.5, 2_250_000)


@pytest.mark.asyncio
async def test_cli_cancel_reaps_process_tree(tmp_path, monkeypatch):
    """以真实子进程验证参数列表、回车进度和后代进程回收。"""
    child_script = "import time; time.sleep(60)"
    parent_script = (
        "import subprocess, sys, time;"
        f"child = subprocess.Popen([sys.executable, '-c', {child_script!r}]);"
        "print(child.pid, end='\\r', flush=True);"
        "time.sleep(60)"
    )
    cancel = asyncio.Event()
    launched = []
    start = asyncio.create_subprocess_exec
    descendant = None
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    async def spawn(*args, **kwargs):
        assert "shell" not in kwargs and isinstance(args[0], str)
        process = await start(*args, **kwargs)
        launched.append(process)
        return process

    async def consume(line):
        nonlocal descendant
        pid = int(line)
        assert pid > 0
        if os.name == "nt":
            descendant = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
            assert descendant
        cancel.set()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    started = monotonic()
    try:
        async with asyncio.timeout(8):
            with pytest.raises(asyncio.CancelledError):
                await interruptible(
                    run_cli([sys.executable, "-u", "-c", parent_script], tmp_path, "测试进程", consume),
                    cancel, asyncio.Event(),
                )
        if descendant is not None:
            assert kernel.WaitForSingleObject(descendant, 500) == 0
    finally:
        if descendant is not None:
            kernel.CloseHandle(descendant)
    assert monotonic() - started < 8
    assert launched and all(process.returncode is not None for process in launched)


@pytest.mark.asyncio
async def test_engine_manager_statuses_and_registry(tmp_path, monkeypatch):
    settings = AppSettings(download_dir=str(tmp_path))
    manager = EngineManager(tmp_path / "bin")
    path_ffmpeg = shutil.which("ffmpeg")
    with respx.mock(assert_all_called=True) as mock:
        mock.post(settings.aria2_rpc_url).respond(503)
        mock.get(settings.qbit_url + "/api/v2/app/version").respond(503)
        mock.get(settings.slskd_url + "/api/v0/application/version").respond(503)
        statuses = {item.name: item for item in await manager.list_statuses(settings)}
    assert set(statuses) == {"aria2c", "qBittorrent", "yt-dlp", "BBDown", "ffmpeg", "slskd"}
    assert statuses["ffmpeg"].installed is bool(path_ffmpeg)
    if path_ffmpeg:
        assert Path(statuses["ffmpeg"].path) == Path(path_ffmpeg).absolute()
        assert statuses["ffmpeg"].version

    executable = manager.bin_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    executable.parent.mkdir()
    executable.touch()
    executable.chmod(0o755)
    start = asyncio.create_subprocess_exec

    async def spawn(*args, **kwargs):
        assert args == (str(executable), "-version")
        return await start(sys.executable, "-c", "print('ffmpeg version 7.1.3-full_build')", **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    status = await manager.binary_status("ffmpeg")
    assert (status.installed, status.path, status.version) == (True, str(executable), "7.1.3-full_build")
    registry = EngineRegistry()
    registry.register(BasicHttpTreeEngine())
    register_default_engines(registry, manager)
    assert all(registry.get(engine) is not None for engine in EngineType)
    assert type(registry.get(EngineType.HTTP_TREE)) is HttpTreeEngine


@pytest.mark.asyncio
async def test_engine_update_validates_asset_before_replacement(tmp_path, monkeypatch):
    manager = EngineManager(tmp_path / "bin")
    settings = AppSettings()
    monkeypatch.setattr(manager, "_asset_pattern", lambda name: r"yt-dlp\.exe")

    async def version(name, binary, *, timeout=3):
        """用测试内容确认校验通过后才替换旧程序。"""
        return "2026.11.01" if binary.read_bytes() == b"MZold" else "2026.11.02"

    monkeypatch.setattr(manager, "_version", version)
    executable = manager.bin_dir / "yt-dlp.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"MZold")
    executable.chmod(0o755)
    release_url = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
    asset_url = "https://github.com/yt-dlp/yt-dlp/releases/download/2026.11.02/yt-dlp.exe"
    asset = b"MZnew"
    with respx.mock as mock:
        mock.get(release_url).respond(200, json={
            "tag_name": "2026.11.02", "assets": [{
                "name": "yt-dlp.exe", "browser_download_url": asset_url, "size": len(asset),
                "digest": "sha256:" + hashlib.sha256(asset).hexdigest(),
            }],
        })
        mock.get(asset_url).mock(side_effect=[httpx.Response(200, content=b"MZbad"), httpx.Response(200, content=asset)])
        ok, status, message = await manager.update_engine("ytdlp", settings)
        assert not ok and status.update_available
        assert "SHA-256" in message
        assert executable.read_bytes() == b"MZold"
        ok, status, _ = await manager.update_engine("yt-dlp", settings)
    assert ok and executable.read_bytes() == asset
    assert status.latest_version == "2026.11.02"
    assert not list(manager.bin_dir.glob(".update-*"))


def _zip_asset(entries):
    """在内存中构造上游发布包。"""
    output = BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for path, content in entries.items():
            archive.writestr(path, content)
    return output.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "repo", "tag", "filename", "version", "flag"), [
    ("aria2c", "aria2/aria2", "release-1.37.0", "aria2-1.37.0-win-64bit-build1.zip", "1.37.0", "--version"),
    ("BBDown", "nilaoda/BBDown", "1.6.3", "BBDown_1.6.3_20240814_win-x64.zip", "1.6.3", "--help"),
    ("ffmpeg", "GyanD/codexffmpeg", "8.1.1", "ffmpeg-8.1.1-essentials_build.zip", "8.1.1", "-version"),
    ("ffmpeg", "GyanD/codexffmpeg", "2025-12-02", "ffmpeg-2025-12-02-essentials_build.zip", "2025-12-02", "-version"),
    ("slskd", "slskd/slskd", "0.26.2", "slskd-0.26.2-win-x64.zip", "0.26.2", "--version"),
])
async def test_engine_installs_official_zip_without_digest(tmp_path, monkeypatch, name, repo, tag, filename, version, flag):
    """从无摘要发布包提取指定程序，并在原子替换前运行版本命令。"""
    manager = EngineManager(tmp_path / "bin")
    target = manager.bin_dir / f"{name}.exe"
    monkeypatch.setattr(manager, "find_binary", lambda _: target if target.is_file() else None)
    with monkeypatch.context() as windows:
        windows.setattr(engine_manager_module, "os", SimpleNamespace(name="nt"))
        windows.setattr(engine_manager_module.platform, "machine", lambda: "AMD64")
        pattern = manager._asset_pattern(name)
    monkeypatch.setattr(manager, "_asset_pattern", lambda _: pattern)

    executable = b"MZofficial"
    asset = _zip_asset({f"package/bin/{name.upper()}.EXE": executable, "../../outside.txt": b"unused"})
    asset_url = f"https://github.com/{repo}/releases/download/{tag}/{filename}"
    redirect_url = "https://release-assets.githubusercontent.com/asset?signature=test"
    probes = []
    start = asyncio.create_subprocess_exec

    async def spawn(*args, **kwargs):
        """用真实子进程模拟已校验的 Windows 程序输出版本。"""
        binary = Path(args[0])
        assert args[1:] == (flag,)
        assert binary.name == target.name and binary.read_bytes() == executable
        if binary != target:
            assert binary.parent.parent == target.parent and not target.exists()
        probes.append(binary)
        return await start(sys.executable, "-c", f"print('{name} version {version}')", **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    with respx.mock(assert_all_called=True) as mock:
        mock.get(f"https://api.github.com/repos/{repo}/releases/latest").respond(200, json={
            "tag_name": tag, "assets": [{"name": filename, "size": len(asset), "browser_download_url": asset_url}],
        })
        mock.get(asset_url).respond(302, headers={"Location": redirect_url})
        mock.get(redirect_url).respond(200, content=asset)
        ok, status, _ = await manager.update_engine(name, AppSettings())
    assert ok and status.installed and status.version == status.latest_version == version
    assert len(probes) == 2 and probes[0] != target and probes[-1] == target
    assert list(manager.bin_dir.iterdir()) == [target]
    assert not (tmp_path / "outside.txt").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(("member", "executable", "size_delta", "exit_code", "expected"), [
    (r"..\ARIA2C.EXE", b"MZnew", 0, 0, "程序路径无效"),
    ("ARIA2C.EXE", b"badpe", 0, 0, "PE 文件头"),
    ("ARIA2C.EXE", b"MZnew", 0, 1, "版本命令检测"),
    ("ARIA2C.EXE", b"MZnew", 1, 0, "大小与发布记录不符"),
])
async def test_engine_rejects_invalid_unsigned_zip(tmp_path, monkeypatch, member, executable, size_delta, exit_code, expected):
    """校验失败时保留原程序，只对已通过文件检查的候选程序运行版本命令。"""
    manager = EngineManager(tmp_path / "bin")
    target = manager.bin_dir / "aria2c.exe"
    target.parent.mkdir()
    target.write_bytes(b"MZold")
    target.chmod(0o755)
    monkeypatch.setattr(manager, "_asset_pattern", lambda _: r"aria2\.zip")
    asset = _zip_asset({member: executable})
    asset_url = "https://github.com/aria2/aria2/releases/download/release-1.37.0/aria2.zip"
    start = asyncio.create_subprocess_exec
    smoke_tests = []

    async def spawn(*args, **kwargs):
        """确认候选程序退出失败时旧版本仍在原位。"""
        binary = Path(args[0])
        code = 0
        version = "1.36.0"
        if binary != target:
            assert binary.read_bytes() == executable and target.read_bytes() == b"MZold"
            smoke_tests.append(binary)
            code, version = exit_code, "1.37.0"
        return await start(sys.executable, "-c", f"print('{version}'); raise SystemExit({code})", **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    with respx.mock(assert_all_called=True) as mock:
        mock.get("https://api.github.com/repos/aria2/aria2/releases/latest").respond(200, json={
            "tag_name": "release-1.37.0",
            "assets": [{"name": "aria2.zip", "size": len(asset) + size_delta, "browser_download_url": asset_url}],
        })
        mock.get(asset_url).respond(200, content=asset)
        ok, _, message = await manager.update_engine("aria2c", AppSettings())
    assert not ok and expected in message
    assert bool(smoke_tests) == bool(exit_code)
    assert target.read_bytes() == b"MZold" and list(manager.bin_dir.iterdir()) == [target]


@pytest.mark.asyncio
@pytest.mark.parametrize("checksum_name", ["yt-dlp.exe.sha256", "SHA2-256SUMS"])
async def test_engine_rejects_digest_mismatch_from_companion(tmp_path, monkeypatch, checksum_name):
    """官方伴生校验文件无论采用单文件还是清单格式，匹配到的摘要都必须核验。"""
    manager = EngineManager(tmp_path / "bin")
    monkeypatch.setattr(manager, "find_binary", lambda _: None)
    monkeypatch.setattr(manager, "_asset_pattern", lambda _: r"yt-dlp\.exe")
    base = "https://github.com/yt-dlp/yt-dlp/releases/download/2026.11.02/"
    digest = hashlib.sha256(b"MZnew").hexdigest()
    checksum = f"{digest}\n" if checksum_name.endswith(".sha256") else f"{digest} *yt-dlp.exe\n"
    with respx.mock(assert_all_called=True) as mock:
        mock.get("https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest").respond(200, json={
            "tag_name": "2026.11.02", "assets": [
                {"name": "yt-dlp.exe", "size": 5, "browser_download_url": base + "yt-dlp.exe"},
                {"name": checksum_name, "size": len(checksum), "browser_download_url": base + checksum_name},
            ],
        })
        mock.get(base + checksum_name).respond(200, text=checksum)
        mock.get(base + "yt-dlp.exe").respond(200, content=b"MZbad")
        ok, _, message = await manager.update_engine("yt-dlp", AppSettings())
    assert not ok and "SHA-256" in message
    assert not list(manager.bin_dir.iterdir())


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_fields", [
    {"browser_download_url": "https://github.com/other/yt-dlp/releases/download/2026.11.02/yt-dlp.exe"},
    {"browser_download_url": "https://github.com/yt-dlp/yt-dlp/releases/download/2026.11.02/yt-dlp.exe?extra=1"},
    {"browser_download_url": "https://github.com/yt-dlp/yt-dlp/releases/download/2026.11.02/yt-dlp.exe#extra"},
    {"size": 0},
    {"size": 256 * 1024**2 + 1},
])
async def test_engine_rejects_invalid_asset_metadata(tmp_path, monkeypatch, invalid_fields):
    """来源或大小不符合约定时拒绝下载安装包。"""
    manager = EngineManager(tmp_path / "bin")
    monkeypatch.setattr(manager, "find_binary", lambda _: None)
    monkeypatch.setattr(manager, "_asset_pattern", lambda _: r"yt-dlp\.exe")
    asset = {
        "name": "yt-dlp.exe", "size": 5,
        "browser_download_url": "https://github.com/yt-dlp/yt-dlp/releases/download/2026.11.02/yt-dlp.exe",
        **invalid_fields,
    }
    with respx.mock(assert_all_called=True) as mock:
        mock.get("https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest").respond(200, json={
            "tag_name": "2026.11.02", "assets": [asset],
        })
        ok, status, _ = await manager.update_engine("yt-dlp", AppSettings())
        assert len(mock.calls) == 1
    assert not ok and not status.hot_updatable and not manager.bin_dir.exists()


@asynccontextmanager
async def open_engine_api(tmp_path):
    """使用真实的 API 生命周期和独立的设置数据库。"""
    app = create_app(Settings(
        data_dir=tmp_path, db_path=tmp_path / "core.sqlite", bin_dir=tmp_path / "bin", session_token="",
    ))
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver",
    ) as client:
        yield client, app.state.services.engine_manager


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_ytdlp", [False, True])
async def test_engine_install_all_api(tmp_path, monkeypatch, fail_ytdlp):
    """逐个安装缺失的基础引擎，跳过已有程序并汇总部分失败。"""
    async with open_engine_api(tmp_path) as (client, manager):
        installed = {"aria2c"}
        attempted = []
        monkeypatch.setattr(manager, "find_binary", lambda name: manager.bin_dir / f"{name}.exe" if name in installed else None)

        async def version(name, binary):
            """按测试记录报告程序版本。"""
            return "1.0.0"

        async def update(name, settings):
            """记录实际尝试安装的引擎，并模拟下载成功或失败。"""
            attempted.append(name)
            if fail_ytdlp and name == "yt-dlp":
                return False, await manager.binary_status(name), "网络不可用"
            installed.add(name)
            return True, await manager.binary_status(name), "下载引擎已安装"

        monkeypatch.setattr(manager, "_version", version)
        monkeypatch.setattr(manager, "update_engine", update)
        settings = AppSettings()
        with respx.mock(assert_all_called=True) as mock:
            mock.post(settings.aria2_rpc_url).respond(503)
            mock.get(settings.qbit_url + "/api/v2/app/version").respond(503)
            mock.get(settings.slskd_url + "/api/v0/application/version").respond(503)
            response = await client.post("/api/engines/install-all")
    assert response.status_code == 200
    result = response.json()
    assert attempted == ["yt-dlp", "BBDown", "ffmpeg"]
    assert result["ok"] is not fail_ytdlp
    assert result["failed"] == ({"yt-dlp": "网络不可用"} if fail_ytdlp else {})
    assert result["installed"] == [name for name in attempted if name in installed]
    assert len(result["engines"]) == 6
    assert {engine["name"] for engine in result["engines"] if engine["installed"]} == installed
    assert "已就绪 1 个" in result["message"]


@pytest.mark.asyncio
async def test_engine_configure_api_saves_patch_and_checks_webui(tmp_path, monkeypatch):
    """保存局部设置、切换默认 BT 引擎并以真实 WebUI 请求判断连接状态。"""
    async with open_engine_api(tmp_path) as (client, manager):
        monkeypatch.setattr(manager, "find_binary", lambda _: None)
        original = (await client.get("/api/settings")).json()
        original["max_concurrent_tasks"] = 2
        assert (await client.put("/api/settings", json=original)).status_code == 200
        patch = {"qbit_url": "http://127.0.0.1:18080", "qbit_username": "user", "qbit_password": "pass"}
        base = patch["qbit_url"] + "/api/v2/"
        with respx.mock(assert_all_called=True) as mock:
            login = mock.post(base + "auth/login").respond(200, text="Ok.")
            version = mock.get(base + "app/version").mock(side_effect=[
                httpx.Response(200, text="v5.1.0"), httpx.Response(503),
            ])
            response = await client.post("/api/engines/QBIT/configure", json={
                "settings_patch": patch, "set_as_default_bt": True,
            })
            assert response.status_code == 200
            result = response.json()
            expected = {**original, **patch, "qbit_password": "", "has_qbit_password": True, "bt_engine": "qbit"}
            assert result["ok"] and result["connected"]
            assert result["engine"]["name"] == "qBittorrent" and result["engine"]["version"] == "5.1.0"
            assert result["settings"] == expected and "连接成功" in result["message"]
            assert parse_qs(login.calls.last.request.content.decode()) == {"username": ["user"], "password": ["pass"]}

            skipped = await client.post("/api/engines/qBittorrent/configure", json={
                "settings_patch": {"qbit_password": "changed"}, "test_connection": False,
            })
            assert skipped.status_code == 200 and skipped.json()["ok"] and not skipped.json()["connected"]
            assert login.call_count == version.call_count == 1
            assert skipped.json()["settings"] == expected

            failed = await client.post("/api/engines/qBittorrent/configure", json={"settings_patch": {}})
            assert failed.status_code == 200 and failed.json()["ok"] and not failed.json()["connected"]
            assert "无法连接 qBittorrent" in failed.json()["message"]
            assert parse_qs(login.calls.last.request.content.decode())["password"] == ["changed"]

        for invalid_patch in ({"max_concurrent_tasks": 99}, {"qbit_url": "file:///tmp"}, {"bt_engine": "http_tree"}):
            invalid = await client.post("/api/engines/qbit/configure", json={"settings_patch": invalid_patch})
            assert invalid.status_code == 422 and invalid.json()["code"] == "VALIDATION_ERROR"
        assert (await client.get("/api/settings")).json() == expected


@pytest.mark.asyncio
async def test_process_scope_separate_stderr_keeps_stdout_json_clean():
    """P0-2：process_scope(..., separate_stderr=True) 独立捕获 stderr，避免 yt-dlp 警告污染 stdout JSON。"""
    script = "import sys, json; sys.stderr.write('WARNING: JS runtime missing\\n'); sys.stdout.write(json.dumps({'ok': True}))"
    async with engine_manager_module.process_scope(
        [sys.executable, "-c", script], separate_stderr=True
    ) as proc:
        stdout, stderr = await proc.communicate()
    assert json.loads(stdout.decode("utf-8")) == {"ok": True}
    assert b"WARNING: JS runtime missing" in stderr


def test_streaming_engines_normalize_chinese_labels_and_bbdown_proxy_audio_only(tmp_path, monkeypatch):
    """P1-2：YtDlpEngine 与 BBDownEngine 兼容旧中文编码/代理文案；BBDown 支持代理环境变量与 quality_id=audio_only。"""
    settings = AppSettings(proxy_enabled=True, proxy_url="http://127.0.0.1:7897", bilibili_cookie="SESSDATA=ok")
    yt = YtDlpEngine(EngineManager(tmp_path / "bin"))
    yt_args = yt.build_command(
        Path("yt-dlp.exe"), "https://youtu.be/abc", tmp_path,
        {"quality_id": "1080p", "prefer_codec": "HEVC (H.265)", "prefer_audio": "无损 FLAC", "proxy_policy": "强制直连"},
        {}, settings,
    )
    assert yt_args[yt_args.index("--proxy") + 1] == ""
    assert yt_args[yt_args.index("-S") + 1] == "vcodec:hevc,acodec:flac"

    bb = BBDownEngine(EngineManager(tmp_path / "bin"))
    bb_args = bb.build_command(
        Path("BBDown.exe"), "https://www.bilibili.com/video/BV1xx411c7mD", tmp_path,
        {"quality_id": "audio_only"}, {"prefer_codec": "H.264 (AVC)"}, settings,
    )
    assert "--audio-only" in bb_args
    assert bb_args[bb_args.index("-e") + 1] == "avc"

    proxy_env = bb.build_env({"proxy_policy": "强制代理"}, {}, settings)
    assert proxy_env["HTTPS_PROXY"] == "http://127.0.0.1:7897"
    direct_env = bb.build_env({}, {"proxy_policy": "强制直连"}, settings)
    assert "HTTPS_PROXY" not in direct_env and direct_env["NO_PROXY"] == "*"


@pytest.mark.asyncio
async def test_aria2_skips_socks5_and_prefetches_torrent_locally(tmp_path, monkeypatch):
    """P1-4：Aria2Engine 不向 aria2c 透传 socks5://，且本地降级模式先经 httpx 预取 .torrent。"""
    settings = AppSettings(download_dir=str(tmp_path), proxy_enabled=True, proxy_url="socks5://127.0.0.1:1080")
    engine = Aria2Engine(EngineManager(tmp_path / "bin"))
    monkeypatch.setattr(engine, "require_binary", lambda: tmp_path / "aria2c.exe")
    torrent_bytes = b"d8:announce16:http://t.local/ann"
    captured_args = []

    async def fake_cli(args, output, name, consume, **kwargs):
        captured_args.extend(args)
        assert (output / ".ed-upload.torrent").read_bytes() == torrent_bytes

    monkeypatch.setattr("app.engines.aria2_engine.run_cli", fake_cli)
    with respx.mock as mock:
        mock.get("https://nyaa.si/download/123.torrent").respond(200, content=torrent_bytes)
        await engine._download_local("https://nyaa.si/download/123.torrent", tmp_path / "out", settings, Progress())
    assert not any(a.startswith("--all-proxy=") for a in captured_args)
    assert captured_args[-1].endswith(".ed-upload.torrent")


@pytest.mark.asyncio
async def test_qbit_prefetches_torrent_and_normalizes_negative_total_size(tmp_path, monkeypatch):
    """P1-4：QbitEngine 经 httpx 预取 .torrent 文件上传，并将 metaDL 的 total_size <= 0 归一化为 None。"""
    monkeypatch.setattr("app.engines.qbit_engine._POLL_SECONDS", 0.01)
    settings = AppSettings(download_dir=str(tmp_path))
    engine = QbitEngine(EngineManager(tmp_path / "bin"))
    task = make_task(EngineType.QBIT)
    output = task_directory(task, settings)
    tag = f"ed-{task.id}"
    torrent_bytes = b"d8:announce16:http://t.local/ann"
    base = settings.qbit_url + "/api/v2"
    polls = 0

    def info(request):
        nonlocal polls
        polls += 1
        if polls == 1:
            return httpx.Response(200, json=[])
        if polls == 2:
            return httpx.Response(200, json=[{
                "tags": tag, "state": "metaDL", "hash": "a" * 40, "progress": 0.0,
                "dlspeed": 0, "total_size": -1, "completed": 0, "num_seeds": 0, "eta": -1,
                "save_path": str(output),
            }])
        return httpx.Response(200, json=[{
            "tags": tag, "state": "uploading", "hash": "a" * 40, "progress": 1.0,
            "dlspeed": 0, "total_size": 100, "completed": 100, "num_seeds": 2, "eta": 0,
            "save_path": str(output),
        }])

    progress = Progress()
    with respx.mock as mock:
        mock.get("https://nyaa.si/download/999.torrent").respond(200, content=torrent_bytes)
        add = mock.post(base + "/torrents/add").respond(200, text="Ok.")
        mock.get(base + "/torrents/info").mock(side_effect=info)
        await engine.download(
            task, {"torrent_url": "https://nyaa.si/download/999.torrent"}, {}, settings,
            progress, asyncio.Event(), asyncio.Event(),
        )
    assert b'filename="999.torrent"' in add.calls.last.request.content
    assert progress.updates[0].total_bytes is None
    assert progress.updates[0].downloaded_bytes == 0


@pytest.mark.asyncio
async def test_http_tree_selected_files_retry_and_cloud_reresolve(tmp_path, monkeypatch):
    """HttpTreeEngine 支持 options.selected_files 过滤、指数退避续传及 cloud 403 直链重解析。"""
    settings = AppSettings(download_dir=str(tmp_path))
    engine = HttpTreeEngine(retry_delays=(0.01, 0.02))
    task = make_task()
    payload = {
        "files": [
            {"path": "01.flac", "url": "https://media.example/01.flac", "size_bytes": 6},
            {"path": "02.flac", "url": "https://media.example/02.flac", "size_bytes": 6},
        ]
    }
    with respx.mock as mock:
        r1 = mock.get("https://media.example/01.flac").mock(side_effect=[
            httpx.Response(503),
            httpx.Response(200, content=b"abcdef"),
        ])
        r2 = mock.get("https://media.example/02.flac").respond(200, content=b"unused")
        result = await engine.download(
            task, payload, {"selected_files": ["01.flac"]}, settings, Progress(), asyncio.Event(), asyncio.Event()
        )
    assert r1.call_count == 2 and not r2.called
    assert result.name == "01.flac" and result.read_bytes() == b"abcdef"

    # cloud 任务遇到 403 签名过期时重新 resolve 获取新地址并完成下载
    cloud_task = task.model_copy(update={"id": "tsk-cloud", "category": MediaCategory.CLOUD, "provider": "quark"})

    class FakeDriver:
        def __init__(self, client, cred):
            pass

        async def resolve(self, link, item):
            return SimpleNamespace(ok=True, download_url="https://cdn.example/fresh.bin", headers={})

    monkeypatch.setitem(__import__("app.engines.http_tree_engine", fromlist=["_CLOUD_DRIVERS"])._CLOUD_DRIVERS, "quark", FakeDriver)
    with respx.mock as mock:
        mock.get("https://cdn.example/expired.bin").respond(403)
        mock.get("https://cdn.example/fresh.bin").respond(200, content=b"cloud-ok")
        saved = await engine.download(
            cloud_task,
            {"url": "https://cdn.example/expired.bin", "path": "doc.bin", "share_url": "https://pan.quark.cn/s/abc123", "id": "f1"},
            {}, settings, Progress(), asyncio.Event(), asyncio.Event(),
        )
    assert saved.read_bytes() == b"cloud-ok"


@pytest.mark.asyncio
async def test_configure_engine_preserves_empty_secrets_and_validates_qbit_path(tmp_path):
    """P1-04 & P1-06：引擎配置接口传空串时保留既有密钥、传 null 时清除，并拦截危险 qbit_path。"""
    async with open_engine_api(tmp_path) as (client, _manager):
        first = await client.post("/api/engines/aria2c/configure", json={
            "settings_patch": {"aria2_rpc_secret": "rpc-secret-1"},
            "test_connection": False,
        })
        assert first.status_code == 200
        assert first.json()["settings"]["has_aria2_rpc_secret"] is True

        # 回传空串保留原密钥
        keep = await client.post("/api/engines/aria2c/configure", json={
            "settings_patch": {"aria2_rpc_secret": ""},
            "test_connection": False,
        })
        assert keep.status_code == 200
        assert keep.json()["settings"]["has_aria2_rpc_secret"] is True

        # 显式传 null 清除密钥
        cleared = await client.post("/api/engines/aria2c/configure", json={
            "settings_patch": {"aria2_rpc_secret": None},
            "test_connection": False,
        })
        assert cleared.status_code == 200
        assert cleared.json()["settings"]["has_aria2_rpc_secret"] is False

        # 拒绝非 qbittorrent.exe、UNC 路径以及无 PE 文件头的伪造 qbittorrent.exe
        fake_bad = tmp_path / "qbittorrent.exe"
        fake_bad.write_bytes(b"NOT_PE")
        for bad_path in ("C:\\Windows\\System32\\calc.exe", "\\\\evil\\share\\qbittorrent.exe", str(fake_bad)):
            resp = await client.post("/api/engines/qbit/configure", json={
                "settings_patch": {"qbit_path": bad_path},
                "test_connection": False,
            })
            assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION_ERROR"
            resp2 = await client.patch("/api/settings", json={"qbit_path": bad_path})
            assert resp2.status_code == 422 and resp2.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_fetch_torrent_bytes_cap_and_http_tree_sub_files(tmp_path, monkeypatch):
    """P2-04 & P2-06：种子预取超出 10 MiB 上限中止；HttpTreeEngine 上报 sub_files 并由编排器持久化。"""
    from app.engines import base as engine_base

    settings = AppSettings(download_dir=str(tmp_path))
    monkeypatch.setattr(engine_base, "MAX_TORRENT_BYTES", 32)
    with respx.mock as mock:
        mock.get("https://tracker.example/oversized.torrent").respond(
            200, content=b"d8:announce" + b"x" * 64,
        )
        assert await engine_base.fetch_torrent_bytes("https://tracker.example/oversized.torrent", settings) is None

    engine = HttpTreeEngine(retry_delays=(0.01,))
    progress = Progress()
    task = make_task()
    with respx.mock as mock:
        mock.get("https://media.example/a.flac").respond(200, content=b"aaa")
        mock.get("https://media.example/b.flac").respond(200, content=b"bbbbbb")
        await engine.download(
            task,
            {
                "files": [
                    {"path": "01/a.flac", "url": "https://media.example/a.flac", "size_bytes": 3},
                    {"path": "01/b.flac", "url": "https://media.example/b.flac", "size_bytes": 6},
                ]
            },
            {}, settings, progress, asyncio.Event(), asyncio.Event(),
        )
    last_sub_files = progress.updates[-1].sub_files
    assert last_sub_files is not None and len(last_sub_files) == 2
    assert [(sf.name, sf.status, sf.progress, sf.downloaded_bytes) for sf in last_sub_files] == [
        ("01/a.flac", "completed", 100.0, 3),
        ("01/b.flac", "completed", 100.0, 6),
    ]

    # P2-06：超出 200 个文件时不发生截断，完整上报全部 sub_files
    many_files = [{"path": f"disc/{i:03d}.bin", "url": f"https://media.example/m/{i}.bin", "size_bytes": 1} for i in range(205)]
    progress_many = Progress()
    with respx.mock as mock:
        mock.get(url__regex=r"https://media\.example/m/\d+\.bin").respond(200, content=b"x")
        await engine.download(
            make_task().model_copy(update={"id": "tsk-many"}),
            {"files": many_files},
            {}, settings, progress_many, asyncio.Event(), asyncio.Event(),
        )
    assert len(progress_many.updates[-1].sub_files or []) == 205

    # P1-06：EngineManager.find_binary / binary_status 拒绝 PATH 非 PE 伪造 qbittorrent.exe 且不执行本地版本探测
    manager = EngineManager(tmp_path / "empty-bin")
    bad_qb = tmp_path / "qbittorrent.exe"
    bad_qb.write_bytes(b"NOT_PE")
    monkeypatch.setattr(shutil, "which", lambda name: str(bad_qb) if name == "qBittorrent" else None)
    assert manager.find_binary("qBittorrent") is None
    good_qb = tmp_path / "good" / "qbittorrent.exe"
    good_qb.parent.mkdir()
    good_qb.write_bytes(b"MZfake-pe")
    monkeypatch.setattr(shutil, "which", lambda name: str(good_qb) if name == "qBittorrent" else None)
    spawned = False

    async def forbid_spawn(*args, **kwargs):
        nonlocal spawned
        spawned = True
        raise AssertionError("不得对 qBittorrent 启动本地版本子进程")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbid_spawn)
    qb_status = await manager.binary_status("qBittorrent")
    assert qb_status.installed and qb_status.path == str(good_qb) and qb_status.version is None and not spawned

    # P1-06：外部 PATH 上的 2 字节伪 PE ("MZ") 被 _is_valid_pe 拒绝，完整 PE 头则放行
    fake_ext_ffmpeg = tmp_path / "ext" / "ffmpeg.exe"
    fake_ext_ffmpeg.parent.mkdir()
    fake_ext_ffmpeg.write_bytes(b"MZ")
    monkeypatch.setattr(shutil, "which", lambda name: str(fake_ext_ffmpeg) if name == "ffmpeg" else None)
    assert manager.find_binary("ffmpeg") is None
    real_pe = bytearray(b"MZ" + b"\x00" * 62 + b"PE\x00\x00")
    real_pe[0x3C:0x40] = (64).to_bytes(4, "little")
    fake_ext_ffmpeg.write_bytes(bytes(real_pe))
    assert manager.find_binary("ffmpeg") == fake_ext_ffmpeg


@pytest.mark.asyncio
async def test_ytdlp_js_runtime_args_and_youtube_403_fallback_retry(tmp_path, monkeypatch):
    """验证 yt-dlp 自动传入可用 JS 运行时、YouTube 403 自动切备用客户端重试以及失败精准归因。"""
    node_exe = tmp_path / "node.exe"
    deno_exe = tmp_path / "deno.exe"
    engine = YtDlpEngine(EngineManager(tmp_path / "bin"))
    monkeypatch.setattr(engine, "require_binary", lambda: tmp_path / "yt-dlp.exe")
    monkeypatch.setattr(
        engine.manager,
        "find_binary",
        lambda name: {"node": node_exe, "deno": deno_exe}.get(name),
    )

    cmd = engine.build_command(
        tmp_path / "yt-dlp.exe", "https://music.youtube.com/watch?v=idL4Aq2QzxQ", tmp_path,
        {}, {"audio_only": True}, AppSettings(),
    )
    assert f"deno:{deno_exe}" in cmd and f"node:{node_exe}" in cmd
    assert "--remote-components" in cmd and "ejs:github" in cmd

    # 1. 首次 YouTube 请求返回 403，自动使用备用播放器客户端重试并成功返回
    calls: list[list[str]] = []

    async def retry_success(args, output, name, consume):
        calls.append(args)
        if len(calls) == 1:
            await consume("ERROR: unable to download video data: HTTP Error 403: Forbidden")
            raise EngineError("yt-dlp 下载失败（退出码 1）")
        out_file = output / "song.flac"
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(b"flac")
        await consume(f"ED_FILE:{out_file}")

    monkeypatch.setattr("app.engines.ytdlp_engine.run_cli", retry_success)
    task = make_task(EngineType.YTDLP)
    saved = await engine.download(
        task, {"url": "https://music.youtube.com/watch?v=idL4Aq2QzxQ"}, {"audio_only": True},
        AppSettings(download_dir=str(tmp_path)), Progress(), asyncio.Event(), asyncio.Event(),
    )
    assert len(calls) == 2 and saved.name == "song.flac"
    assert "youtube:player_client=tv_simply,web_safari,ios" in calls[1]

    # 2. 验证常见失败原因准确映射为对应 error_code 和 recovery_action
    cases = [
        (
            "WARNING: [youtube] Unable to connect to proxy (WinError 10061)",
            AppSettings(download_dir=str(tmp_path), proxy_enabled=True, proxy_url="http://127.0.0.1:14522"),
            "PROXY_ERROR", "open_settings:proxy",
        ),
        (
            "ERROR: ffprobe and ffmpeg not found. Please install one.",
            AppSettings(download_dir=str(tmp_path)),
            "ENGINE_MISSING", "open_settings:engines",
        ),
        (
            "WARNING: [youtube] n challenge solving failed: No supported JavaScript runtime",
            AppSettings(download_dir=str(tmp_path)),
            "ENGINE_OUTDATED", "open_settings:engines",
        ),
        (
            "ERROR: unable to download video data: HTTP Error 403: Forbidden",
            AppSettings(download_dir=str(tmp_path)),
            "STREAM_FORBIDDEN", "open_settings:engines",
        ),
    ]
    for log_line, cfg, expected_code, expected_action in cases:
        async def always_fail(args, output, name, consume, *, line=log_line):
            await consume(line)
            raise EngineError("yt-dlp 下载失败（退出码 1）")

        monkeypatch.setattr("app.engines.ytdlp_engine.run_cli", always_fail)
        with pytest.raises(EngineError) as exc_info:
            await engine.download(
                task, {"url": "https://music.youtube.com/watch?v=K2UxSWvmpds"}, {"audio_only": True},
                cfg, Progress(), asyncio.Event(), asyncio.Event(),
            )
        assert exc_info.value.error_code == expected_code
        assert exc_info.value.recovery_action == expected_action


@pytest.mark.asyncio
async def test_bbdown_failure_classification(tmp_path, monkeypatch):
    """验证 BBDown 针对大会员限制、412 风控、地区版权和缺失 FFmpeg 返回结构化错误码。"""
    engine = BBDownEngine(EngineManager(tmp_path / "bin"))
    monkeypatch.setattr(engine, "require_binary", lambda: tmp_path / "BBDown.exe")
    task = make_task(EngineType.BBDOWN)
    settings = AppSettings(download_dir=str(tmp_path))

    cases = [
        ("错误：该视频需要大会员或登录", "AUTH_EXPIRED", "relogin:bilibili"),
        ("请求触发风控 412，请稍后再试", "CAPTCHA_REQUIRED", "manual_verify"),
        ("由于地区限制，当前区域不可播放", "DOWNLOAD_FAILED", "retry"),
        ("未找到 ffmpeg，混流失败", "ENGINE_MISSING", "open_settings:engines"),
    ]
    for log_line, expected_code, expected_action in cases:
        async def fail_bb(args, output, name, consume, env=None, *, line=log_line):
            await consume(line)
            raise EngineError("BBDown 下载失败（退出码 1）")

        monkeypatch.setattr("app.engines.bbdown_engine.run_cli", fail_bb)
        with pytest.raises(EngineError) as exc_info:
            await engine.download(
                task, {"url": "https://www.bilibili.com/video/BV11sCRzdEA2"}, {"audio_only": True},
                settings, Progress(), asyncio.Event(), asyncio.Event(),
            )
        assert exc_info.value.error_code == expected_code
        assert exc_info.value.recovery_action == expected_action


@pytest.mark.asyncio
async def test_aria2_local_failure_classification_and_cli_sanitization(tmp_path, monkeypatch):
    """验证 aria2c 本地模式精准错误分类与 CLI 日志凭据脱敏。"""
    from app.engines.manager import sanitize_cli_error

    sanitized = sanitize_cli_error("ERROR Proxy http://alice:s3cr3tPass@127.0.0.1:7890 failed\n")
    assert "s3cr3tPass" not in sanitized and "alice:***@127.0.0.1:7890" in sanitized

    engine = Aria2Engine(EngineManager(tmp_path / "bin"))
    monkeypatch.setattr(engine, "require_binary", lambda: tmp_path / "aria2c.exe")
    settings = AppSettings(download_dir=str(tmp_path), proxy_enabled=True, proxy_url="http://127.0.0.1:7890")

    async def proxy_fail(args, output, name, consume):
        await consume("[ERROR] Failed to connect proxy 127.0.0.1:7890 (WinError 10061)")
        raise EngineError("aria2c 下载失败（退出码 1）")

    monkeypatch.setattr("app.engines.aria2_engine.run_cli", proxy_fail)
    with pytest.raises(EngineError) as exc_info:
        await engine._download_local("https://media.example/file.zip", tmp_path / "out", settings, Progress())
    assert exc_info.value.error_code == "PROXY_ERROR"
    assert exc_info.value.recovery_action == "open_settings:proxy"

    async def disk_fail(args, output, name, consume):
        await consume("[ERROR] No space left on device")
        raise EngineError("aria2c 下载失败（退出码 9）")

    monkeypatch.setattr("app.engines.aria2_engine.run_cli", disk_fail)
    with pytest.raises(EngineError) as disk_exc:
        await engine._download_local("https://media.example/file.zip", tmp_path / "out", AppSettings(), Progress())
    assert disk_exc.value.error_code == "DOWNLOAD_FAILED"


@pytest.mark.asyncio
async def test_windows_path_sanitization_drops_untrusted_mount_points_and_classifies_448(tmp_path, monkeypatch):
    """验证 Windows PATH 清洗可解开安全联接点并剔除 WinError 448 装入点，同时精准分类 448 错误。"""
    good_dir = tmp_path / "good_bin"
    real_target = tmp_path / "real_cua"
    bad_mount = tmp_path / "untrusted_mount"
    missing_dir = tmp_path / "missing_dir"
    good_dir.mkdir()
    real_target.mkdir()
    bad_mount.mkdir()

    monkeypatch.setattr(engine_manager_module.os, "name", "nt")
    monkeypatch.setattr(engine_manager_module.os, "pathsep", ";")
    monkeypatch.setattr(
        engine_manager_module,
        "_has_reparse_point",
        lambda path: path.name in {"untrusted_mount", "junction_dir"},
    )

    def fake_realpath(value, strict=False):
        name = Path(value).name
        if name == "untrusted_mount":
            raise OSError(448, "无法遍历该路径，因为它包含不受信任的装入点", value)
        if name == "junction_dir":
            return str(real_target)
        return str(value)

    monkeypatch.setattr(engine_manager_module.os.path, "realpath", fake_realpath)
    junction_dir = tmp_path / "junction_dir"
    raw = f"{good_dir};{bad_mount};{junction_dir};{missing_dir};{good_dir}"
    env = engine_manager_module.sanitized_subprocess_env({"Path": raw, "OTHER": "1"})
    entries = env["PATH"].split(";")
    assert str(good_dir) in entries
    assert str(real_target) in entries
    assert str(bad_mount) not in entries
    assert str(junction_dir) not in entries
    assert str(missing_dir) not in entries
    assert len(entries) == 2
    assert "Path" not in env and env["OTHER"] == "1"

    engine = YtDlpEngine(EngineManager(tmp_path / "bin"))
    monkeypatch.setattr(engine, "require_binary", lambda: tmp_path / "yt-dlp.exe")

    async def fail_448(args, output, name, consume):
        await consume("ERROR: [WinError 448] 无法遍历该路径，因为它包含不受信任的装入点。")
        raise EngineError("yt-dlp 下载失败（退出码 1）")

    monkeypatch.setattr("app.engines.ytdlp_engine.run_cli", fail_448)
    with pytest.raises(EngineError) as exc_info:
        await engine.download(
            make_task(EngineType.YTDLP), {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
            {}, AppSettings(download_dir=str(tmp_path)), Progress(), asyncio.Event(), asyncio.Event(),
        )
    assert exc_info.value.error_code == "DOWNLOAD_FAILED"
    assert exc_info.value.recovery_action == "open_settings:general"
