"""控制面 REST、WebSocket、持久化和插件接入的验收测试。"""

import asyncio
import json
import os
import shutil
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx

from app.config import Settings, safe_join, sanitize_filename
from app.core import orchestrator as orchestrator_module
from app.core.models import (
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
async def test_health_and_cors(config):
    app = create_app(config)
    async with open_api(app) as client:
        await set_download_settings(client, config)
        response = await client.get("/api/health")
        assert response.status_code == 200
        report = response.json()
        assert report["status"] == "ok"
        assert report["version"] == "0.1.0"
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
        assert defaults["theme"] == "light"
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
