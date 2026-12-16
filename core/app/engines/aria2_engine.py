"""通过 JSON-RPC 或本地 aria2c 执行 BT、Magnet 和 HTTP 下载。"""

import asyncio
import base64
import hashlib
import re
from contextlib import suppress
from pathlib import Path
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.models import AppSettings, DownloadTask, EngineStatus, EngineType, TaskStatus
from app.core.organizer import media_files
from app.engines.base import EngineError, ProgressCallback, ProgressUpdate, fetch_torrent_bytes, is_torrent_url
from app.engines.manager import (
    ManagedEngine,
    download_url,
    finish,
    result_path,
    run_cli,
    sanitize_cli_error,
    task_directory,
)

_POLL_SECONDS = 1.0
_ARIA2_PROXY_RE = re.compile(r"proxy|10061|Connection refused", re.I)
_ARIA2_DISK_RE = re.compile(r"No space left|not enough space|disk full|退出码 16", re.I)
_ARIA2_NET_RE = re.compile(r"Timeout|timed out|errorCode=(?:1|2|6|7|19|21|22|24|28)\b", re.I)


def _classify_aria2_failure(exc: EngineError, lines: list[str], *, proxy: str) -> EngineError:
    """将本地 aria2c 退出日志分类为可读中文原因与恢复动作。"""
    if exc.error_code is not None:
        return exc
    text = "\n".join(lines[-40:])
    if proxy and _ARIA2_PROXY_RE.search(text):
        return EngineError(
            "aria2c 连接代理失败，请检查代理设置或切换为直连",
            error_code="PROXY_ERROR",
            recovery_action="open_settings:proxy",
        )
    if _ARIA2_DISK_RE.search(str(exc)) or _ARIA2_DISK_RE.search(text):
        return EngineError(
            "aria2c 无法写入目标目录（空间不足或路径过长），请检查磁盘空间与下载路径后重试",
            error_code="DOWNLOAD_FAILED",
            recovery_action="retry",
        )
    if _ARIA2_NET_RE.search(text):
        return EngineError(
            "aria2c 网络连接超时或上游资源不可达，请检查链接、网络或代理后重试",
            error_code="NETWORK_ERROR",
            recovery_action="open_settings:proxy" if not proxy else "retry",
        )
    detail = next((sanitize_cli_error(line) for line in reversed(lines) if "ERROR" in line or "errorCode=" in line), "")
    if detail and detail not in str(exc):
        return EngineError(f"{exc}（{detail}）")
    return exc
_STATUS_FIELDS = [
    "status", "totalLength", "completedLength", "downloadSpeed", "dir", "files", "followedBy",
    "errorCode", "errorMessage", "connections", "numSeeders", "infoHash",
]
_READOUT = re.compile(r"^\[#[0-9a-f]+\s+(\d+)B/(\d+)B(?:\(\d+%\))?\s", re.I)
_SETUP = "aria2c 不可用，请在「设置 → 核心引擎池」安装 aria2c 或启动并配置 JSON-RPC"


def _bt_detail(metadata: bool, speed: int, peers: int, seeders: int) -> str:
    """报告本机实际连上的节点及元数据阶段。"""
    if metadata:
        phase = "正在获取磁链元数据"
    elif speed:
        phase = "正在传输"
    elif peers:
        phase = "已连接节点，等待数据"
    else:
        phase = "正在寻找可用节点"
    return f"{phase} · 已连接 {peers} 个节点，其中 {seeders} 个做种"


class _MissingDownload(EngineError):
    """aria2 中没有所查询的下载任务。"""


