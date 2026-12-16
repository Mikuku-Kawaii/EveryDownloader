"""控制面 REST、WebSocket、持久化和插件接入的验收测试。"""

import asyncio
import json
import os
import shutil
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from app.config import Settings, safe_join, sanitize_filename
from app.core import orchestrator as orchestrator_module
from app.core.models import (
    AppSettings,
    AsmrWorkDetail,
    DownloadTask,
    EngineStatus,
    EngineType,
    MediaCategory,
    MediaItem,
    MovieMeta,
    ProviderHealth,
    RssSyncResponse,
    SniffResponse,
    StreamParseResult,
    SubtitleItem,
    TaskStatus,
)
from app.db import Database
from app.engines.base import BaseEngine, EngineRegistry, ProgressUpdate
from app.main import create_app
from app.providers import BaseProvider, ProviderRegistry


class ControlledEngine(BaseEngine):
    """用可控信号模拟运行中的引擎，供状态机和并发测试使用。"""

    name = "aria2c"
    engine_type = EngineType.ARIA2

    def __init__(self, available=True):
        self.available = available
        self.started = {}
        self.paused = []
        self.cancelled = []

    async def is_available(self):
        return self.available

    async def get_status(self):
        return EngineStatus(
            name=self.name, display_name=self.name, role="BT 下载",
            installed=self.available, status_text="可用" if self.available else "未安装",
        )

    async def download(self, task, payload, options, settings, on_progress, cancel_event, pause_event):
        finish = asyncio.Event()
        self.started[task.id] = finish
        await on_progress(ProgressUpdate(progress=20, speed_bps=1024, downloaded_bytes=10))
        await finish.wait()
        target = safe_join(Path(settings.download_dir), f"{task.id}.bin")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"finished")
        await on_progress(ProgressUpdate(
            progress=99, downloaded_bytes=8, total_bytes=8, files_done=1, files_total=1,
        ))
        return target

    async def pause(self, task_id):
        self.paused.append(task_id)

    async def cancel(self, task_id):
        self.cancelled.append(task_id)


@pytest.fixture
def config(tmp_path):
    """将服务配置和持久化数据放在每个测试的独立目录。"""
    return Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "core.sqlite",
        bin_dir=tmp_path / "bin",
        session_token="",
    )


def app_with_engine(config, engine, **kwargs):
    """装配包含可控引擎的应用。"""
    engines = EngineRegistry()
    engines.register(engine)
    return create_app(config, engines=engines, **kwargs)


@asynccontextmanager
async def open_api(app):
    """在真实 ASGI 生命周期内发送 HTTP 请求。"""
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            yield client


@asynccontextmanager
async def open_websocket(app, query=""):
    """用 ASGI 消息与 WebSocket 路由交互，并为断连设置测试时限。"""
    incoming, outgoing = asyncio.Queue(), asyncio.Queue()
    scope = {
        "type": "websocket", "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1", "scheme": "ws", "path": "/ws/tasks", "root_path": "",
        "query_string": query.encode(), "headers": [], "subprotocols": [],
        "client": ("testclient", 12345), "server": ("testserver", 80),
    }
    incoming.put_nowait({"type": "websocket.connect"})
    worker = asyncio.create_task(app(scope, incoming.get, outgoing.put))

    async def receive():
        """读取一次真实的 ASGI WebSocket 回执。"""
        return await asyncio.wait_for(outgoing.get(), timeout=5)

    try:
        yield receive
    finally:
        if not worker.done():
            incoming.put_nowait({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(worker, timeout=5)


async def receive_event(receive, event_type):
    """依次读取 WebSocket 消息，直到指定类型出现。"""
    async with asyncio.timeout(5):
        while True:
            message = await receive()
            assert message["type"] == "websocket.send"
            event = json.loads(message["text"])
            if event["type"] == event_type:
                return event


async def set_download_settings(client, config, **changes):
    """配置隔离的下载目录和指定的队列参数。"""
    settings = (await client.get("/api/settings")).json()
    settings.update(download_dir=str(config.data_dir / "download" / "nested"), **changes)
    response = await client.put("/api/settings", json=settings)
    assert response.status_code == 200
    return response.json()


async def submit(client, title="测试资源", engine="aria2", payload=None):
    """通过正式入口创建一条真实的任务记录。"""
    response = await client.post("/api/tasks", json={
        "title": title, "category": "anime", "provider": "nyaa", "engine": engine,
        "engine_badge": "下载引擎", "payload": payload or {"magnet": "magnet:?xt=urn:btih:1"},
        "options": {"keep_files": True},
    })
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "queued"
    return response.json()["id"]


async def wait_for_task(client, task_id, status):
    """经由 REST 等待指定的持久化状态。"""
    async with asyncio.timeout(5):
        while True:
            tasks = (await client.get("/api/tasks")).json()["tasks"]
            for task in tasks:
                if task["id"] == task_id and task["status"] == status:
                    return task
            await asyncio.sleep(0.01)


@pytest.mark.asyncio
@pytest.mark.parametrize("keep_file", [True, False])
async def test_retry_movie_after_subtitle_failure(config, keep_file):
    """旧版无字幕直链的任务重试时归档已有正片，文件已删除时重新下载。"""
    engine = ControlledEngine(available=not keep_file)
    app = app_with_engine(config, engine)
    async with open_api(app) as client:
        settings = await set_download_settings(client, config)
        source = Path(settings["download_dir"]) / "tsk-film"
        source.mkdir(parents=True, exist_ok=True)
        video = source / "电影.mkv"
        if keep_file:
            video.write_bytes(b"finished")
        now = datetime.now(UTC)
        movie = DownloadTask(id="tsk-film", title="电影", category="movie", provider="knaben",
                             engine="aria2", status="failed", progress=100.0, save_path=str(source),
                             created_at=now, updated_at=now)
        await app.state.services.db.insert_task(movie, {"subtitle": {"provider": "subhd", "download_url": None}},
                                                {"auto_bind_subtitle": True})
        (await client.post("/api/tasks/tsk-film/retry")).raise_for_status()
        if keep_file:
            done = await wait_for_task(client, movie.id, "completed")
            assert engine.started == {} and done["total_bytes"] == done["downloaded_bytes"] == video.stat().st_size
            assert (Path(done["save_path"]) / video.name).samefile(video)
            assert "字幕没有下载地址" in done["detail_text"]
        else:
            downloading = await wait_for_task(client, movie.id, "downloading")
            assert movie.id in engine.started and downloading["save_path"] is None


@pytest.mark.asyncio
async def test_desktop_pipe_closure_shuts_down_sidecar(config):
    """桌面进程释放输入管道后，已就绪的独立服务正常退出。"""
    db = Database(config.db_path)
    await db.open()
    try:
        await db.save_settings(AppSettings(download_dir=str(config.data_dir / "downloads"), proxy_enabled=True,
                                           proxy_follow_system=False, proxy_url="http://127.0.0.1:1"))
    finally:
        await db.close()
    child = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "app.main", "--port", "0", "--exit-with-parent",
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "ED_DATA_DIR": str(config.data_dir), "ED_DB_PATH": str(config.db_path)},
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
    )
    try:
        ready = await asyncio.wait_for(child.stdout.readline(), timeout=20)
        assert ready.startswith(b"READY:") and child.returncode is None
        child.stdin.close()
        assert await asyncio.wait_for(child.wait(), timeout=10) == 0
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()


@pytest.mark.asyncio
async def test_health_and_cors(config):
    app = create_app(config)
    async with open_api(app) as client:
        await set_download_settings(client, config)
        response = await client.get("/api/health")
        assert response.status_code == 200
        report = response.json()
        assert report["status"] == "ok"
        from app import __version__
        assert report["version"] == __version__
        assert report["uptime_sec"] >= 0
        assert report["free_disk_bytes"] == pytest.approx(shutil.disk_usage(config.data_dir).free, abs=2**26)
        assert report["free_disk_bytes"] > 0
        assert report["free_disk_text"].endswith("B")
        for origin in ("http://localhost:5173", "http://127.0.0.1:9999", "tauri://localhost", "http://tauri.localhost"):
            preflight = await client.options("/api/tasks", headers={
                "Origin": origin, "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-ED-Token",
            })
            assert preflight.status_code == 200
            assert preflight.headers["Access-Control-Allow-Origin"] == origin
        denied = await client.get("/api/health", headers={"Origin": "http://localhost.example"})
        assert "Access-Control-Allow-Origin" not in denied.headers


