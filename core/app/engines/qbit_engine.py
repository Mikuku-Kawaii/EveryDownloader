"""通过 qBittorrent WebUI API 管理独立的 BT 下载任务。"""

import asyncio
import base64
import re
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.config import sanitize_filename
from app.core.models import AppSettings, DownloadTask, EngineStatus, EngineType, TaskStatus
from app.engines.base import EngineError, ProgressCallback, ProgressUpdate, fetch_torrent_bytes, is_torrent_url
from app.engines.manager import ManagedEngine, download_url, finish, result_path, task_directory

_POLL_SECONDS = 1.0
_STOPPED_DOWNLOAD = {"pausedDL", "stoppedDL"}
_SETUP = "无法连接 qBittorrent WebUI，请在设置中检查服务地址、用户名和密码"


class QbitEngine(ManagedEngine):
    """通过任务标签绑定种子，恢复时复用原有下载。"""

    name = "qBittorrent"
    engine_type = EngineType.QBIT

    @staticmethod
    async def _login(client: httpx.AsyncClient, settings: AppSettings) -> None:
        """执行 qBittorrent WebUI 登录并刷新会话 Cookie。"""
        if settings.qbit_username or settings.qbit_password:
            login = await client.post("auth/login", data={
                "username": settings.qbit_username, "password": settings.qbit_password,
            })
            login.raise_for_status()
            if login.text.strip() != "Ok.":
                raise EngineError("qBittorrent WebUI 登录失败，请检查用户名和密码")

    @asynccontextmanager
    async def _session(self, settings: AppSettings):
        """登录 WebUI，并让同一个客户端保留会话 Cookie。"""
        try:
            base = settings.qbit_url.rstrip("/")
            async with httpx.AsyncClient(
                base_url=f"{base}/api/v2/", timeout=8, trust_env=False, headers={"Referer": f"{base}/"},
            ) as client:
                await self._login(client, settings)
                yield client
        except (httpx.HTTPError, ValueError) as exc:
            raise EngineError(_SETUP) from exc

    async def _version(self, settings: AppSettings) -> str | None:
        """确认当前账户可以使用 WebUI 并读取版本。"""
        with suppress(EngineError):
            async with self._session(settings) as client:
                response = await client.get("app/version")
                response.raise_for_status()
                if version := re.match(r"v?(\d+(?:\.\d+){1,3})", response.text.strip()):
                    return version[1]
        return None

    async def is_available(self) -> bool:
        """只有 WebUI 可达并能认证时才可执行 BT 下载。"""
        return await self._version(await self.manager.settings()) is not None

    async def status_for(self, settings: AppSettings) -> EngineStatus:
        """显示本地安装状态与 WebUI 服务连接结果。"""
        from app.config import validate_qbit_path

        status, version = await asyncio.gather(self.manager.binary_status(self.name), self._version(settings))
        resolved_path: str | None = status.path
        if settings.qbit_path:
            try:
                resolved_path = str(validate_qbit_path(settings.qbit_path, require_exists=True))
            except (OSError, ValueError):
                pass
        offline = "已找到 qBittorrent，请启动程序并检查 WebUI 连接设置" if resolved_path else _SETUP
        return status.model_copy(update={
            "installed": status.installed or bool(resolved_path) or version is not None,
            "path": resolved_path,
            "version": status.version or version,
            "status_text": "qBittorrent WebUI 已连接" if version is not None else offline,
        })

    @staticmethod
    async def _torrent(client: httpx.AsyncClient, tag: str) -> dict[str, Any] | None:
        """只返回确实持有当前任务标签的种子。"""
        response = await client.get("torrents/info", params={"tag": tag})
        response.raise_for_status()
        found = [item for item in response.json() if tag in {part.strip() for part in item.get("tags", "").split(",")}]
        if len(found) > 1:
            raise EngineError("qBittorrent 中存在多个同名任务标签")
        return found[0] if found else None

    @staticmethod
    async def _action(client: httpx.AsyncClient, torrent: dict[str, Any], action: str) -> None:
        """按种子哈希执行管理操作，兼容 WebUI v2 的新旧操作名。"""
        torrent_hash = torrent["hash"]
        if not isinstance(torrent_hash, str) or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", torrent_hash, re.I):
            raise EngineError("qBittorrent 返回了无效的种子哈希")
        data = {"hashes": torrent_hash}
        if action == "delete":
            data["deleteFiles"] = "false"
        response = await client.post(f"torrents/{action}", data=data)
        if response.status_code in {404, 405} and action in {"pause", "resume"}:
            renamed = {"pause": "stop", "resume": "start"}[action]
            response = await client.post(f"torrents/{renamed}", data=data)
        response.raise_for_status()

    async def _stop(self, client: httpx.AsyncClient, tag: str, cancel: bool, *, pending: bool = False) -> None:
        """按标签停止当前种子，取消时保留已下载的数据。"""
        async with asyncio.timeout(5):
            while True:
                if torrent := await self._torrent(client, tag):
                    await self._action(client, torrent, "delete" if cancel else "pause")
                    return
                if not pending:
                    return
                await asyncio.sleep(_POLL_SECONDS)

    async def cancel(self, task_id: str) -> None:
        """删除正在执行或已暂停的 qBittorrent 任务。"""
        if task_id in self._active:
            await super().cancel(task_id)
            return
        async with self._session(await self.manager.settings()) as client:
            await self._stop(client, f"ed-{task_id}", True)

    @staticmethod
    def _extract_torrent_file(payload: dict[str, Any]) -> tuple[str, bytes] | None:
        """校验并解码前端上传的本地 .torrent 文件。"""
        raw = payload.get("torrent_base64")
        if not isinstance(raw, str) or not raw.strip():
            return None
        cleaned = raw.strip()
        if len(cleaned) > 28 * 1024 * 1024:
            raise EngineError("种子文件体积过大（超过 20 MiB 限制）")
        try:
            decoded = base64.b64decode(cleaned, validate=True)
        except Exception as exc:
            raise EngineError("上传的 .torrent 文件内容无效") from exc
        if not decoded:
            raise EngineError("上传的 .torrent 文件内容为空")
        name = str(payload.get("torrent_filename") or "upload.torrent").strip() or "upload.torrent"
        if not name.lower().endswith(".torrent"):
            name += ".torrent"
        return name, decoded

    async def download(
        self, task: DownloadTask, payload: dict[str, Any], options: dict[str, Any],
        settings: AppSettings, on_progress: ProgressCallback,
        cancel_event: asyncio.Event, pause_event: asyncio.Event,
    ) -> Path:
        """提交或恢复种子，持续同步下载进度、做种数和保存位置。"""
        torrent_file = self._extract_torrent_file(payload)
        url = None if torrent_file else download_url(payload, "magnet", "torrent_url", "url", magnet=True)
        output = task_directory(task, settings)
        tag = f"ed-{task.id}"

        async def execute() -> Path:
            """在同一个 WebUI 会话内跟踪任务并处理停止操作。"""
            try:
                output.mkdir(parents=True, exist_ok=True)
                async with self._session(settings) as client:
                    return await self._download(
                        client, tag, url, output, on_progress, cancel_event,
                        settings=settings, torrent_file=torrent_file,
                    )
            except (OSError, TypeError, KeyError, AttributeError) as exc:
                raise EngineError("qBittorrent 返回了无效的状态，或无法写入下载目录") from exc

        return await self._run(task.id, cancel_event, pause_event, execute)

    async def _download(
        self, client: httpx.AsyncClient, tag: str, url: str | None, output: Path,
        on_progress: ProgressCallback, cancel_event: asyncio.Event,
        *, settings: AppSettings | None = None, torrent_file: tuple[str, bytes] | None = None,
    ) -> Path:
        """从当前任务的种子条目读取进度。"""
        submitted = seen = completed = paused = False
        resume_deadline = 0.0
        try:
            torrent = await self._torrent(client, tag)
            if torrent is None:
                submitted = True
                form_data = {
                    "tags": tag, "savepath": str(output), "autoTMM": "false", "paused": "false", "stopped": "false",
                }
                if torrent_file is not None:
                    fname, raw_bytes = torrent_file
                    response = await finish(client.post(
                        "torrents/add",
                        data=form_data,
                        files={"torrents": (fname, raw_bytes, "application/x-bittorrent")},
                    ))
                else:
                    assert url is not None
                    prefetched: bytes | None = None
                    if settings is not None and is_torrent_url(url):
                        prefetched = await fetch_torrent_bytes(url, settings)
                    if prefetched is not None:
                        fname = sanitize_filename(Path(urlsplit(url).path).name or "download.torrent")
                        if not fname.lower().endswith(".torrent"):
                            fname += ".torrent"
                        response = await finish(client.post(
                            "torrents/add",
                            data=form_data,
                            files={"torrents": (fname, prefetched, "application/x-bittorrent")},
                        ))
                    else:
                        form_data["urls"] = url
                        response = await finish(client.post("torrents/add", data=form_data))
                response.raise_for_status()
                if response.text.strip() != "Ok.":
                    raise EngineError("qBittorrent 未接受种子，请检查 Magnet 或种子文件")
            else:
                result_path(output, torrent.get("save_path") or str(output))
                submitted = True
                seen = True
                state = torrent.get("state", "")
                if state in _STOPPED_DOWNLOAD:
                    await finish(self._action(client, torrent, "resume"))
                    resume_deadline = monotonic() + 5

            deadline = monotonic() + 30
            poll_failures = 0
            while True:
                if torrent is None:
                    if monotonic() >= deadline:
                        raise EngineError("qBittorrent 未找到当前种子，请检查种子是否已经添加")
                else:
                    seen = True
                    state = torrent.get("state")
                    if state in {"error", "missingFiles", "unknown"}:
                        raise EngineError("qBittorrent 下载失败，请检查种子状态和保存位置")
                    progress = max(0.0, min(1.0, float(torrent.get("progress", 0))))
                    raw_total = int(torrent.get("total_size", torrent.get("size", 0)))
                    total = raw_total if raw_total > 0 else None
                    downloaded = int(torrent.get("completed", round((total or 0) * progress)))
                    speed = max(0, int(torrent.get("dlspeed", 0)))
                    eta = int(torrent.get("eta", -1))
                    save_path = result_path(output, torrent.get("save_path") or str(output))
                    content = result_path(output, torrent["content_path"]) if torrent.get("content_path") else save_path
                    # 恢复命令可能先于状态生效，一旦看到运行状态就接受之后的外部暂停。
                    if state not in _STOPPED_DOWNLOAD:
                        resume_deadline = 0.0
                    paused = state in _STOPPED_DOWNLOAD and monotonic() >= resume_deadline
                    await on_progress(ProgressUpdate(
                        progress=progress * 100, downloaded_bytes=max(downloaded, 0), total_bytes=total,
                        speed_bps=0 if paused else speed, eta_seconds=eta if not paused and 0 <= eta < 8640000 else None,
                        detail_text="已在 qBittorrent 中暂停" if paused else f"做种数 {torrent.get('num_seeds', 0)} · 保存位置 {save_path}",
                        status_hint=TaskStatus.PAUSED if paused else None,
                    ))
                    if paused:
                        raise asyncio.CancelledError
                    if progress >= 1 and state not in {"checkingDL", "checkingUP", "checkingResumeData", "moving"}:
                        completed = True
                        return content
                    deadline = monotonic() + 30
                    await asyncio.sleep(_POLL_SECONDS)
                try:
                    torrent = await self._torrent(client, tag)
                    poll_failures = 0
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 403 and settings is not None:
                        await self._login(client, settings)
                        torrent = await self._torrent(client, tag)
                        poll_failures = 0
                    else:
                        raise
                except httpx.HTTPError:
                    poll_failures += 1
                    if poll_failures >= 3:
                        raise
                    await asyncio.sleep(1.5)
                    continue
                if torrent is None:
                    await asyncio.sleep(_POLL_SECONDS)
        finally:
            if submitted and not completed and (not paused or cancel_event.is_set()):
                with suppress(EngineError, httpx.HTTPError, TimeoutError):
                    await finish(self._stop(client, tag, cancel_event.is_set(), pending=not seen))
