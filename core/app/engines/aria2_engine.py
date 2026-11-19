"""通过 JSON-RPC 或本地 aria2c 执行 BT、Magnet 和 HTTP 下载。"""

import asyncio
import hashlib
import re
from contextlib import suppress
from pathlib import Path
from typing import Any

import httpx

from app.core.models import AppSettings, DownloadTask, EngineStatus, EngineType
from app.engines.base import EngineError, ProgressCallback, ProgressUpdate
from app.engines.manager import ManagedEngine, download_url, finish, parse_speed, result_path, run_cli, task_directory

_POLL_SECONDS = 1.0
_STATUS_FIELDS = ["status", "totalLength", "completedLength", "downloadSpeed", "dir", "files", "followedBy"]
_SETUP = "aria2c 不可用，请在「设置 → 核心引擎池」安装 aria2c 或启动并配置 JSON-RPC"


class _MissingDownload(EngineError):
    """aria2 中没有所查询的下载任务。"""


class Aria2Engine(ManagedEngine):
    """接管后台 RPC 任务，或按需运行一个本地 aria2c 进程。"""

    name = "aria2c"
    engine_type = EngineType.ARIA2

    @staticmethod
    def _client() -> httpx.AsyncClient:
        """为 aria2 控制连接禁用下载代理。"""
        return httpx.AsyncClient(timeout=3, trust_env=False)

    @staticmethod
    def _gid(task_id: str) -> str:
        """从持久任务编号生成 aria2 可识别的固定 GID。"""
        return hashlib.sha256(task_id.encode()).hexdigest()[:16]

    async def _rpc(
        self, client: httpx.AsyncClient, settings: AppSettings, method: str, *params: Any,
    ) -> Any:
        """调用 aria2 JSON-RPC，并按协议将令牌置于首个参数。"""
        args = [f"token:{settings.aria2_rpc_secret}"] if settings.aria2_rpc_secret else []
        try:
            response = await client.post(settings.aria2_rpc_url, json={
                "jsonrpc": "2.0", "id": "ed", "method": f"aria2.{method}", "params": [*args, *params],
            })
            response.raise_for_status()
            body = response.json()
            if error := body.get("error"):
                message = str(error.get("message", "")).lower()
                if method == "tellStatus" and "gid" in message and ("not found" in message or "unknown" in message):
                    raise _MissingDownload("aria2 中找不到此任务")
                raise EngineError(f"aria2 RPC 拒绝 {method} 操作，请检查连接配置与任务状态")
            return body["result"]
        except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError) as exc:
            raise EngineError("无法连接 aria2 RPC，请检查地址、服务状态和密钥") from exc

    async def _version(self, client: httpx.AsyncClient, settings: AppSettings) -> str | None:
        """检测配置的 aria2 RPC 是否可用。"""
        with suppress(EngineError):
            result = await self._rpc(client, settings, "getVersion")
            if isinstance(result, dict) and isinstance(result.get("version"), str):
                return result["version"]
        return None

    async def is_available(self) -> bool:
        """已安装 aria2c 或能连接到 RPC 时可下载。"""
        if await super().is_available():
            return True
        async with self._client() as client:
            return await self._version(client, await self.manager.settings()) is not None

    async def status_for(self, settings: AppSettings) -> EngineStatus:
        """合并本地安装信息和 RPC 连接状态。"""
        async with self._client() as client:
            status, version = await asyncio.gather(
                self.manager.binary_status(self.name), self._version(client, settings),
            )
        if version is not None:
            return status.model_copy(update={
                "installed": True, "version": status.version or version, "status_text": "aria2 RPC 已连接",
            })
        return status.model_copy(update={"status_text": "使用本地 aria2c" if status.installed else _SETUP})

    async def _status(
        self, client: httpx.AsyncClient, settings: AppSettings, gid: str,
    ) -> tuple[str, dict[str, Any]]:
        """跟随 BT 元数据产生的 GID，读取实际下载任务。"""
        visited = set()
        while gid not in visited:
            visited.add(gid)
            status = await self._rpc(client, settings, "tellStatus", gid, _STATUS_FIELDS)
            if not isinstance(status, dict):
                raise EngineError("aria2 返回了无效的任务状态")
            followed = status.get("followedBy")
            if not followed:
                return gid, status
            gid = followed[0]
        raise EngineError("aria2 返回了无效的任务引用")

    async def _control(
        self, client: httpx.AsyncClient, settings: AppSettings, task_id: str, cancel: bool,
    ) -> None:
        """停止实际下载任务，同时保留可续传文件。"""
        try:
            gid, status = await self._status(client, settings, self._gid(task_id))
        except _MissingDownload:
            return
        state = status.get("status")
        if state in {"active", "waiting"} or (state == "paused" and cancel):
            await self._rpc(client, settings, "remove" if cancel else "pause", gid)

    async def cancel(self, task_id: str) -> None:
        """取消正在执行或已暂停的 RPC 任务。"""
        if task_id in self._active:
            await super().cancel(task_id)
            return
        async with self._client() as client:
            await self._control(client, await self.manager.settings(), task_id, True)

    async def _download_rpc(
        self, client: httpx.AsyncClient, task: DownloadTask, url: str, output: Path,
        settings: AppSettings, on_progress: ProgressCallback, cancel_event: asyncio.Event,
    ) -> Path:
        """入队或恢复已有任务，轮询规范化进度。"""
        root_gid = self._gid(task.id)
        submitted = completed = False
        try:
            try:
                gid, status = await self._status(client, settings, root_gid)
                submitted = True
                if status["status"] in {"removed", "error"}:
                    await self._rpc(client, settings, "removeDownloadResult", gid)
                    if gid != root_gid:
                        await self._rpc(client, settings, "removeDownloadResult", root_gid)
                    status = None
            except _MissingDownload:
                status = None

            if status is None:
                args = {
                    "gid": root_gid, "dir": str(output), "continue": "true",
                    "seed-time": "0", "follow-metalink": "false", "auto-file-renaming": "false",
                }
                if settings.proxy_enabled and settings.proxy_url.strip():
                    args["all-proxy"] = settings.proxy_url.strip()
                submitted = True
                await finish(self._rpc(client, settings, "addUri", [url], args))
                gid, status = await self._status(client, settings, root_gid)
            if status["status"] == "paused":
                if status.get("dir"):
                    result_path(output, status["dir"])
                await finish(self._rpc(client, settings, "unpause", gid))

            while True:
                state = status["status"]
                if state in {"error", "removed"}:
                    raise EngineError("aria2 下载失败，请检查资源、网络或下载目录后重试")
                if status.get("dir"):
                    result_path(output, status["dir"])
                total = int(status.get("totalLength", 0))
                downloaded = int(status.get("completedLength", 0))
                speed = int(status.get("downloadSpeed", 0)) if state != "complete" else 0
                paths = [
                    result_path(output, file["path"]) for file in status.get("files", [])
                    if file.get("path") and str(file.get("selected", "true")).lower() != "false"
                ]
                await on_progress(ProgressUpdate(
                    progress=100.0 if state == "complete" else min(100.0, downloaded * 100 / total) if total else 0.0,
                    downloaded_bytes=downloaded, total_bytes=total or None, speed_bps=speed,
                    eta_seconds=max(0, (total - downloaded) // speed) if total and speed else None,
                ))
                if state == "complete":
                    completed = True
                    return paths[0] if len(paths) == 1 else output
                await asyncio.sleep(_POLL_SECONDS)
                gid, status = await self._status(client, settings, root_gid)
        finally:
            if submitted and not completed:
                with suppress(EngineError):
                    await finish(self._control(client, settings, task.id, cancel_event.is_set()))

    async def _download_local(
        self, url: str, output: Path, settings: AppSettings, on_progress: ProgressCallback,
    ) -> Path:
        """本地运行单一任务，保留 aria2 的续传控制文件。"""
        args = [
            str(self.require_binary()), "--no-conf", f"--dir={output}", "--continue=true",
            "--seed-time=0", "--summary-interval=1", "--show-console-readout=true", "--enable-color=false",
            "--auto-file-renaming=false", "--follow-metalink=false", "--file-allocation=none", "--auto-save-interval=1",
        ]
        if settings.proxy_enabled and settings.proxy_url.strip():
            args.append(f"--all-proxy={settings.proxy_url.strip()}")
        args += ["--", url]

        async def consume(line: str) -> None:
            """提取 aria2c 控制台的百分比和下载速率。"""
            if match := re.search(r"\((\d+(?:\.\d+)?)%\)", line):
                speed = re.search(r"\bDL:([\d.]+\s*[KMGT]?i?B)", line, re.I)
                await on_progress(ProgressUpdate(
                    progress=min(float(match[1]), 100), speed_bps=parse_speed(speed[1] + "/s") if speed else None,
                ))

        await run_cli(args, output, self.name, consume)
        await on_progress(ProgressUpdate(progress=100, speed_bps=0))
        return output

    async def download(
        self, task: DownloadTask, payload: dict[str, Any], options: dict[str, Any],
        settings: AppSettings, on_progress: ProgressCallback,
        cancel_event: asyncio.Event, pause_event: asyncio.Event,
    ) -> Path:
        """优先使用配置的 RPC，连接失败时调用已安装的 aria2c。"""
        url = download_url(payload, "magnet", "torrent_url", "url", magnet=True)
        output = task_directory(task, settings)

        async def execute() -> Path:
            """探测连接后选择本次任务的执行通道。"""
            async with self._client() as client:
                if await self._version(client, settings) is not None:
                    try:
                        output.mkdir(parents=True, exist_ok=True)
                        return await self._download_rpc(client, task, url, output, settings, on_progress, cancel_event)
                    except (OSError, KeyError, ValueError, TypeError) as exc:
                        raise EngineError("aria2 返回了无效的下载状态，或无法写入下载目录") from exc
            if self.manager.find_binary(self.name) is None:
                raise EngineError(_SETUP)
            return await self._download_local(url, output, settings, on_progress)

        return await self._run(task.id, cancel_event, pause_event, execute)