@pytest.mark.asyncio
async def test_settings_persist_and_validate(config):
    async with open_api(create_app(config)) as client:
        defaults = (await client.get("/api/settings")).json()
        assert defaults["theme"] == "dark"
        assert defaults["max_concurrent_tasks"] == 3
        expected = await set_download_settings(
            client, config, theme="dark", bt_engine="qbit", rss_interval_minutes=15
        )
        invalid = await client.put("/api/settings", json={**expected, "max_concurrent_tasks": 0})
        assert invalid.status_code == 422
        assert invalid.json()["code"] == "VALIDATION_ERROR"
    async with open_api(create_app(config)) as client:
        assert (await client.get("/api/settings")).json() == expected
        assert (await client.get("/api/rss/subscriptions")).json() == {"items": [], "interval_minutes": 15}


@pytest.mark.asyncio
async def test_qbit_settings_survive_preference_saves_and_restart(config):
    """验证敏感凭证脱敏展示、局部保存保留密码、显式重置不被误吞以及 PATCH null 清空密钥。"""
    connection = {
        "qbit_url": "http://localhost:18080", "qbit_username": "测试用户",
        "qbit_password": "测试密码", "qbit_path": str(config.data_dir / "qbittorrent.exe"),
    }
    route = "/api/engines/qBittorrent/configure"
    async with open_api(create_app(config)) as client:
        initial = (await client.get("/api/settings")).json()
        assert initial["accent"] == "sakura"
        assert initial["has_qbit_password"] is False
        configured = (await client.post(route, json={
            "settings_patch": connection, "set_as_default_bt": True, "test_connection": False,
        })).raise_for_status().json()["settings"]
        assert configured["qbit_password"] == "" and configured["has_qbit_password"] is True
        assert configured["qbit_url"] == connection["qbit_url"] and configured["bt_engine"] == "qbit"

        # 局部更新非 qbit 字段，或回传脱敏空串时，保留既有 qbit 配置与密码
        for method, patch in (
            ("put", {"rss_interval_minutes": 11}),
            ("patch", {"theme": "light", "qbit_password": ""}),
        ):
            saved = (await getattr(client, method)("/api/settings", json=patch)).raise_for_status().json()
            assert saved["qbit_url"] == connection["qbit_url"]
            assert saved["qbit_username"] == connection["qbit_username"]
            assert saved["qbit_path"] == connection["qbit_path"]
            assert saved["qbit_password"] == "" and saved["has_qbit_password"] is True
            assert saved["bt_engine"] == "qbit"

    if sys.platform == "win32":
        assert "测试密码".encode() not in config.db_path.read_bytes()

    async with open_api(create_app(config)) as client:
        assert (await client.get("/api/settings")).json() == saved
        # PATCH 显式传 null 清空密钥
        cleared = (await client.patch("/api/settings", json={"qbit_password": None})).raise_for_status().json()
        assert cleared["qbit_password"] == "" and cleared["has_qbit_password"] is False
        assert cleared["qbit_username"] == connection["qbit_username"]
        # PUT 显式传默认值重置 qBittorrent 时不再被误吞
        reset = (await client.put("/api/settings", json={**initial, "theme": "light"})).raise_for_status().json()
        assert reset["bt_engine"] == "aria2"
        assert reset["qbit_url"] == "http://127.0.0.1:8080"
        assert reset["qbit_username"] == ""


@pytest.mark.asyncio
async def test_task_controls(config):
    engine = ControlledEngine()
    async with open_api(app_with_engine(config, engine)) as client:
        await set_download_settings(client, config, max_concurrent_tasks=1)
        first = await submit(client, title="第一条")
        second = await submit(client, title="第二条")
        await wait_for_task(client, first, "downloading")
        await wait_for_task(client, second, "queued")

        paused = (await client.post(f"/api/tasks/{first}/pause")).json()
        assert paused["status"] == "paused"
        assert paused["progress"] == 20 and paused["speed_bps"] == 0
        assert engine.paused == [first]
        await wait_for_task(client, second, "downloading")
        assert (await client.post(f"/api/tasks/{first}/resume")).json()["status"] == "queued"

        assert (await client.post("/api/tasks/pause-all")).json() == {"affected": 2}
        listing = (await client.get("/api/tasks")).json()
        assert {task["status"] for task in listing["tasks"]} == {"paused"}
        assert listing["summary"]["active_count"] == 0
        assert (await client.post("/api/tasks/resume-all")).json() == {"affected": 2}
        await wait_for_task(client, first, "downloading")

        assert (await client.delete(f"/api/tasks/{first}")).json() == {"ok": True, "id": first}
        assert first in engine.cancelled
        await wait_for_task(client, second, "downloading")
        assert (await client.delete(f"/api/tasks/{second}")).status_code == 200
        assert (await client.get("/api/tasks")).json()["tasks"] == []
        missing = await client.post(f"/api/tasks/{first}/pause")
        assert missing.status_code == 404
        assert missing.json()["code"] == "TASK_NOT_FOUND"


@pytest.mark.asyncio
async def test_concurrency_updates_without_preempting_running_tasks(config):
    async with open_api(app_with_engine(config, ControlledEngine())) as client:
        await set_download_settings(client, config, max_concurrent_tasks=1)
        first, second, third = [await submit(client, title=str(index)) for index in range(3)]
        await wait_for_task(client, first, "downloading")
        await wait_for_task(client, second, "queued")
        await set_download_settings(client, config, max_concurrent_tasks=2)
        await wait_for_task(client, second, "downloading")
        await set_download_settings(client, config, max_concurrent_tasks=1)
        await wait_for_task(client, first, "downloading")
        await client.post(f"/api/tasks/{first}/pause")
        await wait_for_task(client, third, "queued")
        await client.post(f"/api/tasks/{second}/pause")
        await wait_for_task(client, third, "downloading")


@pytest.mark.asyncio
@pytest.mark.parametrize("registered", [False, True])
async def test_missing_or_unavailable_engine_and_retry(config, registered, monkeypatch):
    if not registered:
        # 隔离宿主机已安装或正在运行的 aria2c，确保用例在任何本机环境下可复现未就绪路径。
        monkeypatch.setattr("app.engines.manager.shutil.which", lambda _name: None)
    app = app_with_engine(config, ControlledEngine(available=False)) if registered else create_app(config)
    async with open_api(app) as client:
        if not registered:
            await set_download_settings(client, config, aria2_rpc_url="http://127.0.0.1:1/jsonrpc")
        task_id = await submit(client)
        failed = await wait_for_task(client, task_id, "failed")
        assert "aria2c" in failed["error_message"] and "重试" in failed["error_message"]
        resumed = await client.post(f"/api/tasks/{task_id}/resume")
        assert resumed.status_code == 409
        retried = (await client.post(f"/api/tasks/{task_id}/retry")).json()
        assert retried["status"] == "queued" and retried["error_message"] is None
        await wait_for_task(client, task_id, "failed")


