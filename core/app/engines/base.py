"""下载引擎接口、注册表和内置 HTTP 下载。"""

import asyncio
import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from time import monotonic
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

from app.config import safe_join, sanitize_filename
from app.core.models import (
    AppSettings,
    DownloadTask,
    EngineStatus,
    EngineType,
    RecoveryAction,
    TaskStatus,
    TaskSubFile,
)
from app.providers import build_http_client

logger = logging.getLogger(__name__)

_ENGINE_NAMES = {
    EngineType.ARIA2: "aria2c",
    EngineType.QBIT: "qBittorrent",
    EngineType.HTTP_TREE: "内置 HTTP",
    EngineType.YTDLP: "yt-dlp",
    EngineType.BBDOWN: "BBDown",
    EngineType.SLSKD: "slskd",
    EngineType.FFMPEG: "FFmpeg",
}
_ENGINE_ROLES = {
    EngineType.ARIA2: "BT / Magnet / HTTP 下载",
    EngineType.QBIT: "BT / Magnet 下载",
    EngineType.HTTP_TREE: "HTTP / 文件树下载",
    EngineType.YTDLP: "流媒体下载",
    EngineType.BBDOWN: "B 站视频下载",
    EngineType.SLSKD: "Soulseek 音频下载",
    EngineType.FFMPEG: "媒体转码与封装",
}
_MEDIA_SUFFIXES = {".mp3", ".m4a", ".flac", ".wav", ".mp4", ".mkv", ".zip", ".7z", ".rar", ".ass", ".srt", ".lrc"}


@dataclass(slots=True)
class ProgressUpdate:
    """引擎的增量进度；可省略尚未知晓的字段。"""

    progress: float | None = None
    speed_bps: float | None = None
    downloaded_bytes: int | None = None
    total_bytes: int | None = None
    files_done: int | None = None
    files_total: int | None = None
    eta_seconds: int | None = None
    detail_text: str | None = None
    status_hint: TaskStatus | None = None
    sub_files: list[TaskSubFile] | None = None


ProgressCallback = Callable[[ProgressUpdate], Awaitable[None]]


class EngineError(RuntimeError):
    """可直接显示给用户并用于指导恢复的下载错误。"""

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        recovery_action: RecoveryAction | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.recovery_action = recovery_action


def is_torrent_url(url: str) -> bool:
    """判断链接是否指向 HTTP(S) .torrent 种子文件。"""
    parts = urlsplit(url)
    return parts.scheme in {"http", "https"} and parts.path.lower().endswith(".torrent")


MAX_TORRENT_BYTES = 10 * 1024 * 1024


async def fetch_torrent_bytes(url: str, settings: AppSettings) -> bytes | None:
    """使用应用内 httpx（完整支持 HTTP/SOCKS5 代理）流式预取并限制最大 10 MiB 的 .torrent 内容。"""
    try:
        async with build_http_client(settings, timeout=12) as client:
            async with client.stream("GET", url) as resp:
                resp.raise_for_status()
                raw_length = resp.headers.get("content-length", "")
                if raw_length.isascii() and raw_length.isdecimal() and int(raw_length) > MAX_TORRENT_BYTES:
                    return None
                buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) > MAX_TORRENT_BYTES:
                        return None
            if len(buf) >= 16 and buf[:1] == b"d":
                return bytes(buf)
    except (httpx.HTTPError, ValueError, TimeoutError):
        pass
    return None


def validate_download_response(response: httpx.Response, target: Path, url: str) -> None:
    """在写入临时文件前拦截明确的人机挑战和媒体链接返回的网页。"""
    challenge = response.headers.get("cf-mitigated", "").strip().lower() == "challenge"
    content_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    # 416 响应的 HTML 正文可以是正常的范围错误页，续传逻辑会另行校验。
    if challenge or (content_type == "text/html" and response.status_code != 416 and (
        target.suffix.lower() in _MEDIA_SUFFIXES or Path(unquote(urlsplit(url).path)).suffix.lower() in _MEDIA_SUFFIXES
        or re.fullmatch(r"\.(?:[zr]\d{2,4}|\d{3,5})", target.suffix, re.I)
    )):
        raise EngineError("下载源返回了网页或人机验证，请检查 Cookie、代理设置或更换下载源")
    if response.status_code in (202, 204, 205):
        raise EngineError(f"下载源尚未返回文件（HTTP {response.status_code}），请稍后重试或重新获取链接")


