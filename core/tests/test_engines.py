"""验证下载引擎的协议、进度、停止行为与更新安全性。"""

import asyncio
import ctypes
import hashlib
import json
import os
import shutil
import sys
from datetime import UTC, datetime
from ctypes import wintypes
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from app.core.models import AppSettings, DownloadTask, EngineType, MediaCategory
from app.engines.aria2_engine import Aria2Engine
from app.engines.base import EngineError, EngineRegistry, HttpTreeEngine as BasicHttpTreeEngine
from app.engines.bbdown_engine import BBDownEngine
from app.engines.http_tree_engine import HttpTreeEngine
from app.engines.manager import EngineManager, interruptible, register_default_engines, run_cli, task_directory
from app.engines.qbit_engine import QbitEngine
from app.engines.slskd_engine import SlskdEngine
from app.engines.ytdlp_engine import YtDlpEngine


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
async def test_aria2_rpc_resume_and_cancel(tmp_path):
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
                return httpx.Response(200, json={"error": {"code": 1, "message": f"GID {gid} is not found"}})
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
            assert progress.updates[0].progress == 50
            assert progress.updates[0].speed_bps == 5
            assert progress.updates[0].eta_seconds == 2
    assert methods.count("aria2.addUri") == 1
    assert {"aria2.pause", "aria2.unpause", "aria2.remove"} <= set(methods)
    assert state == "removed"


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

    async def version(name, binary):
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
        ok, status, _ = await manager.update_engine("ytdlp", settings)
        assert not ok and status.update_available
        assert executable.read_bytes() == b"MZold"
        ok, status, _ = await manager.update_engine("yt-dlp", settings)
    assert ok and executable.read_bytes() == asset
    assert status.latest_version == "2026.11.02"
    assert not list(manager.bin_dir.glob(".update-*"))
