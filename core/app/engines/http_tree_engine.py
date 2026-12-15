"""内置 HTTP 文件树下载，支持并发执行和断点续传。"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from time import monotonic
from typing import Any

import httpx

from app.config import safe_join
from app.core.models import AppSettings, DownloadTask
from app.engines.base import (
    EngineError, HttpTreeEngine as BasicHttpTreeEngine, ProgressCallback, ProgressUpdate, validate_download_response,
)
from app.engines.manager import finish, interruptible, task_directory
from app.providers import build_http_client
from app.providers.audio import SourceUnavailable
from app.providers.audio.chinese_music import resolve_music_file

_RANGE = re.compile(r"bytes ([0-9]+)-([0-9]+)/([0-9]+)")
_UNSATISFIED_RANGE = re.compile(r"bytes \*/([0-9]+)")
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_\x60|~0-9A-Za-z-]+")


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


class HttpTreeEngine(BasicHttpTreeEngine):
    """使用单个 HTTP 客户端和四个下载协程保存文件树。"""

    def __init__(self, concurrency: int = 4) -> None:
        """设置每个任务的下载协程数量。"""
        if concurrency < 1:
            raise ValueError("HTTP 下载并发数必须为正数")
        self.concurrency = concurrency
        self._active: dict[str, tuple[asyncio.Event, asyncio.Event]] = {}

    def _files(self, output: Path, payload: dict[str, Any], title: str) -> list[_File]:
        """校验整棵文件树，包括临时文件占用的路径。"""
        nodes = payload.get("files", payload.get("file_tree"))
        if nodes is None:
            nodes = [{
                "url": payload.get("url"), "size_bytes": payload.get("size_bytes"),
                "path": payload.get("path", payload.get("filename")),
            }]
            payload = {**payload, "files": nodes}
        targets = self._targets(output, payload, title)
        default_headers = self._headers(payload.get("headers"))
        files = []
        paths: set[PureWindowsPath] = set()
        try:
            for (target, url, expected), node in zip(targets, nodes, strict=True):
                headers = default_headers.copy()
                headers.update(self._headers(node.get("headers")))
                partial = target.with_name(f"{target.name}.part")
                if safe_join(output, str(partial.relative_to(output))) != partial:
                    raise ValueError("临时文件路径无效")
                for path in (target, partial):
                    key = PureWindowsPath(path)
                    if key in paths:
                        raise ValueError("下载路径重复")
                    paths.add(key)
                files.append(_File(target, partial, url, expected, expected, headers))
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

    @staticmethod
    async def _transfer(
        client: httpx.AsyncClient, file: _File, report: Callable[[int], Awaitable[None]],
    ) -> None:
        """验证范围响应并续写临时文件，完整接收后原子更名。"""
        file.target.parent.mkdir(parents=True, exist_ok=True)
        while True:
            offset = file.written
            headers = file.headers.copy()
            headers.pop("Range", None)
            headers["Accept-Encoding"] = "identity"
            if offset:
                headers["Range"] = f"bytes={offset}-"
            async with client.stream("GET", file.url, headers=headers) as response:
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
                    total = int(length) if length is not None else file.expected
                    end = total
                if file.expected is not None and total != file.expected:
                    raise EngineError("下载源的文件大小与任务记录不符")
                file.total = total
                with file.partial.open("ab" if offset else "wb") as destination:
                    async for chunk in response.aiter_bytes():
                        if end is not None and file.written + len(chunk) > end:
                            raise EngineError("下载源返回的数据超出声明的文件大小")
                        destination.write(chunk)
                        file.written += len(chunk)
                        await report(len(chunk))
                if end is not None and file.written != end:
                    raise EngineError("文件接收不完整，可以重试下载")
                if total is None or file.written == total:
                    break
        file.partial.replace(file.target)
        file.total = file.written
        file.done = True
        await report(0)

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
                if task.provider in ("netease", "qqmusic") and "music_id" in payload:
                    async with build_http_client(settings) as resolver:
                        resolved = await resolve_music_file(resolver, task.provider, payload["music_id"], task.title,
                                                            settings._netease_session)
                files = self._files(output, resolved, task.title)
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
                        await on_progress(ProgressUpdate(
                            progress=min(progress, 100) if done == len(files) else min(progress, 99.9),
                            speed_bps=0.0 if done == len(files) else speed,
                            downloaded_bytes=written, total_bytes=total, files_done=done, files_total=len(files),
                        ))

                await report(0)
                pending = iter(file for file in files if not file.done)
                async with build_http_client(settings) as client:
                    async def worker() -> None:
                        """从队列中领取文件，直到本任务全部完成。"""
                        for file in pending:
                            await self._transfer(client, file, report)

                    workers = [asyncio.create_task(worker()) for _ in range(min(self.concurrency, len(files)))]
                    try:
                        await asyncio.gather(*workers)
                    finally:
                        for worker_task in workers:
                            if not worker_task.done():
                                worker_task.cancel()
                        await finish(asyncio.gather(*workers, return_exceptions=True))
            except httpx.HTTPStatusError as exc:
                raise EngineError(f"HTTP 下载失败（{exc.response.status_code}），请检查链接或访问权限") from exc
            except httpx.RequestError as exc:
                raise EngineError("HTTP 下载连接中断，请检查网络或代理后重试") from exc
            except SourceUnavailable as exc:
                raise EngineError(str(exc)) from exc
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