class BaseEngine(ABC):
    """一个可独立检查状态、执行和停止任务的下载适配器。"""

    name: str
    engine_type: EngineType

    @abstractmethod
    async def is_available(self) -> bool:
        """检查下载引擎是否可用。"""

    @abstractmethod
    async def get_status(self) -> EngineStatus:
        """获取引擎安装状态和版本信息。"""

    @abstractmethod
    async def download(
        self,
        task: DownloadTask,
        payload: dict[str, Any],
        options: dict[str, Any],
        settings: AppSettings,
        on_progress: ProgressCallback,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
    ) -> Path:
        """下载并返回结果路径；收到停止信号时清理当前执行资源。"""

    @abstractmethod
    async def pause(self, task_id: str) -> None:
        """暂停外部下载并保留可恢复进度。"""

    @abstractmethod
    async def cancel(self, task_id: str) -> None:
        """停止外部下载并释放引擎持有的资源。"""

    async def check_update(self) -> EngineStatus:
        """查询版本和更新状态，默认沿用当前状态。"""
        return await self.get_status()

    async def update(self) -> EngineStatus:
        """更新引擎并返回更新后的状态。"""
        raise NotImplementedError


class EngineRegistry:
    """按引擎类型注册适配器，并为引擎中心汇总状态。"""

    def __init__(self) -> None:
        self._engines: dict[EngineType, BaseEngine] = {}

    def register(self, engine: BaseEngine) -> None:
        """注册或替换指定类型的引擎。"""
        self._engines[engine.engine_type] = engine

    def get(self, engine_type: EngineType) -> BaseEngine | None:
        """按类型获取适配器。"""
        return self._engines.get(engine_type)

    def get_by_name(self, name: str) -> BaseEngine | None:
        """按 API 使用的引擎名称或类型查找适配器。"""
        name = name.casefold()
        return next(
            (engine for kind, engine in self._engines.items() if name in {kind.value, engine.name.casefold()}),
            None,
        )

    def known_name(self, name: str) -> bool:
        """识别尚未接入适配器的标准引擎名称。"""
        name = name.casefold()
        return any(name in {kind.value, label.casefold()} for kind, label in _ENGINE_NAMES.items())

    def display_name(self, engine_type: EngineType) -> str:
        """返回可用于任务提示的引擎名称。"""
        engine = self.get(engine_type)
        return engine.name if engine is not None else _ENGINE_NAMES[engine_type]

    async def list_statuses(self, *, check_updates: bool = False) -> list[EngineStatus]:
        """汇总核心下载引擎的状态，单个适配器失败时仍返回其他引擎。"""
        kinds = tuple(kind for kind in EngineType if kind != EngineType.FFMPEG)
        return list(await asyncio.gather(*(self._status(kind, check_updates) for kind in kinds)))

    async def _status(self, kind: EngineType, check_updates: bool) -> EngineStatus:
        """获取单个引擎的状态，并转换适配器异常。"""
        engine = self.get(kind)
        status_text = "下载引擎尚未接入"
        if engine is not None:
            try:
                return await (engine.check_update() if check_updates else engine.get_status())
            except Exception:
                logger.exception("无法读取引擎状态：%s", kind)
                status_text = "无法读取引擎状态，请检查引擎配置"
        return EngineStatus(
            name=self.display_name(kind),
            display_name=self.display_name(kind),
            role=_ENGINE_ROLES[kind],
            installed=False,
            status_text=status_text,
        )