@pytest.mark.asyncio
async def test_websocket_events_and_postprocessing(config):
    engine = ControlledEngine()
    seen = []

    async def process(task, path, options, settings):
        """模拟改变归档文件名的后处理器。"""
        assert task.status == TaskStatus.POSTPROCESSING and options["keep_files"]
        seen.append(path)
        return path.rename(path.with_suffix(".media"))

    app = app_with_engine(config, engine, postprocessor=process)
    async with open_api(app) as client:
        await set_download_settings(client, config)
        async with open_websocket(app) as first, open_websocket(app) as second:
            for receive in (first, second):
                assert (await receive())["type"] == "websocket.accept"
                snapshot = await receive_event(receive, "snapshot")
                assert snapshot["tasks"] == []
                assert snapshot["summary"]["free_disk_bytes"] > 0
            task_id = await submit(client)
            for receive in (first, second):
                for status in ("queued", "resolving", "downloading"):
                    update = await receive_event(receive, "task_update")
                    assert update["task"]["status"] == status
                    assert update["task"]["id"] == task_id
            engine.started[task_id].set()
            for receive in (first, second):
                while True:
                    processing = await receive_event(receive, "task_update")
                    if processing["task"]["status"] == "postprocessing":
                        break
                complete = await receive_event(receive, "task_update")
                assert complete["task"]["status"] == "completed"
                assert complete["task"]["progress"] == 100
                assert complete["task"]["downloaded_bytes"] == 8
                assert complete["summary"]["active_count"] == 0
            assert len(seen) == 1 and Path(complete["task"]["save_path"]).suffix == ".media"
            events = app.state.services.orchestrator.events
            await asyncio.to_thread(lambda: asyncio.run(events.toast("success", "下载已完成")))
            assert (await receive_event(first, "toast"))["level"] == "success"
            assert (await client.delete(f"/api/tasks/{task_id}")).status_code == 200
            assert (await receive_event(first, "task_deleted"))["task_id"] == task_id
            assert (await receive_event(second, "task_deleted"))["task_id"] == task_id


@pytest.mark.asyncio
async def test_clear_completed_tasks_broadcasts_snapshot(config):
    """批量清理已完成和已取消的任务，并向已连接的客户端发送更新。"""
    engine = ControlledEngine()
    app = app_with_engine(config, engine)
    async with open_api(app) as client:
        await set_download_settings(client, config)
        completed_id = await submit(client, "已完成任务")
        await wait_for_task(client, completed_id, "downloading")
        engine.started[completed_id].set()
        completed = await wait_for_task(client, completed_id, "completed")

        active_id = await submit(client, "下载中的任务")
        await wait_for_task(client, active_id, "downloading")
        remaining = {active_id, "failed", "paused"}
        db = app.state.services.db
        now = datetime.now(UTC)
        for status in (TaskStatus.CANCELLED, TaskStatus.FAILED, TaskStatus.PAUSED):
            await db.insert_task(
                DownloadTask(
                    id=status.value, title="历史任务", category="anime", provider="nyaa", engine="aria2",
                    status=status, created_at=now, updated_at=now,
                ),
                {}, {},
            )

        async with open_websocket(app) as receive:
            assert (await receive())["type"] == "websocket.accept"
            before = await receive_event(receive, "snapshot")
            assert {task["id"] for task in before["tasks"]} == remaining | {completed_id, "cancelled"}

            response = await client.post("/api/tasks/clear-completed")
            assert response.status_code == 200 and response.json() == {"removed": 2}
            after = await receive_event(receive, "snapshot")
            assert {task["id"] for task in after["tasks"]} == remaining
            assert after["summary"]["active_count"] == 1
            assert after["tasks"] == (await client.get("/api/tasks")).json()["tasks"]
            assert Path(completed["save_path"]).read_bytes() == b"finished"

            response = await client.post("/api/tasks/clear-completed")
            assert response.status_code == 200 and response.json() == {"removed": 0}


@pytest.mark.asyncio
@pytest.mark.parametrize("stopped_state", ["pausedDL", "stoppedDL"])
async def test_qbit_external_pause_releases_slot_and_can_resume(config, monkeypatch, stopped_state):
    """验证 WebUI 主动暂停、队列释放与复用原种子恢复，涵盖两种状态名称。"""
    monkeypatch.setattr("app.engines.qbit_engine._POLL_SECONDS", 0.01)
    first_poll, resumed = asyncio.Event(), asyncio.Event()
    old_state_after_resume, running_again = asyncio.Event(), asyncio.Event()
    tag = None
    state = "downloading"

    def info(request):
        """始终返回相同种子，并按测试阶段改变它的真实状态。"""
        if tag != request.url.params["tag"]:
            return httpx.Response(200, json=[])
        first_poll.set()
        if resumed.is_set():
            if state == stopped_state:
                old_state_after_resume.set()
            elif state == "downloading":
                running_again.set()
        return httpx.Response(200, json=[{
            "tags": tag, "state": state, "hash": "a" * 40, "progress": 0.25, "size": 100,
            "dlspeed": 12 if state == "downloading" else 0,
        }])

    def add(request):
        """记住引擎首次提交使用的任务标签。"""
        nonlocal tag
        tag = parse_qs(request.content.decode())["tags"][0]
        return httpx.Response(200, text="Ok.")

    def resume(request):
        """回执先于状态更新到达，用来覆盖刚恢复时读到旧状态的情况。"""
        resumed.set()
        return httpx.Response(200)

    async with open_api(create_app(config)) as client:
        await set_download_settings(client, config, max_concurrent_tasks=1)
        base = "http://127.0.0.1:8080/api/v2"
        with respx.mock as mock:
            mock.get(base + "/app/version").respond(200, text="v5.0.0")
            added = mock.post(base + "/torrents/add").mock(side_effect=add)
            mock.get(base + "/torrents/info").mock(side_effect=info)
            mock.post(base + "/torrents/pause").respond(200)
            if stopped_state == "stoppedDL":
                mock.post(base + "/torrents/resume").respond(404)
                mock.post(base + "/torrents/start").mock(side_effect=resume)
            else:
                mock.post(base + "/torrents/resume").mock(side_effect=resume)
            task_id = await submit(client, engine="qbit")
            await asyncio.wait_for(first_poll.wait(), 3)
            state = stopped_state
            paused = await wait_for_task(client, task_id, "paused")
            assert paused["progress"] == 25 and paused["speed_bps"] == 0
            assert (await client.get("/api/tasks")).json()["summary"]["active_count"] == 0
            (await client.post(f"/api/tasks/{task_id}/resume")).raise_for_status()
            await asyncio.wait_for(old_state_after_resume.wait(), 3)
            state = "downloading"
            await asyncio.wait_for(running_again.wait(), 3)
            await wait_for_task(client, task_id, "downloading")
            assert (await client.post(f"/api/tasks/{task_id}/pause")).raise_for_status().json()["status"] == "paused"
            assert added.call_count == 1


@pytest.mark.asyncio
async def test_clear_inactive_does_not_dispatch_removed_waiters(config, monkeypatch):
    """清理外部暂停任务期间释放并发槽位，待清理任务仍不会开始下载。"""
    engine = ControlledEngine()
    app = app_with_engine(config, engine)
    cleaning, release = asyncio.Event(), asyncio.Event()

    async def cancel(task_id):
        """暂时阻塞外部引擎清理，允许正在执行的任务先完成。"""
        cleaning.set()
        await release.wait()

    async with open_api(app) as client:
        await set_download_settings(client, config, max_concurrent_tasks=1)
        paused = await submit(client, "稍后清理")
        await wait_for_task(client, paused, "downloading")
        (await client.post(f"/api/tasks/{paused}/pause")).raise_for_status()
        active = await submit(client, "正在执行")
        await wait_for_task(client, active, "downloading")
        waiting = await submit(client, "等待槽位")
        monkeypatch.setattr(engine, "cancel", cancel)
        clear = asyncio.create_task(client.post("/api/tasks/clear-inactive"))
        try:
            await asyncio.wait_for(cleaning.wait(), 3)
            engine.started[active].set()
            await wait_for_task(client, active, "completed")
        finally:
            release.set()
            result = (await clear).raise_for_status().json()
        assert result == {"removed": 2, "deleted_files": 0, "skipped_active": 1}
        assert waiting not in engine.started
        remaining = (await client.get("/api/tasks")).raise_for_status().json()["tasks"]
        assert [(t["id"], t["status"]) for t in remaining] == [(active, "completed")]


