"""探测、安装与注册下载引擎。"""

import asyncio
import ctypes
import hashlib
import os
import platform
import re
import shutil
import signal
import subprocess
import tempfile
import zipfile
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager, suppress
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, TypeVar
from urllib.parse import unquote, urlsplit

import httpx

from app.config import Settings, safe_join, sanitize_filename
from app.core.models import AppSettings, DownloadTask, EngineStatus
from app.engines.base import BaseEngine, EngineError, EngineRegistry, ProgressCallback, ProgressUpdate
from app.providers import build_http_client

_ENGINES = {
    "aria2c": ("BT / Magnet / HTTP 下载", "aria2/aria2"),
    "yt-dlp": ("流媒体下载", "yt-dlp/yt-dlp"),
    "BBDown": ("B 站视频下载", "nilaoda/BBDown"),
    "ffmpeg": ("媒体转码与封装", None),
    "qBittorrent": ("BT / Magnet 下载", "qbittorrent/qBittorrent"),
    "slskd": ("Soulseek 音频下载", "slskd/slskd"),
}
_ALIASES = {"aria2": "aria2c", "ytdlp": "yt-dlp", "qbit": "qBittorrent"}
_VERSION = re.compile(r"\d+(?:\.\d+){1,3}")
_SPEED = re.compile(r"(\d+(?:\.\d+)?)\s*([kmgt]i?b|b)(?:/s|ps)", re.I)
_CREATE_FLAGS = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
_T = TypeVar("_T")


def task_directory(task: DownloadTask, settings: AppSettings) -> Path:
    """生成和校验按任务隔离的下载目录。"""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", task.id):
        raise EngineError("下载任务编号无效")
    root = Path(settings.download_dir).resolve()
    name = f"{sanitize_filename(task.title)[:100]}-{task.id}"
    try:
        path = safe_join(root, name)
        if path != root / name:
            raise ValueError("任务目录被重定向")
        return path
    except ValueError as exc:
        raise EngineError("任务目录超出下载目录，请检查下载位置") from exc


def result_path(root: Path, value: str) -> Path:
    """校验外部服务报告的结果路径位于任务目录中。"""
    path = Path(value)
    if ".." in PureWindowsPath(value).parts:
        raise EngineError("引擎返回了无效的下载路径")
    resolved = path.resolve() if path.is_absolute() else root.joinpath(path).resolve()
    if not resolved.is_relative_to(root):
        raise EngineError("引擎结果路径超出下载目录，请检查引擎保存位置")
    return resolved


def download_url(payload: dict[str, Any], *fields: str, magnet: bool = False) -> str:
    """从任务参数中提取受支持的下载 URL。"""
    value = next((payload[field] for field in fields if payload.get(field)), None)
    if isinstance(value, str) and value.strip() == value and not re.search(r"[\x00-\x20\x7f]", value):
        try:
            url = urlsplit(value)
            if url.scheme in {"http", "https"} and url.hostname:
                return value
            if magnet and url.scheme == "magnet" and url.query:
                return value
        except ValueError:
            pass
    raise EngineError("下载任务缺少有效的 URL")


def parse_speed(line: str) -> float | None:
    """将命令行显示的每秒速率统一为字节数。"""
    match = _SPEED.search(line)
    if match is None:
        return None
    number, unit = match.groups()
    unit = unit.lower()
    exponent = "bkmgt".index(unit[0])
    return float(number) * (1024 if "i" in unit else 1000) ** exponent


async def finish(awaitable: Awaitable[_T]) -> _T:
    """等待提交或清理操作结束，即使调用方同时被取消。"""
    worker = asyncio.ensure_future(awaitable)
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        await asyncio.gather(worker, return_exceptions=True)
        raise


async def interruptible(
    coroutine: Coroutine[Any, Any, _T], cancel_event: asyncio.Event, pause_event: asyncio.Event,
) -> _T:
    """收到暂停或取消信号时停止协程并等待其完成清理。"""
    worker = asyncio.create_task(coroutine)
    watchers = [asyncio.create_task(event.wait()) for event in (cancel_event, pause_event)]
    try:
        await asyncio.wait([worker, *watchers], return_when=asyncio.FIRST_COMPLETED)
        if not cancel_event.is_set() and not pause_event.is_set():
            return worker.result()
        raise asyncio.CancelledError
    finally:
        for pending in (worker, *watchers):
            if not pending.done():
                pending.cancel()
        await finish(asyncio.gather(worker, *watchers, return_exceptions=True))