class Aria2Engine(ManagedEngine):
    """接管后台 RPC 任务，或按需运行一个本地 aria2c 进程。"""

    name = "aria2c"
    engine_type = EngineType.ARIA2

    @staticmethod
    def _client() -> httpx.AsyncClient:
        """为 aria2 控制连接禁用下载代理，放宽超时以应对种子解析繁忙。"""
        return httpx.AsyncClient(timeout=10, trust_env=False)

    @staticmethod
    def _http_proxy_only(proxy_url: str) -> str:
        """aria2c 仅支持 HTTP/HTTPS 代理，绝不透传 socks5:// 等不受支持的协议。"""
        if not proxy_url:
            return ""
        return proxy_url if urlsplit(proxy_url).scheme.lower() in {"http", "https"} else ""

    @staticmethod
    def _is_torrent_url(url: str) -> bool:
        """判断链接是否指向 HTTP(S) .torrent 种子文件。"""
        return is_torrent_url(url)

    @staticmethod
    async def _fetch_torrent_bytes(url: str, settings: AppSettings) -> bytes | None:
        """使用应用内 httpx（完整支持 HTTP/SOCKS5 代理）预取 .torrent 文件内容。"""
        return await fetch_torrent_bytes(url, settings)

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
            # aria2 用 HTTP 400 携带 JSON-RPC 业务错误，包括新任务尚无 GID。
            if response.status_code != 400:
                response.raise_for_status()
            body = response.json()
            if error := body.get("error"):
                message = str(error.get("message", "")).lower()
                if method == "tellStatus" and "gid" in message and ("not found" in message or "unknown" in message):
                    raise _MissingDownload("aria2 中找不到此任务")
                raise EngineError(f"aria2 RPC 拒绝 {method} 操作，请检查连接配置与任务状态")
            response.raise_for_status()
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
        self, client: httpx.AsyncClient, task: DownloadTask, url: str | None, output: Path,
        settings: AppSettings, on_progress: ProgressCallback, cancel_event: asyncio.Event,
        torrent_b64: str | None = None,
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

            if status and status.get("dir"):
                previous = task_directory(task, settings, legacy=True)
                if Path(status["dir"]).resolve() == previous:
                    output = previous
            if status is None:
                output.mkdir(parents=True, exist_ok=True)
                args = {
                    "gid": root_gid, "dir": str(output), "continue": "true",
                    "seed-time": "0", "follow-metalink": "false", "auto-file-renaming": "false",
                }
                if proxy := self._http_proxy_only(settings.active_proxy_url):
                    args["all-proxy"] = proxy
                submitted = True
                if torrent_b64:
                    await finish(self._rpc(client, settings, "addTorrent", torrent_b64, [], args))
                else:
                    assert url is not None
                    torrent_bytes = (
                        await self._fetch_torrent_bytes(url, settings)
                        if self._is_torrent_url(url)
                        else None
                    )
                    if torrent_bytes is not None:
                        b64 = base64.b64encode(torrent_bytes).decode("ascii")
                        await finish(self._rpc(client, settings, "addTorrent", b64, [], args))
                    else:
                        await finish(self._rpc(client, settings, "addUri", [url], args))
                gid, status = await self._status(client, settings, root_gid)
            resume_deadline = 0.0
            if status["status"] == "paused":
                if status.get("dir"):
                    result_path(output, status["dir"])
                await finish(self._rpc(client, settings, "unpause", gid))
                resume_deadline = monotonic() + 5

            poll_failures = 0
            while True:
                state = status["status"]
                if state in {"error", "removed"}:
                    code = str(status.get("errorCode") or "").strip()
                    reason = str(status.get("errorMessage") or "").strip()
                    detail = f"（错误码 {code}: {reason}）" if code or reason else ""
                    raise EngineError(f"aria2 下载失败{detail}，请检查资源、网络或下载目录后重试")
                if status.get("dir"):
                    result_path(output, status["dir"])
                total = int(status.get("totalLength", 0))
                downloaded = int(status.get("completedLength", 0))
                speed = int(status.get("downloadSpeed", 0)) if state != "complete" else 0
                detail = None
                if state != "paused":
                    resume_deadline = 0.0
                paused = state == "paused" and monotonic() >= resume_deadline
                if paused:
                    speed = 0
                    detail = "已在 aria2 中暂停"
                elif state == "waiting":
                    detail = "正在 aria2 队列中等待"
                elif state == "active" and (status.get("infoHash") or (url or "").startswith("magnet:") or torrent_b64):
                    detail = _bt_detail(not total and (url or "").startswith("magnet:"), speed,
                                        int(status.get("connections", 0)), int(status.get("numSeeders", 0)))
                paths = [
                    result_path(output, file["path"]) for file in status.get("files", [])
                    if file.get("path") and str(file.get("selected", "true")).lower() != "false"
                ]
                await on_progress(ProgressUpdate(
                    progress=100.0 if state == "complete" else min(100.0, downloaded * 100 / total) if total else 0.0,
                    downloaded_bytes=downloaded, total_bytes=total or None, speed_bps=speed,
                    eta_seconds=max(0, (total - downloaded) // speed) if total and speed else None,
                    detail_text=detail, status_hint=TaskStatus.PAUSED if paused else None,
                ))
                if paused:
                    raise asyncio.CancelledError
                if state == "complete":
                    completed = True
                    return paths[0] if len(paths) == 1 else output
                await asyncio.sleep(_POLL_SECONDS)
                try:
                    gid, status = await self._status(client, settings, root_gid)
                    poll_failures = 0
                except EngineError:
                    poll_failures += 1
                    if poll_failures >= 3:
                        raise
                    await asyncio.sleep(1.5)
        finally:
            if submitted and not completed:
                with suppress(EngineError):
                    await finish(self._control(client, settings, task.id, cancel_event.is_set()))

    async def _download_local(
        self, url: str | None, output: Path, settings: AppSettings, on_progress: ProgressCallback,
        torrent_b64: str | None = None,
    ) -> Path:
        """本地运行单一任务，保留 aria2 的续传控制文件。"""
        args = [
            str(self.require_binary()), "--no-conf", f"--dir={output}", "--continue=true",
            "--seed-time=0", "--summary-interval=1", "--show-console-readout=true", "--enable-color=false",
            "--human-readable=false", "--truncate-console-readout=false",
            "--auto-file-renaming=false", "--follow-metalink=false", "--file-allocation=none", "--auto-save-interval=1",
        ]
        if proxy := self._http_proxy_only(settings.active_proxy_url):
            args.append(f"--all-proxy={proxy}")
        temp_torrent: Path | None = None
        if torrent_b64:
            output.mkdir(parents=True, exist_ok=True)
            temp_torrent = result_path(output, ".ed-upload.torrent")
            temp_torrent.write_bytes(base64.b64decode(torrent_b64))
            args += ["--", str(temp_torrent)]
        else:
            assert url is not None
            torrent_bytes = (
                await self._fetch_torrent_bytes(url, settings)
                if self._is_torrent_url(url)
                else None
            )
            if torrent_bytes is not None:
                output.mkdir(parents=True, exist_ok=True)
                temp_torrent = result_path(output, ".ed-upload.torrent")
                temp_torrent.write_bytes(torrent_bytes)
                args += ["--", str(temp_torrent)]
            else:
                args += ["--", url]

        last_total = 0
        magnet = (url or "").startswith("magnet:")
        captured_lines: list[str] = []
        proxy = self._http_proxy_only(settings.active_proxy_url)

        async def consume(line: str) -> None:
            """读取未舍入的字节数，磁链还没有百分比时也发布节点状态。"""
            nonlocal last_total
            if line.strip():
                captured_lines.append(line)
                if len(captured_lines) > 40:
                    del captured_lines[:-40]
            match = _READOUT.match(line)
            if not match:
                return
            downloaded, total = map(int, match.groups())
            counters = dict(re.findall(r"\b(CN|SD|DL):(\d+)", line))
            speed = int(counters.get("DL", 0))
            last_total = total
            detail = None
            if magnet or torrent_b64 or "SD" in counters:
                detail = _bt_detail(magnet and not total, speed, int(counters.get("CN", 0)), int(counters.get("SD", 0)))
            await on_progress(ProgressUpdate(
                progress=min(100, downloaded * 100 / total) if total else 0, speed_bps=speed,
                downloaded_bytes=downloaded, total_bytes=total or None, detail_text=detail,
                eta_seconds=max(0, (total - downloaded) // speed) if total and speed else None,
            ))

        try:
            await run_cli(args, output, self.name, consume)
        except EngineError as exc:
            raise _classify_aria2_failure(exc, captured_lines, proxy=proxy) from exc
        finally:
            if temp_torrent is not None:
                with suppress(OSError):
                    temp_torrent.unlink(missing_ok=True)
        if not last_total:
            # 小文件可能在首次进度输出前完成。
            last_total = await asyncio.to_thread(lambda: sum(
                file.stat().st_size for file in media_files(output) if file.suffix.lower() not in {".aria2", ".torrent"}
            ))
        await on_progress(ProgressUpdate(progress=100, speed_bps=0, downloaded_bytes=last_total,
                                         total_bytes=last_total, detail_text="传输完成"))
        return output

    @staticmethod
    def _extract_torrent_base64(payload: dict[str, Any]) -> str | None:
        """校验并提取前端上传的本地 .torrent 文件 Base64 内容。"""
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
        return cleaned

    async def download(
        self, task: DownloadTask, payload: dict[str, Any], options: dict[str, Any],
        settings: AppSettings, on_progress: ProgressCallback,
        cancel_event: asyncio.Event, pause_event: asyncio.Event,
    ) -> Path:
        """优先使用配置的 RPC，连接失败时调用已安装的 aria2c。"""
        torrent_b64 = self._extract_torrent_base64(payload)
        url = None if torrent_b64 else download_url(payload, "magnet", "torrent_url", "url", magnet=True)
        output = task_directory(task, settings)

        async def execute() -> Path:
            """探测连接后选择本次任务的执行通道，RPC 不可用时自动降级本地 aria2c。"""
            async with self._client() as client:
                if await self._version(client, settings) is not None:
                    try:
                        return await self._download_rpc(
                            client, task, url, output, settings, on_progress, cancel_event, torrent_b64=torrent_b64,
                        )
                    except (OSError, KeyError, ValueError, TypeError) as exc:
                        raise EngineError("aria2 返回了无效的下载状态，或无法写入下载目录") from exc
            if self.manager.find_binary(self.name) is None:
                raise EngineError(_SETUP)
            return await self._download_local(url, output, settings, on_progress, torrent_b64=torrent_b64)

        return await self._run(task.id, cancel_event, pause_event, execute)