@pytest.mark.asyncio
async def test_recovery_and_cache(config):
    db = Database(config.db_path)
    await db.open()
    try:
        async with db.connection.execute("PRAGMA journal_mode") as cursor:
            assert (await cursor.fetchone())[0] == "wal"
        async with db.connection.execute("PRAGMA foreign_keys") as cursor:
            assert (await cursor.fetchone())[0] == 1
        now = datetime.now(UTC)
        for status in (TaskStatus.RESOLVING, TaskStatus.DOWNLOADING, TaskStatus.POSTPROCESSING):
            await db.insert_task(
                DownloadTask(
                    id=status.value, title="中断任务", category="anime", provider="nyaa", engine="aria2",
                    status=status, created_at=now, updated_at=now, progress=12, speed_bps=1024,
                    speed_text="1 KB/s", eta_seconds=4,
                ),
                {"magnet": "magnet:?xt=urn:btih:1"}, {"keep_files": True},
            )
        await db.set_cache("valid", {"标题": "测试"}, ttl_seconds=60)
        await db.set_cache("expired", "过期数据", ttl_seconds=-1)
    finally:
        await db.close()

    app = create_app(config)
    async with open_api(app) as client:
        tasks = (await client.get("/api/tasks")).json()["tasks"]
        assert len(tasks) == 3
        assert all(
            task["status"] == "paused" and task["progress"] == 12
            and task["speed_bps"] == 0 and task["eta_seconds"] is None
            for task in tasks
        )
        db = app.state.services.db
        assert await db.get_task_inputs("downloading") == ({"magnet": "magnet:?xt=urn:btih:1"}, {"keep_files": True})
        assert await db.get_cache("valid") == {"标题": "测试"}
        assert await db.get_cache("expired") is None


@pytest.mark.asyncio
async def test_progress_is_throttled_and_final_progress_is_saved(config, monkeypatch):
    tick = [100.0]
    monkeypatch.setattr(orchestrator_module, "monotonic", lambda: tick[0])

    class ReportingEngine(ControlledEngine):
        """按固定时钟报告进度，并提供可归档的下载文件。"""

        async def download(self, task, payload, options, settings, on_progress, cancel_event, pause_event):
            """报告连续进度后在隔离目录中写入测试文件。"""
            for when, progress in ((100.0, 5), (100.25, 25), (100.375, 40), (100.5, 50), (100.625, 65)):
                tick[0] = when
                await on_progress(ProgressUpdate(progress=progress, downloaded_bytes=progress))
            target = safe_join(Path(settings.download_dir), "进度测试.bin")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"x" * 65)
            return target

    app = app_with_engine(config, ReportingEngine())
    async with open_api(app) as client, open_websocket(app) as receive:
        await set_download_settings(client, config)
        assert (await receive())["type"] == "websocket.accept"
        await receive_event(receive, "snapshot")
        task_id = await submit(client)
        updates = []
        async with asyncio.timeout(5):
            while True:
                event = await receive_event(receive, "task_update")
                task = event["task"]
                assert task["id"] == task_id
                updates.append((task["status"], task["progress"]))
                if task["status"] == "completed":
                    assert task["downloaded_bytes"] == 65
                    assert Path(task["save_path"]).read_bytes() == b"x" * 65
                    break
        assert updates == [
            ("queued", 0), ("resolving", 0), ("downloading", 0),
            ("downloading", 25), ("downloading", 50), ("postprocessing", 65), ("completed", 100),
        ]


@pytest.mark.asyncio
async def test_rss_crud_and_sync_hook(config):
    async def sync(settings, db, orchestrator):
        """模拟从已启用订阅读取 RSS 同步结果。"""
        subscriptions = await db.list_subscriptions()
        count = sum(subscription.enabled for subscription in subscriptions)
        return RssSyncResponse(synced_count=count, new_tasks=0, message=f"已同步 {count} 条 RSS 订阅")

    app = create_app(config, rss_sync=sync)
    endpoint = "/api/rss/subscriptions"
    async with open_api(app) as client:
        assert (await client.get(endpoint)).json() == {"items": [], "interval_minutes": 30}
        result = await client.post(endpoint, json={
            "title": "追番", "subgroup": "ANi", "feed_url": "https://example.test/feed",
            "include_regex": "1080P", "schedule_hint": "周四更新",
        })
        assert result.status_code == 201
        subscription = result.json()
        assert subscription["last_synced_at"] is None
        assert (await client.post("/api/rss/sync")).json()["synced_count"] == 1
        uri = f"{endpoint}/{subscription['id']}"
        changed = (await client.patch(uri, json={"enabled": False, "exclude_regex": "720P"})).json()
        assert not changed["enabled"] and changed["include_regex"] == "1080P"
        assert (await client.post("/api/rss/sync")).json()["synced_count"] == 0
    async with open_api(create_app(config)) as client:
        assert (await client.get(endpoint)).json()["items"] == [changed]
        assert (await client.delete(uri)).json() == {"ok": True}
        assert (await client.get(endpoint)).json()["items"] == []
        assert (await client.patch(uri, json={"enabled": True})).status_code == 404
        assert (await client.post("/api/rss/sync")).json()["synced_count"] == 0


@pytest.mark.asyncio
async def test_rest_and_websocket_authentication(config):
    app = create_app(config.model_copy(update={"session_token": "session-token"}))
    async with open_api(app) as client:
        for headers in ({}, {"X-ED-Token": "wrong"}):
            rejected = await client.get("/api/health", headers=headers)
            assert rejected.status_code == 401
            assert rejected.json()["code"] == "UNAUTHORIZED"
        assert (await client.get("/api/health", headers={"X-ED-Token": "session-token"})).status_code == 200
        for query in ("", "token=wrong"):
            async with open_websocket(app, query) as receive:
                assert (await receive())["code"] == 1008
        async with open_websocket(app, "token=session-token") as receive:
            assert (await receive())["type"] == "websocket.accept"
            assert (await receive_event(receive, "snapshot"))["tasks"] == []


@pytest.mark.asyncio
async def test_provider_endpoints_and_engine_center(config):
    class SearchSource(BaseProvider):
        name = "nyaa"
        display_name = "Nyaa"
        supported_categories = [MediaCategory.ANIME]
        preferred_engine = EngineType.ARIA2

        async def search(self, query, filters, page, settings):
            assert filters["quality"] == "1080p" and page == 2
            return [
                MediaItem(
                    id="nyaa-1", provider=self.name, category="anime",
                    title=query, preferred_engine=self.preferred_engine,
                )
            ], ProviderHealth(ok=True, count=1)

    class SpecializedProvider:
        name = "subhd"
        display_name = "SubHD"

        async def search(self, query, imdb_id, lang, settings):
            assert imdb_id == "tt1" and lang == "zh_en"
            return [
                SubtitleItem(
                    id="subhd-1", provider=self.name, title=query,
                    language="简英双语", format="ASS", match_score=98,
                )
            ], ProviderHealth(ok=True, count=1)

        async def get_meta(self, query, settings):
            return MovieMeta(title=query, imdb_id="tt1")

        async def get_tracks(self, work_id, settings):
            return AsmrWorkDetail(work_id=work_id, title="测试音声")

        async def sniff(self, text, settings):
            return SniffResponse(matched=True, kind="stream", normalized_url=text)

        async def parse(self, request, settings):
            assert request.prefer_codec == "hevc"
            return StreamParseResult(
                url=request.url, provider="bilibili", engine="bbdown",
                engine_label="BBDown", title="测试视频", archive_dir="Streaming/Bilibili/",
            )

    registry = ProviderRegistry()
    app = create_app(config, providers=registry, engines=EngineRegistry())
    async with open_api(app) as client:
        url = "https://www.bilibili.com/video/BV1xx411c7mD"
        assert (await client.post("/api/sniff", json={"text": url})).json()["matched"] is False
        assert (await client.get("/api/movies/meta", params={"q": "测试"})).json()["is_fallback"]
        assert (await client.get("/api/asmr/RJ1/tracks")).status_code == 503
        assert (await client.post("/api/streaming/parse", json={"url": url})).status_code == 503

        plugin = SpecializedProvider()
        registry.register(SearchSource())
        registry.register_subtitle(plugin)
        registry.movie_meta_provider = registry.asmr_provider = registry.stream_sniffer = plugin

        search = (await client.get("/api/search", params={
            "category": "anime", "q": "测试", "page": 2, "quality": "1080p",
        })).json()
        assert search["total"] == 1 and search["page"] == 2 and not search["is_fallback"]
        assert search["provider_status"]["nyaa"]["ok"]
        assert (await client.get("/api/movies/meta", params={"q": "测试"})).json()["imdb_id"] == "tt1"
        subtitles = (await client.get("/api/subtitles/search", params={
            "q": "测试", "imdb_id": "tt1", "source": "subhd", "lang": "zh_en",
        })).json()
        assert subtitles["total"] == 1 and subtitles["primary_source"] == "SubHD"
        assert (await client.get("/api/asmr/RJ1/tracks")).json()["work_id"] == "RJ1"
        assert (await client.post("/api/sniff", json={"text": url})).json()["normalized_url"] == url
        stream = await client.post("/api/streaming/parse", json={"url": url, "prefer_codec": "hevc"})
        assert stream.json()["engine"] == "bbdown"

        engines = (await client.get("/api/engines")).json()["engines"]
        assert len(engines) == 6 and any(engine["installed"] for engine in engines)
        assert (await client.post("/api/engines/check-updates")).json()["engines"] == engines
        assert (await client.post("/api/engines/aria2c/update")).json()["code"] == "ENGINE_UNAVAILABLE"
        assert (await client.post("/api/engines/http_tree/update")).json()["code"] == "UPDATE_UNSUPPORTED"


