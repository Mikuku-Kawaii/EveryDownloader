"""内置 HTTP 文件树下载，支持并发执行、精确筛选、指数退避重试、断点续传与网盘直链刷新。"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path, PureWindowsPath
from time import monotonic
from typing import TYPE_CHECKING, Any

import httpx

from app.config import safe_join
from app.core.models import AppSettings, CloudFileEntry, DownloadTask, MediaCategory, TaskSubFile
from app.engines.base import (
    EngineError,
    HttpTreeEngine as BasicHttpTreeEngine,
    ProgressCallback,
    ProgressUpdate,
    validate_download_response,
)
from app.engines.manager import finish, interruptible, task_directory
from app.providers import build_http_client
from app.providers.audio import SourceUnavailable
from app.providers.audio.chinese_music import resolve_music_file
from app.providers.cloud.drivers import AliyunDriver, BaiduDriver, Pan123Driver, QuarkUcDriver, TianyiDriver
from app.providers.cloud.github import GitHubDriver, github_download_url
from app.providers.cloud.lanzou import LanzouDriver
from app.providers.cloud.link_parser import extract_links
from app.providers.cloud.public_libraries import LIBRARIES, PublicLibraryDriver
from app.providers.cloud.transport import CloudError

if TYPE_CHECKING:
    from app.db import Database

_RANGE = re.compile(r"bytes ([0-9]+)-([0-9]+)/([0-9]+)")
_UNSATISFIED_RANGE = re.compile(r"bytes \*/([0-9]+)")
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_\x60|~0-9A-Za-z-]+")
_RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
_CLOUD_EXPIRED_STATUS = frozenset({401, 403, 410})
_CLOUD_DRIVERS: dict[str, Callable[[httpx.AsyncClient, str], Any]] = {
    "quark": partial(QuarkUcDriver, platform="quark"),
    "uc": partial(QuarkUcDriver, platform="uc"),
    "baidu": BaiduDriver,
    "aliyun": AliyunDriver,
    "pan123": Pan123Driver,
    "tianyi": TianyiDriver,
    "lanzou": LanzouDriver,
    "github": GitHubDriver,
    **dict.fromkeys(LIBRARIES, PublicLibraryDriver),
}


def _norm_rel(path: str) -> str:
    """将文件树相对路径归一化为正斜杠形式以便精确匹配勾选清单。"""
    return "/".join(PureWindowsPath(path).parts).casefold()


@dataclass
class _CloudContext:
    """网盘直链过期重解析所需的分享和条目上下文。"""

    platform: str
    share_url: str
    passcode: str
    account_id: str | None
    item: CloudFileEntry


@dataclass
class _File:
    """一个目标及其当前落盘状态。"""

    target: Path
    partial: Path
    url: str
    expected: int | None
    total: int | None
    headers: httpx.Headers
    written: int = 0
    done: bool = False
    cloud_ctx: _CloudContext | None = None
    requires_runtime_auth: bool = False
    detect_audio: bool = False


def _audio_target(file: _File) -> Path:
    """喜马拉雅部分 MP3/M4A 的后缀和响应类型都不准确，续传完成后按文件头确定格式。"""
    with file.partial.open("rb") as stream:
        header = stream.read(12)
    if header[4:8] == b"ftyp":
        suffix = ".m4a"
    elif header.startswith(b"ID3") or (len(header) >= 2 and header[0] == 0xFF and header[1] & 0xE0 == 0xE0):
        suffix = ".mp3"
    else:
        raise EngineError("喜马拉雅未返回可识别的音频，请重新获取链接")
    target = file.target.with_suffix(suffix)
    if safe_join(target.parent, target.name) != target or (target != file.target and target.exists()):
        raise EngineError("音频文件路径冲突，请检查任务目录")
    return target


class HttpTreeEngine(BasicHttpTreeEngine):
    """使用单个 HTTP 客户端和四个下载协程保存文件树。"""

    def __init__(
        self,
        concurrency: int = 4,
        *,
        db: "Database | None" = None,
        retry_delays: tuple[float, ...] = (0.4, 0.8, 1.6),
    ) -> None:
        """设置每个任务的下载协程数量、可选数据库与瞬时错误重试退避间隔。"""
        if concurrency < 1:
            raise ValueError("HTTP 下载并发数必须为正数")
        self.concurrency = concurrency
        self.db = db
        self.retry_delays = retry_delays
        self._active: dict[str, tuple[asyncio.Event, asyncio.Event]] = {}

    @staticmethod
    def _filter_nodes(
        nodes: list[dict[str, Any]],
        selected_files: Any,
    ) -> list[dict[str, Any]]:
        """当任务显式指定 options.selected_files 时，仅保留勾选的条目。"""
        if not isinstance(selected_files, list) or not selected_files:
            return nodes
        wanted = {_norm_rel(str(item)) for item in selected_files if isinstance(item, str) and item.strip()}
        if not wanted:
            return nodes
        filtered = []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            raw_path = node.get("path") or node.get("filename") or ""
            if isinstance(raw_path, str) and _norm_rel(raw_path) in wanted:
                filtered.append(node)
        if not filtered:
            raise EngineError("未选中任何可下载文件")
        return filtered

    def _build_cloud_context(
        self,
        task: DownloadTask,
        node: dict[str, Any],
        payload: dict[str, Any],
        options: dict[str, Any],
        target_name: str,
        expected: int | None,
    ) -> _CloudContext | None:
        """提取可用于网盘直链过期重解析的上下文信息。"""
        if task.category != MediaCategory.CLOUD:
            return None
        share_url = node.get("share_url") or payload.get("share_url") or options.get("share_url")
        if not isinstance(share_url, str) or not share_url.strip():
            return None
        passcode = str(node.get("passcode") or payload.get("passcode") or options.get("passcode") or "")
        account_id = node.get("account_id") or payload.get("account_id") or options.get("account_id")
        raw_item = node.get("item") or payload.get("item")
        entry: CloudFileEntry | None = None
        if isinstance(raw_item, dict):
            try:
                entry = CloudFileEntry.model_validate(raw_item)
            except ValueError:
                entry = None
        if entry is None and node.get("id"):
            entry = CloudFileEntry(
                id=str(node["id"]),
                name=target_name,
                is_dir=False,
                size_bytes=expected,
                extra=node.get("extra") if isinstance(node.get("extra"), dict) else {},
            )
        if entry is None:
            return None
        return _CloudContext(
            platform=task.provider,
            share_url=share_url.strip(),
            passcode=passcode,
            account_id=str(account_id) if account_id else None,
            item=entry,
        )

    def _files(
        self,
        task: DownloadTask,
        output: Path,
        payload: dict[str, Any],
        options: dict[str, Any],
    ) -> list[_File]:
        """校验整棵文件树（含 selected_files 精确过滤）及临时文件占用的路径。"""
        nodes = payload.get("files", payload.get("file_tree"))
        if nodes is None:
            nodes = [{
                "url": payload.get("url"),
                "size_bytes": payload.get("size_bytes"),
                "path": payload.get("path", payload.get("filename")),
                **({"id": payload["id"]} if "id" in payload else {}),
                **({"extra": payload["extra"]} if "extra" in payload else {}),
            }]
        if not isinstance(nodes, list) or not nodes:
            raise EngineError("缺少可下载的 HTTP 文件")
        selected = options.get("selected_files") or payload.get("selected_files")
        nodes = self._filter_nodes(nodes, selected)
        filtered_payload = {**payload, "files": nodes}

        targets = self._targets(output, filtered_payload, task.title)
        default_headers = self._headers(payload.get("headers"))
        files = []
        paths: set[PureWindowsPath] = set()
        try:
            for (target, url, expected), node in zip(targets, nodes, strict=True):
                headers = default_headers.copy()
                headers.update(self._headers(node.get("headers")))
                partial_path = target.with_name(f"{target.name}.part")
                if safe_join(output, str(partial_path.relative_to(output))) != partial_path:
                    raise ValueError("临时文件路径无效")
                for path in (target, partial_path):
                    key = PureWindowsPath(path)
                    if key in paths:
                        raise ValueError("下载路径重复")
                    paths.add(key)
                cloud_ctx = self._build_cloud_context(task, node, payload, options, target.name, expected)
                requires_runtime_auth = bool(node.get("requires_runtime_auth") or payload.get("requires_runtime_auth"))
                files.append(_File(
                    target, partial_path, url, expected, expected, headers,
                    cloud_ctx=cloud_ctx, requires_runtime_auth=requires_runtime_auth,
                    detect_audio=task.provider == "ximalaya_asmr" and len(nodes) == 1,
                ))
            if any(any(parent in paths for parent in path.parents) for path in paths):
                raise ValueError("有文件与目录同名")
        except ValueError as exc:
            raise EngineError("文件树包含冲突的路径或无效的文件大小") from exc
        return files

    @staticmethod
    def _headers(value: Any) -> httpx.Headers:
        """校验可选请求头，用 HTTP 的不区分大小写规则合并字段。"""
        if value is None:
            return httpx.Headers()
        if not isinstance(value, dict) or any(
            not isinstance(name, str) or not _HEADER_NAME.fullmatch(name)
            or not isinstance(content, str) or re.search(r"[^\x20-\x7e\t]", content)
            for name, content in value.items()
        ):
            raise EngineError("HTTP 下载请求头格式无效")
        return httpx.Headers({name.lower(): content for name, content in value.items()})

    async def _re_resolve_cloud(
        self, client: httpx.AsyncClient, file: _File, settings: AppSettings,
    ) -> bool:
        """网盘直链过期（401/403/410）时回调对应 Driver 重新解析真实下载地址。"""
        ctx = file.cloud_ctx
        if ctx is None:
            return False
        factory = _CLOUD_DRIVERS.get(ctx.platform)
        if factory is None:
            return False
        link = next(iter(extract_links(ctx.share_url)), None)
        if link is None or link.platform.casefold() != ctx.platform.casefold():
            return False
        if ctx.passcode.strip():
            link.passcode = ctx.passcode.strip()
        credential = ""
        if ctx.account_id and self.db is None:
            return False
        if self.db is not None:
            if ctx.account_id:
                account = await self.db.get_cloud_account(ctx.account_id)
                if account is None or account.platform.casefold() != ctx.platform.casefold():
                    return False
                credential = account.credential
            else:
                account = await self.db.get_default_cloud_account(ctx.platform)
                if account is not None:
                    if account.platform.casefold() != ctx.platform.casefold():
                        return False
                    credential = account.credential
        try:
            resolved = await factory(client, credential).resolve(link, ctx.item)
        except (CloudError, httpx.HTTPError, ValueError):
            return False
        if not resolved.ok or not resolved.download_url:
            return False
        new_url = resolved.download_url
        new_headers = dict(resolved.headers or {})
        if link.platform == "github":
            new_url = github_download_url(new_url, settings.cloud_github_mirror, new_headers)
        file.url = new_url
        file.headers = httpx.Headers({k.lower(): v for k, v in new_headers.items()})
        return True

    async def _sleep_backoff(
        self, delay: float, cancel_event: asyncio.Event, pause_event: asyncio.Event,
    ) -> None:
        """可被暂停或取消即时唤醒的退避等待。"""
        if delay <= 0:
            return
        watchers = [asyncio.create_task(cancel_event.wait()), asyncio.create_task(pause_event.wait())]
        try:
            done, _ = await asyncio.wait(watchers, timeout=delay, return_when=asyncio.FIRST_COMPLETED)
            if done or cancel_event.is_set() or pause_event.is_set():
                raise asyncio.CancelledError
        finally:
            for watcher in watchers:
                if not watcher.done():
                    watcher.cancel()
            await asyncio.gather(*watchers, return_exceptions=True)

    async def _transfer_once(
        self,
        client: httpx.AsyncClient,
        file: _File,
        report: Callable[[int], Awaitable[None]],
    ) -> None:
        """单次请求验证范围响应并使用 asyncio.to_thread 异步写入临时文件。"""
        await asyncio.to_thread(file.target.parent.mkdir, parents=True, exist_ok=True)
        while True:
            offset = file.written
            headers = file.headers.copy()
            headers.pop("Range", None)
            headers["Accept-Encoding"] = "identity"
            if offset:
                headers["Range"] = f"bytes={offset}-"
            async with client.stream("GET", file.url, headers=headers) as response:
                if (
                    file.cloud_ctx is not None
                    and response.status_code in _CLOUD_EXPIRED_STATUS
                    and response.headers.get("cf-mitigated", "").strip().lower() != "challenge"
                ):
                    response.raise_for_status()
                validate_download_response(response, file.target, file.url)
                if response.status_code == 416 and offset:
                    size = _UNSATISFIED_RANGE.fullmatch(response.headers.get("content-range", ""))
                    if size and int(size[1]) == offset and file.expected in (None, offset):
                        file.total = offset
                        break
                    file.written = 0
                    continue
                response.raise_for_status()
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise EngineError("下载源返回了不支持续传的内容编码")
                length = response.headers.get("content-length")
                if response.status_code == 206:
                    match = _RANGE.fullmatch(response.headers.get("content-range", ""))
                    if match is None:
                        raise EngineError("下载源返回了无效的续传范围")
                    start, end, total = map(int, match.groups())
                    if start != offset or not start <= end < total or (length and length != str(end - start + 1)):
                        raise EngineError("下载源返回的续传范围与本地文件不符")
                    if file.total is not None and file.total != total:
                        raise EngineError("下载源的文件大小已变更，请重新获取链接")
                    end += 1
                else:
                    offset = file.written = 0
                    total = int(length) if length is not None and length.isascii() and length.isdecimal() else file.expected
                    end = total
                if file.expected is not None and total != file.expected:
                    raise EngineError("下载源的文件大小与任务记录不符")
                file.total = total
                dest = await asyncio.to_thread(file.partial.open, "ab" if offset else "wb")
                try:
                    async for chunk in response.aiter_bytes():
                        if end is not None and file.written + len(chunk) > end:
                            raise EngineError("下载源返回的数据超出声明的文件大小")
                        await asyncio.to_thread(dest.write, chunk)
                        file.written += len(chunk)
                        await report(len(chunk))
                finally:
                    await asyncio.to_thread(dest.close)
                if end is not None and file.written != end:
                    raise EngineError("文件接收不完整，可以重试下载")
                if total is None or file.written == total:
                    break
        if file.detect_audio:
            file.target = await asyncio.to_thread(_audio_target, file)
        await asyncio.to_thread(file.partial.replace, file.target)
        file.total = file.written
        file.done = True
        await report(0)

    async def _transfer(
        self,
        client: httpx.AsyncClient,
        file: _File,
        report: Callable[[int], Awaitable[None]],
        settings: AppSettings,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
    ) -> None:
        """执行带指数退避重试及网盘过期直链重解析的完整文件传输。"""
        if file.requires_runtime_auth and file.cloud_ctx is not None:
            await self._re_resolve_cloud(client, file, settings)
        refreshed_cloud = False
        attempt = 0
        while True:
            try:
                await self._transfer_once(client, file, report)
                return
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status in _CLOUD_EXPIRED_STATUS and not refreshed_cloud and file.cloud_ctx is not None:
                    refreshed_cloud = True
                    if await self._re_resolve_cloud(client, file, settings):
                        continue
                if status in _RETRYABLE_STATUS and attempt < len(self.retry_delays):
                    delay = self.retry_delays[attempt]
                    attempt += 1
                    await self._sleep_backoff(delay, cancel_event, pause_event)
                    continue
                raise
            except (httpx.RequestError, TimeoutError):
                if attempt < len(self.retry_delays):
                    delay = self.retry_delays[attempt]
                    attempt += 1
                    await self._sleep_backoff(delay, cancel_event, pause_event)
                    continue
                raise

    async def download(
        self, task: DownloadTask, payload: dict[str, Any], options: dict[str, Any],
        settings: AppSettings, on_progress: ProgressCallback,
        cancel_event: asyncio.Event, pause_event: asyncio.Event,
    ) -> Path:
        """并行下载文件并汇总进度，停止后保留已写入的数据。"""
        if cancel_event.is_set() or pause_event.is_set():
            raise asyncio.CancelledError
        if task.id in self._active:
            raise EngineError("下载任务正在执行")
        output = task_directory(task, settings)

        async def transfer() -> Path:
            """执行本次文件树传输并在退出时回收全部下载协程。"""
            try:
                resolved = payload
                if task.provider == "letmoe" and "resource_id" in payload:
                    from app.providers.game_sources import ERRORS, hosted_file
                    if self.db is None:
                        raise EngineError("请先配置 NextMoe 密钥")
                    async with build_http_client(settings) as resolver:
                        try:
                            resolved = await hosted_file(resolver, self.db.games, payload)
                        except ERRORS as exc:
                            raise EngineError("无法读取 LetMoe 托管文件，请检查密钥和资源权限") from exc
                if task.provider in ("netease", "qqmusic") and "music_id" in payload:
                    async with build_http_client(settings) as resolver:
                        account_session = (
                            settings._netease_session if task.provider == "netease" else settings._qqmusic_session
                        )
                        resolved = await resolve_music_file(
                            resolver, task.provider, payload["music_id"], task.title, account_session,
                        )
                files = self._files(task, output, resolved, options)
                for file in files:
                    if file.target.is_file():
                        size = file.target.stat().st_size
                        if file.expected in (None, size):
                            file.written = file.total = size
                            file.done = True
                    if not file.done and file.partial.is_file():
                        file.written = file.partial.stat().st_size

                last_sample = monotonic()
                received = 0
                speed = 0.0
                lock = asyncio.Lock()

                async def report(transferred: int) -> None:
                    """汇总总字节数、完成文件数和最近采样间隔的速率。"""
                    nonlocal last_sample, received, speed
                    if cancel_event.is_set() or pause_event.is_set():
                        raise asyncio.CancelledError
                    async with lock:
                        received += transferred
                        now = monotonic()
                        elapsed = now - last_sample
                        if elapsed >= 0.1 or (speed == 0 and received):
                            speed = received / max(elapsed, 0.001)
                            received = 0
                            last_sample = now
                        done = sum(file.done for file in files)
                        written = sum(file.written for file in files)
                        known = [file.total for file in files if file.total is not None]
                        total = sum(known) if len(known) == len(files) else None
                        progress = written * 100 / total if total else done * 100 / len(files)
                        sub_files = [
                            TaskSubFile(
                                name=str(f.target.relative_to(output)).replace("\\", "/"),
                                total_bytes=f.total,
                                downloaded_bytes=f.written,
                                progress=(
                                    100.0
                                    if f.done
                                    else (min(99.9, f.written * 100 / f.total) if f.total else 0.0)
                                ),
                                status="completed" if f.done else ("downloading" if f.written > 0 else "queued"),
                            )
                            for f in files
                        ]
                        await on_progress(ProgressUpdate(
                            progress=min(progress, 100) if done == len(files) else min(progress, 99.9),
                            speed_bps=0.0 if done == len(files) else speed,
                            downloaded_bytes=written, total_bytes=total, files_done=done, files_total=len(files),
                            sub_files=sub_files,
                        ))

                await report(0)
                pending = iter(file for file in files if not file.done)
                async with build_http_client(settings) as client:
                    async def worker() -> None:
                        """从队列中领取文件，直到本任务全部完成。"""
                        for file in pending:
                            await self._transfer(client, file, report, settings, cancel_event, pause_event)

                    workers = [asyncio.create_task(worker()) for _ in range(min(self.concurrency, len(files)))]
                    try:
                        await asyncio.gather(*workers)
                    finally:
                        for worker_task in workers:
                            if not worker_task.done():
                                worker_task.cancel()
                        await finish(asyncio.gather(*workers, return_exceptions=True))
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                action = "relogin:cloud" if (task.category == MediaCategory.CLOUD and status in _CLOUD_EXPIRED_STATUS) else "retry"
                code = "AUTH_EXPIRED" if action == "relogin:cloud" else "HTTP_ERROR"
                raise EngineError(
                    f"HTTP 下载失败（{status}），请检查链接或访问权限",
                    error_code=code,
                    recovery_action=action,
                ) from exc
            except httpx.RequestError as exc:
                raise EngineError(
                    "HTTP 下载连接中断，请检查网络或代理后重试",
                    error_code="NETWORK_ERROR",
                    recovery_action="retry",
                ) from exc
            except SourceUnavailable as exc:
                raise EngineError(str(exc), error_code="AUTH_EXPIRED", recovery_action="relogin:music") from exc
            except (OSError, ValueError) as exc:
                raise EngineError("无法保存 HTTP 下载，请检查文件大小、下载目录或代理设置") from exc
            return files[0].target if len(files) == 1 else output

        self._active[task.id] = cancel_event, pause_event
        try:
            return await interruptible(transfer(), cancel_event, pause_event)
        finally:
            del self._active[task.id]

    async def pause(self, task_id: str) -> None:
        """停止当前传输并保留临时文件。"""
        if signals := self._active.get(task_id):
            signals[1].set()

    async def cancel(self, task_id: str) -> None:
        """取消当前传输并回收所有 HTTP 请求。"""
        if signals := self._active.get(task_id):
            signals[0].set()
