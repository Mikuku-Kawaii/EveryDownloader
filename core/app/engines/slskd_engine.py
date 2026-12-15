"""通过 slskd 下载 Soulseek 文件并轮询传输状态。"""

import asyncio
import os
import re
from contextlib import suppress
from pathlib import Path, PureWindowsPath
from time import monotonic
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from app.config import safe_join, sanitize_filename
from app.core.models import AppSettings, DownloadTask, EngineStatus, EngineType
from app.engines.base import EngineError, ProgressCallback, ProgressUpdate
from app.engines.manager import ManagedEngine, finish, result_path

_POLL_SECONDS = 1.0
_SETUP = "无法连接 slskd，请在设置中检查服务地址和 API 密钥"
_DESTINATION = "请将 slskd 的下载目录配置在 Every Downloader 下载目录内，并确保 Sidecar 可以访问"


class SlskdEngine(ManagedEngine):
    """在 slskd 中入队并跟踪本次提交的文件。"""

    name = "slskd"
    engine_type = EngineType.SLSKD

    @staticmethod
    def _client(settings: AppSettings) -> httpx.AsyncClient:
        """为本地 REST API 设置 X-API-Key 认证头。"""
        return httpx.AsyncClient(
            base_url=f"{settings.slskd_url.rstrip('/')}/api/v0/", timeout=5,
            trust_env=False, headers={"X-API-Key": settings.slskd_api_key},
        )

    async def _version(self, settings: AppSettings) -> str | None:
        """检查 slskd 能否验证 API 密钥并报告其版本。"""
        with suppress(httpx.HTTPError, ValueError):
            async with self._client(settings) as client:
                response = await client.get("application/version")
                response.raise_for_status()
                if match := re.match(r"v?(\d+(?:\.\d+){1,3})", response.text.strip().strip('"')):
                    return match[1]
        return None

    async def is_available(self) -> bool:
        """服务可达且能使用 API 时才可下载。"""
        return await self._version(await self.manager.settings()) is not None

    async def status_for(self, settings: AppSettings) -> EngineStatus:
        """合并本机安装信息和 REST API 状态。"""
        status, version = await asyncio.gather(self.manager.binary_status(self.name), self._version(settings))
        return status.model_copy(update={
            "installed": status.installed or version is not None,
            "version": status.version or version,
            "status_text": "slskd API 已连接" if version is not None else _SETUP,
        })

    @staticmethod
    def _request(payload: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        """验证来源用户名和文件列表，保留 Soulseek 的原始远端路径。"""
        username = payload.get("username")
        if not isinstance(username, str) or not username.strip() or username in {".", ".."} or re.search(r"[/\\\x00-\x1f]", username):
            raise EngineError("Soulseek 任务缺少有效的来源用户名")
        rows = payload.get("files", [payload])
        if not isinstance(rows, list) or not rows:
            raise EngineError("Soulseek 任务缺少下载文件")
        files = {}
        for row in rows:
            if not isinstance(row, dict):
                raise EngineError("Soulseek 下载文件格式无效")
            filename = row.get("filename") or row.get("path")
            size = row.get("size", row.get("size_bytes"))
            if not isinstance(filename, str) or type(size) is not int or size < 0:
                raise EngineError("Soulseek 下载文件缺少名称或大小")
            path = PureWindowsPath(filename)
            if path.anchor or not path.parts or "\x00" in filename or any(not part.rstrip(" .") for part in path.parts):
                raise EngineError("Soulseek 下载文件包含无效路径")
            if filename in files:
                raise EngineError("Soulseek 下载文件重复")
            files[filename] = {"filename": filename, "size": size}
        return quote(username, safe=""), list(files.values())

    @staticmethod
    async def _listed(client: httpx.AsyncClient, endpoint: str) -> list[dict[str, Any]]:
        """展开 slskd 按目录分组的传输列表。"""
        response = await client.get(endpoint)
        if response.status_code == 404:
            return []
        response.raise_for_status()
        return [file for group in response.json()["directories"] for file in group["files"]]

    @staticmethod
    async def _destination(client: httpx.AsyncClient, settings: AppSettings) -> Path:
        """确认 slskd 的实际下载目录位于允许访问的下载根目录内。"""
        response = await client.get("options")
        response.raise_for_status()
        options = response.json()
        directory = options.get("directories", {}).get("downloads")
        if not directory:
            app_dir = options.get("appDir") or options.get("app_dir") or os.environ.get("SLSKD_APP_DIR")
            local_data = os.environ.get("LOCALAPPDATA")
            if app_dir or local_data:
                directory = str((Path(app_dir) if app_dir else Path(local_data) / "slskd") / "downloads")
        if not isinstance(directory, str) or not Path(directory).is_absolute():
            raise EngineError(_DESTINATION)
        root = Path(settings.download_dir).resolve()
        output = result_path(root, directory)
        if not output.is_dir():
            raise EngineError(_DESTINATION)
        return output

    @staticmethod
    def _result(output: Path, transfers: list[dict[str, Any]]) -> Path:
        """用名称和大小确认 slskd 已写完的文件位置。"""
        paths = []
        for transfer in transfers:
            remote = PureWindowsPath(transfer["filename"])
            name = sanitize_filename(remote.name)
            if local := transfer.get("localFilename"):
                candidates = [result_path(output, local)]
            else:
                candidates = [safe_join(output, name)]
                if remote.parent.name:
                    candidates.append(safe_join(output, sanitize_filename(remote.parent.name), name))
            actual = {path for path in candidates if path.is_file() and path.stat().st_size == int(transfer["size"])}
            if len(actual) != 1:
                raise EngineError("slskd 已完成传输，但无法确认本地文件位置，请检查 slskd 下载目录")
            paths.append(actual.pop())
        return paths[0] if len(paths) == 1 else Path(os.path.commonpath([path.parent for path in paths]))

    async def _download(
        self, client: httpx.AsyncClient, endpoint: str, files: list[dict[str, Any]],
        output: Path, on_progress: ProgressCallback,
    ) -> Path:
        """入队新传输并排除同一用户的历史下载。"""
        names = {file["filename"] for file in files}
        existing = {file["id"] for file in await self._listed(client, endpoint)}
        submitted = completed = False

        async def queue() -> None:
            """等待 slskd 接收入队请求，即使本地任务此时停止。"""
            nonlocal submitted
            response = await client.post(endpoint, json=files)
            response.raise_for_status()
            submitted = True
            if response.content and response.json().get("failed"):
                raise EngineError("slskd 拒绝了部分文件，请检查来源是否在线或已有相同下载")

        async def current() -> list[dict[str, Any]]:
            """筛选本次入队后创建的匹配传输。"""
            return [
                file for file in await self._listed(client, endpoint)
                if file["id"] not in existing and file.get("filename") in names
            ]

        async def stop() -> None:
            """只取消本次新建且仍在队列中的传输。"""
            for file in await current():
                if "completed" not in str(file["state"]).lower():
                    transfer_id = str(UUID(file["id"]))
                    response = await client.delete(f"{endpoint}/{transfer_id}")
                    if response.status_code != 404:
                        response.raise_for_status()

        try:
            await finish(queue())
            total = sum(file["size"] for file in files)
            deadline = monotonic() + 30
            while True:
                transfers = await current()
                done = 0
                speed = 0.0
                downloaded = 0
                for file in transfers:
                    states = {part.strip().lower() for part in file["state"].split(",")}
                    if "completed" in states:
                        if "succeeded" not in states:
                            raise EngineError("Soulseek 传输失败，请检查来源是否在线后重试")
                        done += 1
                        downloaded += int(file["size"])
                    else:
                        speed += max(0.0, float(file.get("averageSpeed") or 0))
                        downloaded += max(0, int(file.get("bytesTransferred") or 0))
                if {file["filename"] for file in transfers} != names and monotonic() >= deadline:
                    raise EngineError("slskd 未找到本次入队的全部文件，请检查来源和队列状态")
                complete = done == len(files)
                await on_progress(ProgressUpdate(
                    progress=100.0 if complete else min(99.9, downloaded * 100 / total) if total else 0.0,
                    downloaded_bytes=downloaded, total_bytes=total, speed_bps=speed,
                    files_done=done, files_total=len(files),
                ))
                if complete:
                    completed = True
                    return self._result(output, transfers)
                await asyncio.sleep(_POLL_SECONDS)
        finally:
            if submitted and not completed:
                with suppress(EngineError, httpx.HTTPError, ValueError, TypeError, KeyError):
                    await finish(stop())

    async def download(
        self, task: DownloadTask, payload: dict[str, Any], options: dict[str, Any],
        settings: AppSettings, on_progress: ProgressCallback,
        cancel_event: asyncio.Event, pause_event: asyncio.Event,
    ) -> Path:
        """提交 Soulseek 下载，并将已完成的结果交给调度器。"""
        username, files = self._request(payload)
        endpoint = f"transfers/downloads/{username}"

        async def execute() -> Path:
            """用当前配置的 slskd 账号执行一次下载。"""
            try:
                async with self._client(settings) as client:
                    output = await self._destination(client, settings)
                    return await self._download(client, endpoint, files, output, on_progress)
            except httpx.HTTPError as exc:
                raise EngineError(_SETUP) from exc
            except (OSError, KeyError, AttributeError, ValueError, TypeError) as exc:
                raise EngineError("slskd 返回了无效的下载状态，或无法访问下载目录") from exc

        return await self._run(task.id, cancel_event, pause_event, execute)