@pytest.mark.asyncio
async def test_builtin_http_download_and_traversal(config):
    app = create_app(config)
    async with open_api(app) as client:
        await set_download_settings(client, config)
        with respx.mock as mock:
            first = mock.get("https://example.test/one").respond(content=b"one")
            second = mock.get("https://example.test/two").respond(content=b"two")
            task_id = await submit(client, engine="http_tree", payload={"files": [
                {"path": "WAV/Track?.wav", "url": "https://example.test/one"},
                {"path": "LRC/歌名.lrc", "url": "https://example.test/two"},
            ]})
            task = await wait_for_task(client, task_id, "completed")
            assert first.called and second.called
            assert task["files_done"] == 2 and task["downloaded_bytes"] == 6
            downloaded = Path(task["save_path"])
            assert (downloaded / "WAV" / "Track_.wav").read_bytes() == b"one"
            assert (downloaded / "LRC" / "歌名.lrc").read_bytes() == b"two"

        unsafe = await submit(client, engine="http_tree", payload={
            "files": [{"path": "a/../escape.txt", "url": "https://example.test/escape"}],
        })
        failed = await wait_for_task(client, unsafe, "failed")
        assert "无效路径" in failed["error_message"]


@pytest.mark.asyncio
async def test_shutdown_persists_paused_state(config):
    done = asyncio.Event()
    app = app_with_engine(config, ControlledEngine(), on_shutdown=done.set)
    async with open_api(app) as client:
        await set_download_settings(client, config)
        task_id = await submit(client)
        await wait_for_task(client, task_id, "downloading")
        assert (await client.post("/api/system/shutdown")).json() == {"ok": True}
        assert done.is_set()
        await wait_for_task(client, task_id, "paused")
    async with open_api(create_app(config)) as client:
        await wait_for_task(client, task_id, "paused")


def test_safe_join_and_windows_filename(tmp_path):
    assert safe_join(tmp_path, "Audio", r"ASMR\Track01.wav") == tmp_path.resolve() / "Audio/ASMR/Track01.wav"
    for item in (
        "../escape", r"folder\..\escape", r"folder\.. \escape", "folder/.. ./escape",
        r"C:\escape", "C:escape", r"\escape", r"\\server\share\escape", "/escape", "folder/file:stream",
    ):
        with pytest.raises(ValueError):
            safe_join(tmp_path, item)
    assert sanitize_filename('短片<>:"/\\|?*.  ') == "短片_________"
    assert sanitize_filename("CON.txt") == "_CON.txt"
    assert sanitize_filename("... ") == "_"
    for name in ("CONIN$.flac", "CONOUT$", "conout$ .wav"):
        cleaned = sanitize_filename(name)
        assert cleaned == "_" + name
        if hasattr(os.path, "isreserved"):
            assert not os.path.isreserved(cleaned)


def test_sanitize_filename_uses_runtime_reserved_check(monkeypatch):
    """运行时识别出的其他保留名称也会被加上安全前缀。"""
    monkeypatch.setattr(os.path, "isreserved", lambda name: name == "运行时保留名.flac", raising=False)
    assert sanitize_filename("运行时保留名.flac") == "_运行时保留名.flac"


def test_environment_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("ED_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ED_HOST", "localhost")
    monkeypatch.setenv("ED_PORT", "19001")
    monkeypatch.setenv("ED_SESSION_TOKEN", "dev-token")
    monkeypatch.delenv("ED_DB_PATH", raising=False)
    monkeypatch.delenv("ED_BIN_DIR", raising=False)
    config = Settings()
    assert config.host == "localhost" and config.port == 19001 and config.session_token == "dev-token"
    assert config.db_path == tmp_path / "everydownloader.sqlite"
    assert config.bin_dir == tmp_path / "bin"
    monkeypatch.setenv("ED_DB_PATH", str(tmp_path / "指定数据库.sqlite"))
    monkeypatch.setenv("ED_BIN_DIR", str(tmp_path / "指定引擎目录"))
    config = Settings()
    assert config.db_path.name == "指定数据库.sqlite" and config.bin_dir.name == "指定引擎目录"


@pytest.mark.asyncio
async def test_task_artifacts_preserve_shared_media_dirs_and_reclaim_staging(config):
    """P0-1：删除或清理任务时仅删除 task_artifacts 记录的独占文件，绝不误删共享媒体目录并回收失败 staging。"""
    class EpisodeEngine(ControlledEngine):
        async def download(self, task, payload, options, settings, on_progress, cancel_event, pause_event):
            staging = safe_join(Path(settings.download_dir), f"{sanitize_filename(task.title)[:100]}-{task.id}")
            staging.mkdir(parents=True, exist_ok=True)
            if payload.get("fail"):
                (staging / "partial.part").write_bytes(b"broken")
                raise orchestrator_module.EngineError("下载失败测试")
            ep_file = staging / payload["filename"]
            ep_file.write_bytes(str(payload["content"]).encode("utf-8"))
            return ep_file

    app = app_with_engine(config, EpisodeEngine())
    async with open_api(app) as client:
        settings = await set_download_settings(client, config)
        dl_root = Path(settings["download_dir"])

        ep1 = await submit(client, title="[ANi] 星之旅 - 01 [1080P]", payload={"filename": "ep01.mkv", "content": "ep1"})
        await wait_for_task(client, ep1, "completed")
        ep2 = await submit(client, title="[ANi] 星之旅 - 02 [1080P]", payload={"filename": "ep02.mkv", "content": "ep2"})
        await wait_for_task(client, ep2, "completed")
        failed = await submit(client, title="[ANi] 星之旅 - 03 [1080P]", payload={"fail": True})
        failed_task = await wait_for_task(client, failed, "failed")
        assert failed_task["error_code"] == "DOWNLOAD_FAILED"
        assert failed_task["recovery_action"] == "retry"

        season_dir = dl_root / "Anime" / "星之旅" / "Season 01"
        assert (season_dir / "ep01.mkv").is_file()
        assert (season_dir / "ep02.mkv").is_file()
        failed_staging = dl_root / f"{sanitize_filename('[ANi] 星之旅 - 03 [1080P]')[:100]}-{failed}"
        assert (failed_staging / "partial.part").is_file()

        # 通过 DELETE ?delete_files=true 删除 ep1，仅删除 ep01.mkv，保留共享 Season 01 目录与 ep02.mkv
        (await client.delete(f"/api/tasks/{ep1}", params={"delete_files": True})).raise_for_status()
        assert not (season_dir / "ep01.mkv").exists()
        assert (season_dir / "ep02.mkv").is_file()
        assert season_dir.is_dir()

        # clear_inactive(delete_files=True) 回收 failed 的残余 staging 并删除 ep2 及空目录
        cleared = (await client.post("/api/tasks/clear-inactive", json={"delete_files": True})).raise_for_status().json()
        assert cleared == {"removed": 2, "deleted_files": 2, "skipped_active": 0}
        assert not failed_staging.exists()
        assert not (season_dir / "ep02.mkv").exists()
        assert not season_dir.exists()