class HttpTreeEngine(BaseEngine):
    """用 httpx 下载普通 HTTP URL 或由 URL 和相对路径组成的文件树。"""

    name = EngineType.HTTP_TREE.value
    engine_type = EngineType.HTTP_TREE

    async def is_available(self) -> bool:
        """内置 HTTP 引擎随 Sidecar 一起提供。"""
        return True

    async def get_status(self) -> EngineStatus:
        """返回无需外部二进制的内置引擎状态。"""
        return EngineStatus(
            name=self.name,
            display_name=_ENGINE_NAMES[self.engine_type],
            role=_ENGINE_ROLES[self.engine_type],
            installed=True,
            status_text="内置引擎可用",
        )

    async def pause(self, task_id: str) -> None:
        """下载协程通过暂停信号和取消完成清理。"""

    async def cancel(self, task_id: str) -> None:
        """下载协程通过取消信号和取消完成清理。"""

    def _targets(
        self, output: Path, payload: dict[str, Any], title: str
    ) -> list[tuple[Path, str, int | None]]:
        """验证文件树路径、URL 和声明大小，再生成可落盘的目标。"""
        files = payload.get("files", payload.get("file_tree"))
        if files is None:
            files = [{"url": payload.get("url"), "size_bytes": payload.get("size_bytes")}]
        if not isinstance(files, list) or not files:
            raise EngineError("缺少可下载的 HTTP 文件")

        targets = []
        seen: set[PureWindowsPath] = set()
        for file in files:
            if not isinstance(file, dict) or not isinstance(file.get("url"), str):
                raise EngineError("下载文件缺少 HTTP URL")
            expected = file.get("size_bytes")
            if expected is not None and (type(expected) is not int or expected < 0):
                raise EngineError("文件树包含无效的文件大小")
            url = file["url"]
            try:
                parsed = urlsplit(url)
                if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                    raise ValueError
                relative = file.get("path")
                if relative is None:
                    relative = sanitize_filename(unquote(parsed.path.rsplit("/", 1)[-1]) or title)
                if not isinstance(relative, str):
                    raise ValueError
                path = PureWindowsPath(relative)
                if path.anchor or not path.parts or any(not part.rstrip(" .") for part in path.parts):
                    raise ValueError
                parts = [sanitize_filename(part) for part in path.parts]
                key = PureWindowsPath(*parts)
                if key in seen:
                    raise ValueError
                seen.add(key)
                targets.append((safe_join(output, *parts), url, expected))
            except ValueError as exc:
                raise EngineError("文件树包含无效路径、重复文件名或无效的 HTTP URL") from exc
        return targets

    async def download(
        self,
        task: DownloadTask,
        payload: dict[str, Any],
        options: dict[str, Any],
        settings: AppSettings,
        on_progress: ProgressCallback,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
    ) -> Path:
        """流式保存 HTTP 文件，恢复时保留已经写完的文件。"""
        output = safe_join(Path(settings.download_dir), f"{sanitize_filename(task.title)[:100]}-{task.id}")
        targets = self._targets(output, payload, task.title)
        downloaded = transferred = 0
        started = monotonic()

        async def report(done: int, total: int | None = None) -> None:
            """向调度器报告当前批次的字节数和文件数。"""
            progress = downloaded * 100 / total if total else done * 100 / len(targets)
            await on_progress(ProgressUpdate(
                progress=min(progress, 100),
                speed_bps=transferred / max(monotonic() - started, 0.001),
                downloaded_bytes=downloaded,
                total_bytes=total,
                files_done=done,
                files_total=len(targets),
            ))

        try:
            async with build_http_client(settings) as client:
                for index, (target, url, expected) in enumerate(targets):
                    if cancel_event.is_set() or pause_event.is_set():
                        raise asyncio.CancelledError
                    if target.is_file():
                        size = target.stat().st_size
                        if expected in (None, size):
                            downloaded += size
                            await report(index + 1)
                            continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    temp = safe_join(target.parent, f"{target.name}.{task.id}.part")
                    try:
                        async with client.stream("GET", url) as response:
                            validate_download_response(response, target, url)
                            response.raise_for_status()
                            total = expected if len(targets) == 1 else None
                            length = response.headers.get("content-length", "")
                            if len(targets) == 1 and total is None and length.isascii() and length.isdecimal():
                                total = int(length)
                            written = 0
                            with temp.open("wb") as dest:
                                async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                                    if cancel_event.is_set() or pause_event.is_set():
                                        raise asyncio.CancelledError
                                    written += len(chunk)
                                    if expected is not None and written > expected:
                                        raise EngineError("下载源返回的数据超出声明的文件大小")
                                    dest.write(chunk)
                                    downloaded += len(chunk)
                                    transferred += len(chunk)
                                    await report(index, total)
                            if expected is not None and written != expected:
                                raise EngineError("文件接收不完整，可以重试下载")
                        temp.replace(target)
                    finally:
                        temp.unlink(missing_ok=True)
                    await report(index + 1, total)
        except httpx.HTTPStatusError as exc:
            raise EngineError(f"HTTP 下载失败（{exc.response.status_code}），请检查链接、访问权限或代理设置") from exc
        except httpx.RequestError as exc:
            raise EngineError("HTTP 下载连接失败，请检查网络或代理设置后重试") from exc

        await report(len(targets), downloaded)
        return targets[0][0] if len(targets) == 1 else output