class _JobLimits(ctypes.Structure):
    """Windows 作业对象的基本资源限制布局。"""

    _fields_ = [
        ("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
        ("flags", wintypes.DWORD), ("minimum_working_set", ctypes.c_size_t),
        ("maximum_working_set", ctypes.c_size_t), ("active_process_limit", wintypes.DWORD),
        ("affinity", ctypes.c_size_t), ("priority_class", wintypes.DWORD),
        ("scheduling_class", wintypes.DWORD),
    ]


class _JobExtendedLimits(ctypes.Structure):
    """Windows 作业对象的扩展资源限制布局。"""

    _fields_ = [
        ("basic", _JobLimits), ("io_counters", ctypes.c_ulonglong * 6),
        ("memory_limits", ctypes.c_size_t * 4),
    ]


def _windows_job(pid: int) -> Callable[[], None] | None:
    """把下载器加入关闭即终止的 Windows 作业，覆盖其 FFmpeg 等子进程。"""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        return None
    limits = _JobExtendedLimits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    process_handle = kernel.OpenProcess(0x0101, False, pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
    try:
        if (
            process_handle
            and kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            and kernel.AssignProcessToJobObject(job, process_handle)
        ):
            return lambda: kernel.CloseHandle(job)
        kernel.CloseHandle(job)
        return None
    finally:
        if process_handle:
            kernel.CloseHandle(process_handle)


async def _stop_process(process: asyncio.subprocess.Process, kill_job: Callable[[], None] | None) -> None:
    """终止下载器进程树并限时回收输出管道。"""
    if kill_job is not None:
        kill_job()
    elif os.name != "nt":
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    elif process.returncode is None:
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
        with suppress(OSError, TimeoutError):
            killer = await asyncio.create_subprocess_exec(
                str(taskkill), "/PID", str(process.pid), "/T", "/F",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, **_CREATE_FLAGS,
            )
            try:
                await asyncio.wait_for(killer.wait(), 3)
            finally:
                if killer.returncode is None:
                    with suppress(ProcessLookupError):
                        killer.kill()
                    await killer.wait()
    if process.returncode is None:
        with suppress(ProcessLookupError):
            process.kill()
    try:
        await asyncio.wait_for(process.communicate(), 3)
    except TimeoutError:
        process._transport.close()
        await process.wait()


@asynccontextmanager
async def process_scope(args: list[str], *, cwd: Path | None = None):
    """执行参数列表，并在启动竞争、超时或取消时回收进程。"""
    async def start() -> tuple[asyncio.subprocess.Process, Callable[[], None] | None]:
        """启动后立即登记 Windows 作业。"""
        child = await asyncio.create_subprocess_exec(
            *args, cwd=cwd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, **_CREATE_FLAGS,
        )
        return child, _windows_job(child.pid) if os.name == "nt" else None

    launch = asyncio.create_task(start())
    process = None
    kill_job = None
    try:
        process, kill_job = await asyncio.shield(launch)
        yield process
    finally:
        if process is None:
            results = await asyncio.gather(launch, return_exceptions=True)
            if isinstance(results[0], tuple):
                process, kill_job = results[0]
        if process is not None:
            if process.returncode is None or (process.stdout is not None and not process.stdout.at_eof()):
                await finish(_stop_process(process, kill_job))
            elif kill_job is not None:
                kill_job()


async def run_cli(
    args: list[str], output: Path, name: str, consume: Callable[[str], Awaitable[None]],
) -> None:
    """逐行读取下载器输出，同时处理用回车刷新的一行进度。"""
    try:
        output.mkdir(parents=True, exist_ok=True)
        async with process_scope(args, cwd=output) as process:
            assert process.stdout is not None
            tail = b""
            while data := await process.stdout.read(8192):
                *lines, tail = re.split(rb"[\r\n]", tail + data)
                for line in lines:
                    if line:
                        await consume(line.decode("utf-8", errors="replace"))
                tail = tail[-65536:]
            if tail:
                await consume(tail.decode("utf-8", errors="replace"))
            code = await process.wait()
    except OSError as exc:
        raise EngineError(f"运行 {name} 失败，请检查核心引擎池和下载目录") from exc
    if code != 0:
        raise EngineError(f"{name} 下载失败（退出码 {code}），请检查链接、网络或登录设置")


@dataclass(frozen=True)
class _Release:
    """已确认来自指定 GitHub 仓库的发布信息。"""

    version: str
    url: str | None = None
    size: int = 0
    digest: str = ""


class EngineManager:
    """扫描外部下载工具并在应用的引擎目录内安装已校验的版本。"""

    def __init__(
        self, bin_dir: Path | None = None, *,
        settings_loader: Callable[[], Awaitable[AppSettings]] | None = None,
    ) -> None:
        """使用 Sidecar 的引擎目录和可选的实时应用设置。"""
        self.bin_dir = Path(bin_dir if bin_dir is not None else Settings().bin_dir).absolute()
        self._settings_loader = settings_loader
        self._update_lock = asyncio.Lock()

    async def settings(self) -> AppSettings:
        """为注册表的无参数方法读取应用设置。"""
        return await self._settings_loader() if self._settings_loader else AppSettings()

    def find_binary(self, name: str) -> Path | None:
        """先查找引擎目录中的可执行文件，再查询系统 PATH。"""
        filenames = (f"{name}.exe", name) if os.name == "nt" else (name, f"{name}.exe")
        for filename in filenames:
            candidate = self.bin_dir / filename
            if candidate.is_file() and candidate.resolve().is_relative_to(self.bin_dir.resolve()):
                if os.name == "nt" or os.access(candidate, os.X_OK):
                    return candidate
        found = shutil.which(name)
        if found and Path(found).suffix.lower() not in {".bat", ".cmd", ".ps1"}:
            return Path(found).absolute()
        return None

    @staticmethod
    async def _version(name: str, binary: Path) -> str | None:
        """短时执行版本命令并从首行提取版本。"""
        args = [str(binary), "-version" if name == "ffmpeg" else "--version"]
        try:
            async with asyncio.timeout(3), process_scope(args) as process:
                output, _ = await process.communicate()
        except (OSError, TimeoutError):
            return None
        if process.returncode == 0 and output.strip():
            line = output.decode("utf-8", errors="replace").strip().splitlines()[0]
            if name == "ffmpeg" and line.startswith("ffmpeg version "):
                return line.split()[2]
            version = _VERSION.search(line)
            return version[0] if version else None
        return None

    @staticmethod
    def _asset_pattern(name: str) -> str | None:
        """匹配当前 Windows 架构对应的官方安装包。"""
        if os.name != "nt":
            return None
        arch = platform.machine().casefold()
        x64 = arch in {"amd64", "x86_64"}
        arm64 = arch in {"arm64", "aarch64"}
        if name == "yt-dlp":
            return r"yt-dlp\.exe" if x64 else r"yt-dlp_arm64\.exe" if arm64 else r"yt-dlp_x86\.exe"
        if name == "aria2c" and x64:
            return r"aria2-[\d.]+-win-64bit-build\d+\.zip"
        if name == "BBDown" and (x64 or arm64):
            return rf"BBDown_[\d.]+_\d+_win-{'x64' if x64 else 'arm64'}\.zip"
        return None

    async def binary_status(self, name: str) -> EngineStatus:
        """返回一个外部工具的安装位置和版本。"""
        binary = self.find_binary(name)
        version = await self._version(name, binary) if binary else None
        return EngineStatus(
            name=name, display_name=name, role=_ENGINES[name][0], installed=binary is not None,
            path=str(binary) if binary else None, version=version, hot_updatable=self._asset_pattern(name) is not None,
            status_text="已安装" if binary else f"未安装，请将 {name} 放入核心引擎目录或添加到系统 PATH",
        )

    async def list_statuses(self, settings: AppSettings) -> list[EngineStatus]:
        """并行探测六个外部工具，并以服务连接补充三个 RPC 引擎状态。"""
        from app.engines.aria2_engine import Aria2Engine
        from app.engines.qbit_engine import QbitEngine
        from app.engines.slskd_engine import SlskdEngine

        remote = [engine(self).status_for(settings) for engine in (Aria2Engine, QbitEngine, SlskdEngine)]
        statuses = await asyncio.gather(
            *remote, *(self.binary_status(name) for name in ("yt-dlp", "BBDown", "ffmpeg")),
        )
        by_name = {item.name: item for item in statuses}
        return [by_name[name] for name in _ENGINES]

    async def _release(self, name: str, settings: AppSettings) -> _Release | None:
        """校验发布标签、资产来源、文件大小和 SHA-256 元数据。"""
        repo = _ENGINES[name][1]
        if repo is None:
            return None
        async with asyncio.timeout(6), build_http_client(settings, timeout=5) as client:
            response = await client.get(f"https://api.github.com/repos/{repo}/releases/latest")
            response.raise_for_status()
            data = response.json()
        tag = data["tag_name"]
        version = _VERSION.fullmatch(tag.removeprefix("release-").removeprefix("v"))
        if version is None or data.get("draft") or data.get("prerelease"):
            raise ValueError("无效的发布版本")
        pattern = self._asset_pattern(name)
        for asset in data.get("assets", []) if pattern else []:
            filename = asset["name"]
            if not re.fullmatch(pattern, filename, re.I):
                continue
            url = asset["browser_download_url"]
            parsed = urlsplit(url)
            size = asset["size"]
            digest = asset.get("digest") or ""
            if (
                parsed.scheme == "https" and parsed.netloc == "github.com"
                and unquote(parsed.path) == f"/{repo}/releases/download/{tag}/{filename}"
                and not parsed.query and not parsed.fragment
                and type(size) is int and 0 < size <= 256 * 1024**2
                and re.fullmatch(r"sha256:[a-f0-9]{64}", digest)
            ):
                return _Release(version[0], url, size, digest[7:])
        return _Release(version[0])

    @staticmethod
    def _with_release(status: EngineStatus, release: _Release | None) -> EngineStatus:
        """将可确认的最新版本和更新状态填入引擎条目。"""
        if release is None:
            return status
        reported = _VERSION.search(status.version or "")
        current = tuple(map(int, reported[0].split("."))) if reported else ()
        latest = tuple(map(int, release.version.split(".")))
        return status.model_copy(update={
            "latest_version": release.version,
            "update_available": bool(current and latest > current),
            "hot_updatable": release.url is not None,
        })

    async def check_status(self, status: EngineStatus, settings: AppSettings) -> EngineStatus:
        """查询单个引擎更新并将查询失败转换为状态文案。"""
        try:
            return self._with_release(status, await self._release(status.name, settings))
        except (httpx.HTTPError, TimeoutError, KeyError, ValueError, TypeError, AttributeError):
            return status.model_copy(update={"status_text": f"{status.status_text}，暂时无法检查更新"})

    async def check_updates(self, settings: AppSettings) -> tuple[list[EngineStatus], str]:
        """并行检查引擎更新，保留无法查询的本机条目。"""
        statuses = await self.list_statuses(settings)
        checked = list(await asyncio.gather(*(self.check_status(item, settings) for item in statuses)))
        failures = sum(item.status_text.endswith("暂时无法检查更新") for item in checked)
        message = f"更新检查完成，{failures} 个引擎暂时无法查询版本" if failures else "引擎更新检查完成"
        return checked, message

    async def _install(self, name: str, release: _Release, settings: AppSettings) -> None:
        """校验安装包后只提取指定程序，并原子替换引擎目录中的可执行文件。"""
        target = safe_join(self.bin_dir, f"{name}.exe")
        if target != self.bin_dir.resolve() / f"{name}.exe":
            raise ValueError("引擎路径无效")
        self.bin_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.bin_dir, prefix=".update-") as temporary:
            archive = Path(temporary) / "release"
            digest = hashlib.sha256()
            size = 0
            async with asyncio.timeout(90), build_http_client(settings, timeout=10) as client:
                async with client.stream("GET", release.url, headers={"Accept-Encoding": "identity"}) as response:
                    response.raise_for_status()
                    if response.url.scheme != "https":
                        raise ValueError("安装包需要使用 HTTPS")
                    with archive.open("wb") as destination:
                        async for chunk in response.aiter_bytes(chunk_size=256 * 1024):
                            size += len(chunk)
                            if size > release.size:
                                raise ValueError("安装包大小无效")
                            digest.update(chunk)
                            destination.write(chunk)
            if size != release.size or digest.hexdigest() != release.digest:
                raise ValueError("安装包校验失败")
            executable = archive
            if urlsplit(release.url).path.endswith(".zip"):
                executable = Path(temporary) / target.name
                with zipfile.ZipFile(archive) as package:
                    members = [item for item in package.infolist() if PureWindowsPath(item.filename).name == target.name]
                    if len(members) != 1 or not 0 < members[0].file_size <= 256 * 1024**2:
                        raise ValueError("安装包内缺少可执行文件")
                    safe_join(Path(temporary), members[0].filename)
                    with package.open(members[0]) as source, executable.open("wb") as destination:
                        shutil.copyfileobj(source, destination, length=256 * 1024)
            with executable.open("rb") as source:
                if source.read(2) != b"MZ":
                    raise ValueError("安装包内的程序格式无效")
            executable.replace(target)

    async def update_engine(self, name: str, settings: AppSettings) -> tuple[bool, EngineStatus, str]:
        """安装可验证的更新，或返回手动安装位置与失败原因。"""
        name = _ALIASES.get(name.casefold(), name)
        name = next((item for item in _ENGINES if item.casefold() == name.casefold()), name)
        if name not in _ENGINES:
            raise EngineError("下载引擎不存在")
        async with self._update_lock:
            status = await self.binary_status(name)
            guide = f"请将官方版本放入核心引擎目录 {self.bin_dir}"
            try:
                release = await self._release(name, settings)
                status = self._with_release(status, release)
                if release is None or release.url is None:
                    return False, status, f"此引擎暂无可验证的自动安装包。{guide}"
                if status.version and not status.update_available:
                    return True, status, "引擎已是最新版本"
                await self._install(name, release, settings)
            except (httpx.HTTPError, TimeoutError, KeyError, ValueError, TypeError, AttributeError, OSError, zipfile.BadZipFile):
                return False, status, f"安装或更新失败，请检查网络、目录权限及引擎是否正在运行。{guide}"
            return True, self._with_release(await self.binary_status(name), release), "下载引擎已更新"


class ManagedEngine(BaseEngine):
    """复用引擎状态查询与任务停止信号。"""

    def __init__(self, manager: EngineManager | None = None) -> None:
        """保留共享的引擎池与当前执行的信号。"""
        self.manager = manager if manager is not None else EngineManager()
        self._active: dict[str, tuple[asyncio.Event, asyncio.Event]] = {}

    async def status_for(self, settings: AppSettings) -> EngineStatus:
        """查询当前引擎的安装状态。"""
        return await self.manager.binary_status(self.name)

    async def is_available(self) -> bool:
        """查询当前引擎是否具备下载条件。"""
        return self.manager.find_binary(self.name) is not None

    async def get_status(self) -> EngineStatus:
        """使用最新应用设置查询引擎。"""
        return await self.status_for(await self.manager.settings())

    async def check_update(self) -> EngineStatus:
        """查询软件来源的最新版本。"""
        settings = await self.manager.settings()
        return await self.manager.check_status(await self.status_for(settings), settings)

    async def update(self) -> EngineStatus:
        """执行引擎更新并向调用方报告结果。"""
        ok, status, message = await self.manager.update_engine(self.name, await self.manager.settings())
        if not ok:
            raise EngineError(message)
        return status

    async def pause(self, task_id: str) -> None:
        """通知当前执行结束并保留续传数据。"""
        if signals := self._active.get(task_id):
            signals[1].set()

    async def cancel(self, task_id: str) -> None:
        """通知当前执行取消。"""
        if signals := self._active.get(task_id):
            signals[0].set()

    async def _run(
        self, task_id: str, cancel: asyncio.Event, pause: asyncio.Event,
        execute: Callable[[], Coroutine[Any, Any, Path]],
    ) -> Path:
        """登记本次执行并在退出时释放停止信号。"""
        if cancel.is_set() or pause.is_set():
            raise asyncio.CancelledError
        if task_id in self._active:
            raise EngineError("下载任务正在执行")
        self._active[task_id] = cancel, pause
        try:
            return await interruptible(execute(), cancel, pause)
        finally:
            del self._active[task_id]

    def require_binary(self) -> Path:
        """获取可执行文件，或提示安装位置。"""
        binary = self.manager.find_binary(self.name)
        if binary is None:
            raise EngineError(f"未找到 {self.name}，请在「设置 → 核心引擎池」安装或配置")
        return binary


def register_default_engines(registry: EngineRegistry, manager: EngineManager) -> None:
    """注册六种任务引擎，并用增强版本替换原有的内置 HTTP 引擎。"""
    from app.engines.aria2_engine import Aria2Engine
    from app.engines.bbdown_engine import BBDownEngine
    from app.engines.http_tree_engine import HttpTreeEngine
    from app.engines.qbit_engine import QbitEngine
    from app.engines.slskd_engine import SlskdEngine
    from app.engines.ytdlp_engine import YtDlpEngine

    registry.register(HttpTreeEngine())
    for engine in (Aria2Engine, QbitEngine, YtDlpEngine, BBDownEngine, SlskdEngine):
        registry.register(engine(manager))