@pytest.mark.asyncio
async def test_vault_encrypts_and_migrates_legacy_plaintext(config):
    """P0-3：DB 自动迁移旧版明文凭证为 DPAPI 密文，并校验 PRAGMA、rss_seen_entries 与 media_cache 清理。"""
    from app.core.vault import PERSISTENT, is_protected

    db = Database(config.db_path)
    await db.open()
    try:
        async with db.connection.execute("PRAGMA busy_timeout") as cursor:
            assert (await cursor.fetchone())[0] == 5000
        legacy_settings = AppSettings(tmdb_api_key="legacy-tmdb-key", subhd_cookie="legacy-cookie").model_dump_json()
        await db._execute("UPDATE settings SET settings_json = ? WHERE id = 1", (legacy_settings,))
        await db._execute(
            "INSERT INTO cloud_accounts VALUES ('acc-legacy', 'quark', '旧账号', 'legacy-cloud-cookie', 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        await db.set_cache("expired-key", {"a": 1}, ttl_seconds=-10)
        await db.set_cache("mikan:rss:legacy-entry", True, ttl_seconds=999999)
    finally:
        await db.close()

    await db.open()
    try:
        loaded = await db.get_settings()
        assert loaded.tmdb_api_key == "legacy-tmdb-key"
        assert loaded.subhd_cookie == "legacy-cookie"
        assert loaded.has_tmdb_api_key and loaded.has_subhd_cookie
        account = await db.get_cloud_account("acc-legacy")
        assert account is not None and account.credential == "legacy-cloud-cookie"
        assert await db.get_cache("expired-key") is None
        assert await db.get_rss_seen("mikan:rss:legacy-entry") is True

        if PERSISTENT:
            settings_row = await db._fetchone("SELECT settings_json FROM settings WHERE id=1")
            assert settings_row is not None
            assert "legacy-tmdb-key" not in settings_row["settings_json"]
            assert "legacy-cookie" not in settings_row["settings_json"]
            assert "dpapi:v1:" in settings_row["settings_json"]
            row = await db._fetchone("SELECT credential FROM cloud_accounts WHERE id='acc-legacy'")
            assert row is not None and is_protected(row["credential"])
            assert "legacy-cloud-cookie" not in row["credential"]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_new_contract_endpoints_and_concurrent_rss(config, respx_mock):
    """验证新增的 5 个契约接口、ASMR 非法 work_id 400、并发 RSS 去重与错误恢复映射。"""
    class StubProvider(BaseProvider):
        name = "stub_anime"
        display_name = "Stub Anime"
        supported_categories = [MediaCategory.ANIME]
        preferred_engine = EngineType.ARIA2

        async def search(self, query, filters, page, settings):
            return [
                MediaItem(
                    id="stub-1", provider=self.name, category=MediaCategory.ANIME,
                    title=f"结果 {query}", preferred_engine=self.preferred_engine,
                    cover_url="https://cdn.example/poster.jpg",
                )
            ], ProviderHealth(ok=True, count=1, status="healthy")

    registry = ProviderRegistry()
    registry.register(StubProvider())
    app = create_app(config, providers=registry)
    respx_mock.get(url__regex=r".*").respond(404)

    async with open_api(app) as client:
        health = (await client.get("/api/providers/health")).raise_for_status().json()
        assert health["ok"] and health["summary"]["total"] == 1
        assert health["providers"][0]["id"] == "stub_anime" and health["providers"][0]["status"] == "healthy"

        probed = (await client.post("/api/providers/stub_anime/probe")).raise_for_status().json()
        assert probed["ok"] and probed["provider"]["count"] == 1 and probed["provider"]["latency_ms"] >= 0
        assert (await client.post("/api/providers/unknown_id/probe")).status_code == 404

        unified = (await client.get("/api/search/unified", params={"q": "芙莉莲", "limit_per_category": 2})).raise_for_status().json()
        assert unified["query"] == "芙莉莲" and len(unified["groups"]["anime"]) == 1
        assert set(unified["groups"]) == {"anime", "movie", "audio", "public_library"}

        discover = (await client.get("/api/streaming/discover", params={"source": "bilibili"})).raise_for_status().json()
        assert discover["source"] == "bilibili" and "items" in discover

        bad_asmr = await client.get("/api/asmr/not-a-valid-rj!/tracks")
        assert bad_asmr.status_code == 400 and bad_asmr.json()["code"] == "INVALID_WORK_ID"

        # 并发创建相同 feed_url 的 RSS 订阅时不会产生重复记录（TOCTOU 修复）
        subs = await asyncio.gather(*(
            client.post("/api/rss/subscriptions", json={"title": "追番", "feed_url": "https://mikan.example/same.xml"})
            for _ in range(5)
        ))
        ids = {r.raise_for_status().json()["id"] for r in subs}
        assert len(ids) == 1
        assert len((await client.get("/api/rss/subscriptions")).json()["items"]) == 1


@pytest.mark.asyncio
async def test_proxy_credentials_encrypted_masked_and_vault_rejects_corrupt_b64(config):
    """P1-02 & P2-05：代理 URL 账密入库加密、响应与导出脱敏、回传掩码不覆盖且 Vault 拒绝畸形 Base64。"""
    from app.core.vault import VaultError, decrypt_secret, encrypt_secret, is_protected

    with pytest.raises(VaultError):
        decrypt_secret("dpapi:v1:!!!not-base64!!!")
    with pytest.raises(VaultError):
        decrypt_secret("plain:v1:!!!not-base64!!!")
    assert not is_protected("dpapi:v1:!!!not-base64!!!")
    assert encrypt_secret("dpapi:v1:not-b64") != "dpapi:v1:not-b64"

    proxy_with_auth = "http://alice:super-secret-pass@127.0.0.1:7890"
    async with open_api(create_app(config)) as client:
        saved = (await client.patch("/api/settings", json={
            "proxy_enabled": True, "proxy_follow_system": False, "proxy_url": proxy_with_auth,
        })).raise_for_status().json()
        assert saved["proxy_url"] == "http://alice:***@127.0.0.1:7890"
        assert saved["has_proxy_credentials"] is True

        # 确认 SQLite 与导出的 settings.json 均不含明文代理密码
        assert b"super-secret-pass" not in config.db_path.read_bytes()
        opened = (await client.post("/api/system/open", json={"target_type": "config_file"})).raise_for_status().json()
        assert opened["ok"]
        exported = (config.data_dir / "settings.json").read_text("utf-8")
        assert "super-secret-pass" not in exported
        assert "alice:***@127.0.0.1:7890" in exported

        # 回传脱敏掩码 proxy_url 时保留真实密码
        resaved = (await client.put("/api/settings", json={**saved, "theme": "light"})).raise_for_status().json()
        assert resaved["proxy_url"] == "http://alice:***@127.0.0.1:7890"
        assert resaved["has_proxy_credentials"] is True

    db = Database(config.db_path)
    await db.open()
    try:
        internal = await db.get_settings()
        assert internal.proxy_url == proxy_with_auth
    finally:
        await db.close()


def test_sidecar_logging_redacts_secrets_and_quiets_httpx(tmp_path):
    """P1-03：滚动日志抑制 httpx INFO 并自动脱敏 URL api_key 与代理账密。"""
    import logging
    from app.main import _configure_logging

    handler = _configure_logging(tmp_path)
    root = logging.getLogger()
    try:
        assert logging.getLogger("httpx").level == logging.WARNING
        assert logging.getLogger("httpcore").level == logging.WARNING
        logging.getLogger("httpx").info("HTTP Request: GET https://api.themoviedb.org/3/search?api_key=LEAK123")
        logging.getLogger("app.test").info(
            "proxy=http://bob:p4ssw0rd@127.0.0.1:7890 url=https://example.com?token=TOK999&api_key=KEY888"
        )
        if handler is not None:
            handler.flush()
        log_text = (tmp_path / "logs" / "sidecar.log").read_text("utf-8")
        assert "LEAK123" not in log_text
        assert "p4ssw0rd" not in log_text
        assert "TOK999" not in log_text
        assert "KEY888" not in log_text
        assert "http://bob:***@127.0.0.1:7890" in log_text
        assert "token=***" in log_text and "api_key=***" in log_text
    finally:
        if handler is not None:
            root.removeHandler(handler)
            handler.close()


@pytest.mark.asyncio
async def test_search_routes_circuit_breaker_opens_and_blocks_repeated_calls(config):
    """P1-07：/api/search 通过 ProviderRuntime.run_guarded 执行，被拦截后熔断开路并同步健康状态。"""
    calls = 0

    class BlockedAnimeProvider(BaseProvider):
        name = "blocked_anime"
        display_name = "Blocked Anime"
        supported_categories = [MediaCategory.ANIME]
        preferred_engine = EngineType.ARIA2

        async def search(self, query, filters, page, settings):
            nonlocal calls
            calls += 1
            raise RuntimeError("站点开启人机验证，防火墙 403 拦截")

    registry = ProviderRegistry()
    registry.register(BlockedAnimeProvider())
    app = create_app(config, providers=registry)

    async with open_api(app) as client:
        first = (await client.get("/api/search", params={"category": "anime", "provider": "blocked_anime", "q": "q1"})).raise_for_status().json()
        assert calls == 1
        assert first["provider_status"]["blocked_anime"]["status"] == "blocked"

        # 熔断开启后，同一数据源的后续查询直接短路，不再实际调用 provider.search
        second = (await client.get("/api/search", params={"category": "anime", "provider": "blocked_anime", "q": "q2"})).raise_for_status().json()
        assert calls == 1
        assert second["provider_status"]["blocked_anime"]["status"] == "blocked"
        assert second["provider_status"]["blocked_anime"]["cooldown_until"] is not None

        health = (await client.get("/api/providers/health")).raise_for_status().json()
        item = next(p for p in health["providers"] if p["id"] == "blocked_anime")
        assert item["status"] == "blocked" and item["cooldown_until"] is not None


@pytest.mark.asyncio
async def test_vault_roundtrips_spoofed_dpapi_prefix_and_urls_tracebacks_redacted(config, tmp_path):
    """P1-02, P1-03 & P2-05：伪 dpapi 前缀可往返加密、省略协议代理与引擎 URL 账密加密脱敏、异常堆栈及 X-Amz-Signature 过滤。"""
    import logging
    from app.core.vault import decrypt_secret, encrypt_secret
    from app.main import _configure_logging

    if sys.platform == "win32":
        spoofed = "dpapi:v1:YWJj"
        enc = encrypt_secret(spoofed)
        assert enc != spoofed and decrypt_secret(enc) == spoofed

    async with open_api(create_app(config)) as client:
        saved = (await client.patch("/api/settings", json={
            "proxy_enabled": True,
            "proxy_follow_system": False,
            "proxy_url": "alice:schemeless-pass@127.0.0.1:7890",
            "qbit_url": "http://qbadmin:qb-pass-9@127.0.0.1:8080",
        })).raise_for_status().json()
        assert saved["proxy_url"] == "alice:***@127.0.0.1:7890"
        assert saved["qbit_url"] == "http://qbadmin:***@127.0.0.1:8080"
        if sys.platform == "win32":
            db_bytes = config.db_path.read_bytes()
            assert b"schemeless-pass" not in db_bytes
            assert b"qb-pass-9" not in db_bytes

    handler = _configure_logging(tmp_path)
    root = logging.getLogger()
    try:
        try:
            raise RuntimeError("upstream failed: https://s3.example/f?X-Amz-Signature=AWSSECRET99&api_key=TMDBKEY77")
        except RuntimeError:
            logging.getLogger("app.test").exception("download error")
        if handler is not None:
            handler.flush()
        log_text = (tmp_path / "logs" / "sidecar.log").read_text("utf-8")
        assert "AWSSECRET99" not in log_text and "TMDBKEY77" not in log_text
        assert "X-Amz-Signature=***" in log_text and "api_key=***" in log_text
    finally:
        if handler is not None:
            root.removeHandler(handler)
            handler.close()


@pytest.mark.asyncio
async def test_default_subtitles_search_respects_circuit_breaker(config, respx_mock):
    """P1-07：默认字幕聚合接口通过 ProviderRuntime 熔断被拦截源。"""
    respx_mock.get("https://api-shoulei-ssl.xunlei.com/oracle/subtitle").respond(403, headers={"cf-mitigated": "challenge"})
    respx_mock.get(url__regex=r"https://opensubtitles-v3\.strem\.io/.*").respond(json={"subtitles": []})
    respx_mock.get(url__regex=r"https://yifysubtitles\.ch/.*").respond(text="")
    respx_mock.get(url__regex=r"https://subhd\.tv/.*").respond(text="")

    async with open_api(create_app(config)) as client:
        first = (await client.get("/api/subtitles/search", params={"q": "Dune", "imdb_id": "tt15239678"})).raise_for_status().json()
        assert first["provider_status"]["xunlei_sub"]["ok"] is False
        second = (await client.get("/api/subtitles/search", params={"q": "Dune2", "imdb_id": "tt15239678"})).raise_for_status().json()
        assert second["provider_status"]["xunlei_sub"]["ok"] is False
        assert sum(1 for c in respx_mock.calls if "shoulei" in str(c.request.url)) == 2
        third = (await client.get("/api/subtitles/search", params={"q": "Dune3", "imdb_id": "tt15239678"})).raise_for_status().json()
        assert third["provider_status"]["xunlei_sub"]["status"] == "circuit_open"
        assert sum(1 for c in respx_mock.calls if "shoulei" in str(c.request.url)) == 2


@pytest.mark.asyncio
async def test_audio_cross_source_dedup_and_downloadable_priority(config):
    """音频聚合检索对跨源同名曲目去重，优先保留可直下原版而非试听/Live 翻唱。"""
    from app.core.models import AudioSubtype
    from app.providers.base import BaseProvider, ProviderRegistry

    class AudioSrc(BaseProvider):
        supported_categories = [MediaCategory.AUDIO]
        preferred_engine = EngineType.HTTP_TREE

        def __init__(self, name, rows):
            self.name = name
            self.display_name = name
            self._rows = rows

        async def search(self, query, filters, page, settings):
            return self._rows, ProviderHealth(ok=True, count=len(self._rows))

    registry = ProviderRegistry()
    registry.register(AudioSrc("netease", [
        MediaItem(id="n1", provider="netease", category=MediaCategory.AUDIO, subtype=AudioSubtype.SINGLE,
                  title="晴天 (Live)", subtitle="周杰伦", preferred_engine=EngineType.HTTP_TREE,
                  metadata={"artist": "周杰伦", "access_mode": "platform"}),
        MediaItem(id="n2", provider="netease", category=MediaCategory.AUDIO, subtype=AudioSubtype.SINGLE,
                  title="晴天", subtitle="周杰伦", preferred_engine=EngineType.HTTP_TREE,
                  metadata={"artist": "周杰伦", "access_mode": "platform"}),
    ]))
    registry.register(AudioSrc("youtube_music", [
        MediaItem(id="y1", provider="youtube_music", category=MediaCategory.AUDIO, subtype=AudioSubtype.SINGLE,
                  title="晴天", subtitle="周杰伦", preferred_engine=EngineType.YTDLP,
                  metadata={"artist": "周杰伦", "access_mode": "download"},
                  download_payload={"url": "https://music.youtube.com/watch?v=abcdefghijk"}),
    ]))

    async with open_api(create_app(config, providers=registry)) as client:
        res = (await client.get("/api/search", params={"category": "audio", "q": "晴天"})).raise_for_status().json()
        titles = [item["title"] for item in res["items"]]
        assert titles == ["晴天", "晴天 (Live)"]
        assert res["items"][0]["provider"] == "youtube_music"
        assert res["items"][0]["metadata"]["access_mode"] == "download"


@pytest.mark.asyncio
async def test_audio_same_provider_and_albums_not_collapsed_and_unified_timeout_isolated(config, monkeypatch):
    """同源专辑/播客与不同版本的单曲不被误合并；融合搜索超时不污染普通搜索缓存且不卡死半开探活。"""
    from app.api import cloud_routes, search_routes
    from app.core.models import AudioSubtype, CloudResourceHit, CloudSearchResponse
    from app.providers.base import BaseProvider, ProviderRegistry

    release = asyncio.Event()

    class SlowSingleSource(BaseProvider):
        supported_categories = [MediaCategory.AUDIO]
        preferred_engine = EngineType.HTTP_TREE
        name = "netease"
        display_name = "网易云音乐"

        async def search(self, query, filters, page, settings):
            if query == "慢源测试":
                await release.wait()
            rows = [
                MediaItem(id="s1", provider="netease", category=MediaCategory.AUDIO, subtype=AudioSubtype.SINGLE,
                          title="同名词", subtitle="歌手甲", preferred_engine=EngineType.HTTP_TREE,
                          metadata={"artist": "歌手甲", "access_mode": "download"}),
                MediaItem(id="s2", provider="netease", category=MediaCategory.AUDIO, subtype=AudioSubtype.ALBUM,
                          title="同名词", subtitle="歌手甲", preferred_engine=EngineType.HTTP_TREE,
                          metadata={"artist": "歌手甲", "access_mode": "platform"}),
            ]
            return rows, ProviderHealth(ok=True, count=len(rows))

    class SecondAudioSource(BaseProvider):
        supported_categories = [MediaCategory.AUDIO]
        preferred_engine = EngineType.YTDLP
        name = "youtube_music"
        display_name = "YouTube Music"

        async def search(self, query, filters, page, settings):
            return [
                MediaItem(id="y1", provider="youtube_music", category=MediaCategory.AUDIO, subtype=AudioSubtype.SINGLE,
                          title="同名词", subtitle="歌手甲", preferred_engine=EngineType.YTDLP,
                          metadata={"artist": "歌手甲", "access_mode": "platform"}),
            ], ProviderHealth(ok=True, count=1)

    registry = ProviderRegistry()
    registry.register(SlowSingleSource())
    registry.register(SecondAudioSource())
    monkeypatch.setattr(search_routes, "_search_public_library_group", lambda *a, **kw: asyncio.sleep(0, result=([], ProviderHealth(ok=True))))

    orig_run_cat = search_routes._run_category_search

    async def fast_unified_cat(request, services, **kwargs):
        if kwargs.get("source_timeout") is not None:
            kwargs["source_timeout"] = 0.05
        return await orig_run_cat(request, services, **kwargs)

    monkeypatch.setattr(search_routes, "_run_category_search", fast_unified_cat)

    async with open_api(create_app(config, providers=registry)) as client:
        # 1. 同源同名 Single 与 Album 以及跨源降级版本处理
        res = (await client.get("/api/search", params={"category": "audio", "q": "同名词"})).raise_for_status().json()
        assert [(i["provider"], i["subtype"]) for i in res["items"]] == [("netease", "single"), ("netease", "album")]

        # 2. 融合搜索外部超时后，不污染共享任务：释放后普通搜索仍能拿回完整结果
        uni = (await client.get("/api/search/unified", params={"q": "慢源测试"})).raise_for_status().json()
        assert uni["provider_status"]["netease"]["error_code"] == "TIMEOUT"
        release.set()
        normal = (await client.get("/api/search", params={"category": "audio", "q": "慢源测试", "provider": "netease"})).raise_for_status().json()
        assert normal["provider_status"]["netease"]["ok"] is True
        assert len(normal["items"]) == 2

        # 3. 云端聚合目录刷新超时时仍回退历史缓存而非返回空集
        first_call = True

        async def fake_search_library(settings, lib, q=""):
            nonlocal first_call
            if lib == "modelscope":
                if not first_call:
                    await asyncio.sleep(0.5)
                return CloudSearchResponse(items=[CloudResourceHit(
                    id="ms-1", title="Qwen2.5", platform="modelscope", platform_label="ModelScope",
                    url="https://modelscope.cn/models/Qwen/Qwen2.5",
                )])
            return CloudSearchResponse(items=[])

        monkeypatch.setattr(cloud_routes, "search_library", fake_search_library)
        monkeypatch.setattr(cloud_routes, "load_catalog", lambda *a, **kw: asyncio.sleep(0, result=cloud_routes.CloudCatalogResponse()))
        orig_lib = cloud_routes._library
        monkeypatch.setattr(cloud_routes, "_library", lambda s, st, r, p, kw="", *, timeout=0.05: orig_lib(s, st, r, p, kw, timeout=0.05))
        cat1 = (await client.get("/api/cloud/resources/catalog")).raise_for_status().json()
        assert len(cat1["popular"]) == 1
        first_call = False
        cat2 = (await client.get("/api/cloud/resources/catalog", params={"refresh": "true"})).raise_for_status().json()
        assert cat2["is_fallback"] is True and len(cat2["popular"]) == 1


@pytest.mark.asyncio
async def test_deleted_task_suppresses_stale_publish_and_cleans_empty_staging(config: Settings, tmp_path: Path) -> None:
    """任务删除后：1) 迟到的状态更新不会复活记录或广播 WS；2) 未完成任务的空临时目录会被自动清理。"""
    download_root = tmp_path / "downloads"
    download_root.mkdir()
    failing_engine = ControlledEngine(available=True)

    async def fail_download(task, payload, options, settings, on_progress, cancel_event, pause_event):
        staging = Path(settings.download_dir) / f"{sanitize_filename(task.title)}-{task.id}"
        staging.mkdir(parents=True, exist_ok=True)
        raise RuntimeError("boom")

    failing_engine.download = fail_download
    app = app_with_engine(config, failing_engine)
    async with open_api(app) as client:
        cur = (await client.get("/api/settings")).raise_for_status().json()
        cur["download_dir"] = str(download_root)
        (await client.put("/api/settings", json=cur)).raise_for_status()

        created = (await client.post("/api/tasks", json={
            "title": "失败待删除媒体",
            "category": "movie",
            "provider": "tpb",
            "engine": "aria2",
            "engine_badge": "aria2c",
            "payload": {"magnet": "magnet:?xt=urn:btih:deadbeef"},
        })).raise_for_status().json()
        task_id = created["id"]
        staging_dir = download_root / f"失败待删除媒体-{task_id}"

        for _ in range(40):
            snapshot = (await client.get("/api/tasks")).raise_for_status().json()["tasks"]
            if snapshot and snapshot[0]["status"] == "failed":
                break
            await asyncio.sleep(0.02)

        assert staging_dir.is_dir()
        deleted = await client.delete(f"/api/tasks/{task_id}")
        assert deleted.status_code == 200
        assert not staging_dir.exists()
        assert (await client.get("/api/tasks")).raise_for_status().json()["tasks"] == []

        services = app.state.services
        async with open_websocket(app) as receive:
            accepted = await receive()
            assert accepted["type"] == "websocket.accept"
            init_msg = await receive_event(receive, "snapshot")
            assert init_msg["tasks"] == []
            stale_task = await services.orchestrator._publish_locked(
                DownloadTask.model_validate(created).model_copy(update={"status": TaskStatus.FAILED})
            )
            assert stale_task.id == task_id
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(receive(), timeout=0.15)
        assert (await client.get("/api/tasks")).raise_for_status().json()["tasks"] == []
