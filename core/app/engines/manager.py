"""探测、安装与注册下载引擎。"""

import asyncio
import ctypes
import hashlib
import os
import platform
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import zipfile
import zlib
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager, suppress
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, TypeVar
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from app.config import Settings, safe_join, sanitize_filename, validate_qbit_path
from app.core import proxy
from app.core.models import CREDENTIAL_URL_FIELDS, SENSITIVE_SETTING_FIELDS, AppSettings, DownloadTask, EngineStatus, EngineType
from app.db import Database
from app.engines.base import BaseEngine, EngineError, EngineRegistry, ProgressCallback, ProgressUpdate
from app.providers import build_http_client

_ENGINES = {
    "aria2c": ("BT / Magnet / HTTP 下载", "aria2/aria2"),
    "yt-dlp": ("流媒体下载", "yt-dlp/yt-dlp"),
    "BBDown": ("B 站视频下载", "nilaoda/BBDown"),
    "ffmpeg": ("媒体转码与封装", "GyanD/codexffmpeg"),
    "qBittorrent": ("BT / Magnet 下载", "qbittorrent/qBittorrent"),
    "slskd": ("Soulseek 音频下载", "slskd/slskd"),
}
_CORE_ENGINES = ("aria2c", "yt-dlp", "BBDown", "ffmpeg")
_ALIASES = {"aria2": "aria2c", "ytdlp": "yt-dlp", "qbit": "qBittorrent"}
_BT_ENGINES = {"aria2c": EngineType.ARIA2, "qBittorrent": EngineType.QBIT}
_ENGINE_URL_FIELDS = {"aria2_rpc_url", "qbit_url", "slskd_url"}
_ENGINE_SETTINGS_FIELDS = _ENGINE_URL_FIELDS | {
    "aria2_rpc_secret", "qbit_username", "qbit_password", "qbit_path", "slskd_api_key", "bilibili_cookie", "bt_engine",
}
_VERSION = re.compile(r"\d+(?:\.\d+){1,3}")
_FFMPEG_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ASSET_MAX_BYTES = 256 * 1024**2
_CHECKSUM_MAX_BYTES = 1024**2
_GITHUB_ASSET_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
_SPEED = re.compile(r"(\d+(?:\.\d+)?)\s*([kmgt]i?b|b)(?:/s|ps)", re.I)
_CREATE_FLAGS = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
_SECRET_URL_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^\s/@]+):([^\s/@]+)@")
_JS_RUNTIMES = (("deno", "deno"), ("node", "node"), ("bun", "bun"), ("qjs", "quickjs"))
_FILE_ATTR_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
_T = TypeVar("_T")


def _has_reparse_point(path: Path) -> bool:
    """检查路径自身或任意父目录是否为 Windows 重解析点/联接点/符号链接。"""
    if os.name != "nt":
        return False
    current = path
    while True:
        try:
            if os.path.islink(current) or (hasattr(os.path, "isjunction") and os.path.isjunction(current)):
                return True
            st = os.lstat(current)
            if getattr(st, "st_file_attributes", 0) & _FILE_ATTR_REPARSE_POINT:
                return True
        except OSError:
            return True
        parent = current.parent
        if parent == current:
            break
        current = parent
    return False


def _sanitize_windows_dir(entry: str) -> str | None:
    """校验 Windows PATH 目录条目，将安全的联接点解析为物理路径，剔除不受信任或不可遍历的目录。"""
    cleaned = entry.strip().strip('"')
    if not cleaned or "\x00" in cleaned:
        return None
    try:
        candidate = Path(cleaned)
        if _has_reparse_point(candidate):
            resolved = Path(os.path.realpath(cleaned, strict=True))
            if str(resolved).startswith("\\\\") or _has_reparse_point(resolved):
                return None
            target = str(resolved)
        else:
            target = cleaned
        st = os.stat(target)
        if not stat.S_ISDIR(st.st_mode):
            return None
        with os.scandir(target) as it:
            next(it, None)
        return target
    except OSError:
        return None


def sanitize_path_env(raw_path: str | None = None) -> str:
    """清洗 PATH 环境变量，剔除或解析 Windows 装入点/失效目录，避免 yt-dlp 触发 WinError 448。"""
    if raw_path is None:
        raw_path = os.environ.get("PATH") or os.environ.get("Path") or ""
    cleaned: list[str] = []
    seen: set[str] = set()
    for part in raw_path.split(os.pathsep):
        item = _sanitize_windows_dir(part) if os.name == "nt" else part.strip()
        if not item:
            continue
        key = item.casefold() if os.name == "nt" else item
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(item)
    return os.pathsep.join(cleaned)


def sanitized_subprocess_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """为下载子进程构建剥离不受信任 PATH 装入点的安全环境变量。"""
    merged = dict(os.environ if env is None else env)
    if os.name != "nt":
        return merged
    path_keys = [key for key in merged if key.upper() == "PATH"]
    raw_values = [merged.pop(key) for key in path_keys if merged.get(key)]
    merged["PATH"] = sanitize_path_env(os.pathsep.join(raw_values))
    return merged


def _which_with_clean_path(which_fn: Callable[..., str | None], name: str) -> str | None:
    """使用清洗后的安全 PATH 执行 lookup，同时兼容单参测试替身。"""
    try:
        if os.name == "nt":
            try:
                return which_fn(name, path=sanitize_path_env())
            except TypeError:
                return which_fn(name)
        return which_fn(name)
    except OSError:
        return None


def sanitize_cli_error(line: str) -> str:
    """清除控制字符并对含凭据的代理/服务地址进行密码掩码，截断过长文本。"""
    cleaned = re.sub(r"[\x00-\x1f\x7f]", " ", line).strip()
    cleaned = _SECRET_URL_RE.sub(lambda match: f"{match[1]}{match[2]}:***@", cleaned)
    return " ".join(cleaned.split())[:180]


def js_runtime_args(find_binary: Callable[[str], Path | None]) -> list[str]:
    """探测本机可用的 JS 运行时，供 yt-dlp 求解站点播放器挑战脚本。"""
    args: list[str] = []
    for binary_name, runtime_name in _JS_RUNTIMES:
        if path := find_binary(binary_name):
            args += ["--js-runtimes", f"{runtime_name}:{path}"]
    if args:
        args += ["--remote-components", "ejs:github"]
    return args


def task_directory(task: DownloadTask, settings: AppSettings, *, legacy: bool = False) -> Path:
    """生成和校验按任务隔离的下载目录。"""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", task.id):
        raise EngineError("下载任务编号无效")
    root = Path(settings.download_dir).resolve()
    name = f"{sanitize_filename(task.title)[:100]}-{task.id}"
    try:
        path = safe_join(root, name)
        if path != root / name:
            raise ValueError("任务目录被重定向")
        if os.name == "nt" and task.engine == EngineType.ARIA2 and not legacy:
            compact = safe_join(root, task.id)
            if compact != root / task.id:
                raise ValueError("任务目录被重定向")
            # 旧目录已有数据或续传文件时继续使用它。仅有种子元数据的任务可以在短目录重试。
            if not path.exists() or (
                path.is_dir() and all(p.is_file() and p.suffix.lower() == ".torrent" for p in path.iterdir())
            ):
                return compact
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
async def process_scope(
    args: list[str],
    *,
    cwd: Path | None = None,
    separate_stderr: bool = False,
    env: dict[str, str] | None = None,
):
    """执行参数列表，并在启动竞争、超时或取消时回收进程；可选分离 stderr 以免污染 stdout。"""
    async def start() -> tuple[asyncio.subprocess.Process, Callable[[], None] | None]:
        """启动后立即登记 Windows 作业。"""
        child_env = sanitized_subprocess_env(env) if os.name == "nt" else env
        child = await asyncio.create_subprocess_exec(
            *args,
            cwd=cwd,
            env=child_env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE if separate_stderr else asyncio.subprocess.STDOUT,
            **_CREATE_FLAGS,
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
            if (
                process.returncode is None
                or (process.stdout is not None and not process.stdout.at_eof())
                or (process.stderr is not None and not process.stderr.at_eof())
            ):
                await finish(_stop_process(process, kill_job))
            elif kill_job is not None:
                kill_job()


async def run_cli(
    args: list[str],
    output: Path,
    name: str,
    consume: Callable[[str], Awaitable[None]],
    *,
    env: dict[str, str] | None = None,
) -> None:
    """逐行读取下载器输出，同时处理用回车刷新的一行进度；失败时附带脱敏错误摘要。"""
    recent_lines: list[str] = []

    async def handle_line(raw: bytes) -> None:
        line = raw.decode("utf-8", errors="replace")
        if line.strip():
            recent_lines.append(line)
            if len(recent_lines) > 40:
                del recent_lines[:-40]
        await consume(line)

    try:
        output.mkdir(parents=True, exist_ok=True)
        async with process_scope(args, cwd=output, env=env) as process:
            assert process.stdout is not None
            tail = b""
            while data := await process.stdout.read(8192):
                *lines, tail = re.split(rb"[\r\n]", tail + data)
                for line in lines:
                    if line:
                        await handle_line(line)
                tail = tail[-65536:]
            if tail:
                await handle_line(tail)
            code = await process.wait()
    except OSError as exc:
        raise EngineError(f"运行 {name} 失败，请检查核心引擎池和下载目录") from exc
    if name == "aria2c" and code == 16:
        raise EngineError("aria2c 无法写入文件（退出码 16），请选用较短且可写的下载目录后重试")
    if code != 0:
        summary = next(
            (sanitize_cli_error(line) for line in reversed(recent_lines) if re.search(r"\berror\b|\[error\]|异常|失败", line, re.I)),
            "",
        )
        if summary:
            raise EngineError(f"{name} 下载失败（退出码 {code}）：{summary}")
        raise EngineError(f"{name} 下载失败（退出码 {code}），请检查链接、网络或登录设置")


@dataclass(frozen=True)
class _Release:
    """已确认来自指定 GitHub 仓库的发布信息。"""

    version: str
    url: str | None = None
    size: int = 0
    digest: str = ""
    checksum_urls: tuple[str, ...] = ()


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
        self._batch_lock = asyncio.Lock()
        self.settings_write_lock = asyncio.Lock()

    async def settings(self) -> AppSettings:
        """为注册表的无参数方法读取应用设置。"""
        return await self._settings_loader() if self._settings_loader else AppSettings()

    @staticmethod
    def _is_valid_pe(path: Path) -> bool:
        """校验外部 PATH 自动发现的 Windows .exe 具备合法非 UNC 路径及完整 DOS/PE 文件头。"""
        try:
            resolved = path.resolve()
            if str(resolved).startswith("\\\\"):
                return False
            info = resolved.stat()
            if resolved.suffix.casefold() != ".exe" or not stat.S_ISREG(info.st_mode):
                return False
            if not 64 <= info.st_size <= _ASSET_MAX_BYTES:
                return False
            with resolved.open("rb") as file:
                dos_header = file.read(64)
                if len(dos_header) < 64 or dos_header[:2] != b"MZ":
                    return False
                pe_offset = int.from_bytes(dos_header[0x3C:0x40], "little")
                if not 64 <= pe_offset <= info.st_size - 4:
                    return False
                file.seek(pe_offset)
                return file.read(4) == b"PE\x00\x00"
        except OSError:
            return False

    def find_binary(self, name: str) -> Path | None:
        """先查找引擎目录中的可执行文件，再查询系统 PATH（对 qBittorrent 及外部 PATH 可执行文件强制 PE 校验）。"""
        filenames = (f"{name}.exe", name) if os.name == "nt" else (name, f"{name}.exe")
        for filename in filenames:
            candidate = self.bin_dir / filename
            if candidate.is_file() and candidate.resolve().is_relative_to(self.bin_dir.resolve()):
                if name == "qBittorrent":
                    try:
                        return validate_qbit_path(str(candidate), require_exists=True)
                    except (OSError, ValueError):
                        continue
                if os.name == "nt" or os.access(candidate, os.X_OK):
                    return candidate
        found = _which_with_clean_path(shutil.which, name)
        if found:
            path = Path(found).absolute()
            if path.exists():
                try:
                    resolved = path.resolve()
                except OSError:
                    return None
                if str(resolved).startswith("\\\\"):
                    return None
                if os.name == "nt" and _has_reparse_point(path):
                    if _has_reparse_point(resolved):
                        return None
                    path = resolved
            if name == "qBittorrent":
                try:
                    return validate_qbit_path(str(path), require_exists=True)
                except (OSError, ValueError):
                    return None
            if os.name == "nt":
                return path if self._is_valid_pe(path) else None
            if path.suffix.lower() not in {".bat", ".cmd", ".ps1"}:
                return path
        return None

    @staticmethod
    async def _version(name: str, binary: Path, *, timeout: float = 3) -> str | None:
        """短时执行版本命令并从首行提取版本。"""
        flag = "-version" if name == "ffmpeg" else "--help" if name == "BBDown" else "--version"
        args = [str(binary), flag]
        try:
            async with asyncio.timeout(timeout), process_scope(args) as process:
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
        if name == "ffmpeg" and x64:
            return rf"ffmpeg-(?:[\d.]+|{_FFMPEG_DATE.pattern})-essentials_build\.zip"
        if name == "slskd" and x64:
            return r"slskd-[\d.]+-win-x64\.zip"
        return None

    async def binary_status(self, name: str, *, probe_version: bool = True) -> EngineStatus:
        """返回一个外部工具的安装位置和版本（qBittorrent 版本由 WebUI 接口查询，不启动本地 GUI 进程）。"""
        binary = self.find_binary(name)
        version = await self._version(name, binary) if binary and probe_version and name != "qBittorrent" else None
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

        remote = [self._service_status(engine(self), settings) for engine in (Aria2Engine, QbitEngine, SlskdEngine)]
        statuses = await asyncio.gather(
            *remote, *(self.binary_status(name) for name in ("yt-dlp", "BBDown", "ffmpeg")),
        )
        by_name = {item.name: item for item in statuses}
        return [by_name[name] for name in _ENGINES]

    async def _release(self, name: str, settings: AppSettings) -> _Release | None:
        """确认发布版本、官方资产地址与大小，并收集可用的 SHA-256 信息。"""
        repo = _ENGINES[name][1]
        async with asyncio.timeout(6), build_http_client(settings, timeout=5) as client:
            response = await client.get(f"https://api.github.com/repos/{repo}/releases/latest")
            response.raise_for_status()
            data = response.json()
        tag = data["tag_name"]
        version = tag.removeprefix("release-").removeprefix("v")
        valid_version = _VERSION.fullmatch(version) or (name == "ffmpeg" and _FFMPEG_DATE.fullmatch(version))
        if not valid_version or data.get("draft") or data.get("prerelease"):
            raise ValueError("无效的发布版本")
        pattern = self._asset_pattern(name)
        if pattern is None:
            return _Release(version)

        official_assets = {}
        base = f"https://github.com/{repo}/releases/download/{tag}/"
        for asset in data.get("assets", []):
            filename = asset.get("name")
            url = asset.get("browser_download_url")
            size = asset.get("size")
            if (
                isinstance(filename, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", filename)
                and filename not in {".", ".."} and url == base + filename
                and type(size) is int and 0 < size <= _ASSET_MAX_BYTES
            ):
                official_assets[filename] = asset

        for filename, asset in official_assets.items():
            if not re.fullmatch(pattern, filename, re.I):
                continue
            digest = asset.get("digest")
            if isinstance(digest, str) and re.fullmatch(r"sha256:[a-f0-9]{64}", digest, re.I):
                return _Release(version, asset["browser_download_url"], asset["size"], digest[7:].lower())
            checksum_urls = tuple(
                official_assets[checksum_name]["browser_download_url"]
                for checksum_name in (f"{filename}.sha256", "SHA2-256SUMS")
                if checksum_name in official_assets and official_assets[checksum_name]["size"] <= _CHECKSUM_MAX_BYTES
            )
            return _Release(version, asset["browser_download_url"], asset["size"], checksum_urls=checksum_urls)
        return _Release(version)

    @staticmethod
    def _with_release(status: EngineStatus, release: _Release | None) -> EngineStatus:
        """将可确认的最新版本和更新状态填入引擎条目。"""
        if release is None:
            return status
        date_version = status.name == "ffmpeg" and _FFMPEG_DATE.fullmatch(release.version)
        pattern = _FFMPEG_DATE if date_version else _VERSION
        delimiter = "-" if date_version else "."
        reported = pattern.search(status.version or "")
        current = tuple(map(int, reported[0].split(delimiter))) if reported else ()
        latest = tuple(map(int, release.version.split(delimiter)))
        return status.model_copy(update={
            "latest_version": release.version,
            "update_available": bool(current and latest > current),
            "hot_updatable": release.url is not None,
        })

    async def check_status(self, status: EngineStatus, settings: AppSettings) -> EngineStatus:
        """查询单个引擎更新并将查询失败转换为状态文案。"""
        try:
            return self._with_release(status, await self._release(status.name, settings))
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, KeyError, ValueError, TypeError, AttributeError):
            return status.model_copy(update={"status_text": f"{status.status_text}，暂时无法检查更新"})

    async def check_updates(self, settings: AppSettings) -> tuple[list[EngineStatus], str]:
        """并行检查引擎更新，保留无法查询的本机条目。"""
        statuses = await self.list_statuses(settings)
        # 批量检查只更新应用目录内 FFmpeg 的发布状态，单独安装仍可拉取官方发布。
        candidates = [
            item for item in statuses
            if item.name != "ffmpeg" or (item.path and Path(item.path).is_relative_to(self.bin_dir))
        ]
        results = await asyncio.gather(*(self.check_status(item, settings) for item in candidates))
        by_name = {item.name: item for item in results}
        checked = [by_name.get(item.name, item) for item in statuses]
        failures = sum(item.status_text.endswith("暂时无法检查更新") for item in checked)
        message = f"更新检查完成，{failures} 个引擎暂时无法查询版本" if failures else "引擎更新检查完成"
        return checked, message

    @staticmethod
    @asynccontextmanager
    async def _asset_stream(client: httpx.AsyncClient, url: str):
        """从官方发布页下载，允许跳转到 GitHub 的 HTTPS 资产服务。"""
        headers = {"Accept-Encoding": "identity"}
        async with client.stream("GET", url, headers=headers, follow_redirects=False) as response:
            if response.next_request is None:
                response.raise_for_status()
                yield response
                return
            redirect = response.next_request.url
            if (
                redirect.scheme != "https" or redirect.host not in _GITHUB_ASSET_HOSTS
                or redirect.userinfo or redirect.port not in {None, 443}
            ):
                raise EngineError("安装包跳转地址不属于 GitHub 官方资产服务")
        async with client.stream("GET", redirect, headers=headers, follow_redirects=False) as response:
            response.raise_for_status()
            yield response

    async def _checksum(self, client: httpx.AsyncClient, release: _Release, filename: str) -> str:
        """优先使用发布摘要，其次从可读取的官方校验文件中查找目标文件。"""
        if release.digest:
            return release.digest
        for url in release.checksum_urls:
            content = bytearray()
            try:
                async with asyncio.timeout(6), self._asset_stream(client, url) as response:
                    async for chunk in response.aiter_bytes(chunk_size=16 * 1024):
                        content.extend(chunk)
                        if len(content) > _CHECKSUM_MAX_BYTES:
                            break
                if len(content) > _CHECKSUM_MAX_BYTES:
                    continue
            except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, EngineError):
                continue
            checksum = content.decode("utf-8-sig", errors="replace")
            if url.endswith(f"/{filename}.sha256") and re.fullmatch(r"[a-fA-F0-9]{64}", checksum.strip()):
                return checksum.strip().lower()
            for line in checksum.splitlines():
                match = re.fullmatch(r"([a-fA-F0-9]{64})\s+\*?(.+)", line.strip())
                if match and match[2].removeprefix("./") == filename:
                    return match[1].lower()
        return ""

    async def _install(self, name: str, release: _Release, settings: AppSettings) -> None:
        """校验安装包后只提取指定程序，并原子替换引擎目录中的可执行文件。"""
        if release.url is None:
            raise EngineError("缺少官方安装包地址")
        target = safe_join(self.bin_dir, f"{name}.exe")
        if target != self.bin_dir.resolve() / f"{name}.exe":
            raise EngineError("引擎路径无效")
        filename = urlsplit(release.url).path.rsplit("/", 1)[-1]
        is_zip = filename.lower().endswith(".zip")
        self.bin_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.bin_dir, prefix=".update-") as temporary:
            executable = Path(temporary) / target.name
            archive = Path(temporary) / "release.zip" if is_zip else executable
            digest = hashlib.sha256()
            size = 0
            async with asyncio.timeout(90), build_http_client(settings, timeout=10) as client:
                expected_digest = await self._checksum(client, release, filename)
                async with self._asset_stream(client, release.url) as response:
                    with archive.open("wb") as destination:
                        async for chunk in response.aiter_bytes(chunk_size=256 * 1024):
                            size += len(chunk)
                            if size > release.size:
                                raise EngineError("安装包大小与发布记录不符")
                            digest.update(chunk)
                            destination.write(chunk)
            if size != release.size:
                raise EngineError("安装包大小与发布记录不符")
            if expected_digest and digest.hexdigest() != expected_digest:
                raise EngineError("安装包 SHA-256 校验失败")
            if is_zip:
                with zipfile.ZipFile(archive) as package:
                    members = [
                        item for item in package.infolist()
                        if not item.is_dir() and PureWindowsPath(item.filename).name.casefold() == target.name.casefold()
                    ]
                    if len(members) != 1 or not 0 < members[0].file_size <= _ASSET_MAX_BYTES:
                        raise EngineError(f"安装包内缺少唯一有效的 {target.name}")
                    member = members[0]
                    try:
                        safe_join(Path(temporary), member.filename)
                    except ValueError as exc:
                        raise EngineError("安装包内的程序路径无效") from exc
                    with package.open(member) as source, executable.open("wb") as destination:
                        shutil.copyfileobj(source, destination, length=256 * 1024)
                    if name == "ffmpeg":
                        probe_members = [
                            item for item in package.infolist()
                            if not item.is_dir() and PureWindowsPath(item.filename).name.casefold() == "ffprobe.exe"
                        ]
                        if len(probe_members) == 1 and 0 < probe_members[0].file_size <= _ASSET_MAX_BYTES:
                            pm = probe_members[0]
                            staged_probe = Path(temporary) / "ffprobe.exe"
                            try:
                                safe_join(Path(temporary), pm.filename)
                                with package.open(pm) as src_p, staged_probe.open("wb") as dst_p:
                                    shutil.copyfileobj(src_p, dst_p, length=256 * 1024)
                                with staged_probe.open("rb") as chk_p:
                                    if chk_p.read(2) == b"MZ":
                                        staged_probe.replace(self.bin_dir.resolve() / "ffprobe.exe")
                            except (ValueError, OSError):
                                pass
            with executable.open("rb") as source:
                if source.read(2) != b"MZ":
                    raise EngineError("安装包内的程序缺少 Windows PE 文件头")
            if not await self._version(name, executable, timeout=15):
                raise EngineError(f"{name} 未通过版本命令检测")
            executable.replace(target)

    @staticmethod
    def _engine_name(name: str) -> str:
        """将支持的别名和大小写转换为引擎名称。"""
        name = _ALIASES.get(name.casefold(), name)
        for engine in _ENGINES:
            if engine.casefold() == name.casefold():
                return engine
        raise EngineError("下载引擎不存在")

    async def update_engine(self, name: str, settings: AppSettings) -> tuple[bool, EngineStatus, str]:
        """安装可验证的更新，或返回手动安装位置与失败原因。"""
        name = self._engine_name(name)
        async with self._update_lock:
            status = await self.binary_status(name)
            guide = f"请将官方版本放入核心引擎目录 {self.bin_dir}"
            try:
                release = await self._release(name, settings)
                status = self._with_release(status, release)
                if release is None or release.url is None:
                    return False, status, f"此引擎暂无可验证的自动安装包。{guide}"
                if status.installed and status.version and not status.update_available:
                    return True, status, "引擎已是最新版本"
                await self._install(name, release, settings)
            except EngineError as exc:
                return False, status, f"{exc}。{guide}"
            except (
                httpx.HTTPError, httpx.InvalidURL, TimeoutError, KeyError, ValueError, TypeError, AttributeError,
                OSError, zipfile.BadZipFile, zlib.error, RuntimeError,
            ):
                return False, status, f"安装或更新失败，请检查网络、目录权限及引擎是否正在运行。{guide}"
            message = "下载引擎已更新" if status.installed else "下载引擎已安装"
            return True, self._with_release(await self.binary_status(name), release), message

    async def install_all_core(
        self, settings: AppSettings,
    ) -> tuple[bool, list[str], dict[str, str], list[EngineStatus], str]:
        """依次安装缺失的本地基础引擎并汇总结果。"""
        installed = []
        failed = {}
        skipped = 0
        async with self._batch_lock:
            for name in _CORE_ENGINES:
                if self.find_binary(name) is not None:
                    skipped += 1
                    continue
                ok, _, message = await self.update_engine(name, settings)
                if ok:
                    installed.append(name)
                else:
                    failed[name] = message
            statuses = await self.list_statuses(settings)
        message = f"基础引擎安装结束，新增 {len(installed)} 个，已就绪 {skipped} 个，失败 {len(failed)} 个"
        return not failed, installed, failed, statuses, message

    async def configure_engine(
        self, name: str, settings_patch: dict[str, Any], set_as_default_bt: bool, test_connection: bool, db: Database,
    ) -> tuple[bool, bool, EngineStatus, AppSettings, str]:
        """校验并保存引擎设置，按需探测当前配置对应的服务或程序。"""
        name = self._engine_name(name)
        if settings_patch.keys() - _ENGINE_SETTINGS_FIELDS:
            raise ValueError("配置请求包含不支持的引擎设置字段")
        async with self.settings_write_lock:
            current = await db.get_settings()
            merged = current.model_dump()
            for key, value in settings_patch.items():
                if key in SENSITIVE_SETTING_FIELDS:
                    if value is None:
                        merged[key] = ""
                    elif isinstance(value, str) and value == "":
                        # 空串保留既有密钥，不覆盖已保存的凭证
                        continue
                    else:
                        merged[key] = value
                elif key in CREDENTIAL_URL_FIELDS:
                    if value is None:
                        merged[key] = ""
                    elif (
                        isinstance(value, str)
                        and proxy.has_credentials(getattr(current, key))
                        and value == proxy.mask_url(getattr(current, key))
                    ):
                        continue
                    else:
                        merged[key] = value
                elif key == "qbit_path":
                    if value is None:
                        merged[key] = ""
                    elif isinstance(value, str) and not value.strip():
                        continue
                    else:
                        try:
                            merged[key] = str(validate_qbit_path(str(value), require_exists=False))
                        except OSError as exc:
                            raise ValueError(f"qbit_path 无效：{exc}") from exc
                elif value is not None:
                    merged[key] = value
            for field_name in SENSITIVE_SETTING_FIELDS:
                merged[f"has_{field_name}"] = bool(merged.get(field_name))
            try:
                settings = AppSettings.model_validate(merged)
            except ValidationError as exc:
                field = exc.errors(include_input=False)[0]["loc"][0]
                raise ValueError(f"{field} 配置值无效") from exc
            for field in settings_patch.keys() & _ENGINE_URL_FIELDS:
                value = getattr(settings, field)
                if not value:
                    continue
                try:
                    url = httpx.URL(value)
                    if (
                        url.scheme not in {"http", "https"} or not url.host
                        or re.search(r"[\x00-\x20\x7f]", value)
                    ):
                        raise ValueError
                except (httpx.InvalidURL, ValueError) as exc:
                    raise ValueError(f"{field} 需要填写有效的 HTTP 或 HTTPS 地址") from exc
            if set_as_default_bt and name in _BT_ENGINES:
                settings.bt_engine = _BT_ENGINES[name]
            await db.save_settings(settings)

        if not test_connection:
            status = await self.binary_status(name, probe_version=False)
            return True, False, status, settings.redacted(), f"{name} 设置已保存，未运行连通性测试"
        status, connected, message = await self._test_connection(name, settings)
        if name == "BBDown" and "bilibili_cookie" in settings_patch:
            saved = "已保存" if settings.bilibili_cookie else "已清除"
            message = f"BBDown Cookie {saved}，{message}"
        elif not connected:
            message = f"设置已保存，{message}"
        return True, connected, status, settings.redacted(), message

    async def _test_connection(self, name: str, settings: AppSettings) -> tuple[EngineStatus, bool, str]:
        """读取服务连通性，或确认本地程序能执行版本命令。"""
        from app.engines.aria2_engine import Aria2Engine
        from app.engines.qbit_engine import QbitEngine
        from app.engines.slskd_engine import SlskdEngine

        services = {
            "aria2c": (Aria2Engine, "aria2 RPC 已连接", "aria2 RPC 连接成功"),
            "qBittorrent": (QbitEngine, "qBittorrent WebUI 已连接", "qBittorrent 连接成功"),
            "slskd": (SlskdEngine, "slskd API 已连接", "slskd 连接成功"),
        }
        if name in services:
            engine, online, success = services[name]
            status = await self._service_status(engine(self), settings)
            if status.status_text == online:
                return status, True, success
            if name == "aria2c" and status.version:
                return status, True, "aria2c 本地内核已就绪"
            if name == "aria2c" and status.installed:
                return status, False, "无法连接 aria2 RPC，本地 aria2c 也未通过版本命令检测"
            return status, False, status.status_text

        status = await self.binary_status(name)
        if status.version:
            return status, True, "检测到本地内核" if name == "BBDown" else f"{name} 本地内核已就绪"
        message = f"{name} 未通过版本命令检测" if status.installed else status.status_text
        return status, False, message

    async def _service_status(self, engine: "ManagedEngine", settings: AppSettings) -> EngineStatus:
        """探测已配置的服务，遇到格式无效的旧设置时保留本地安装状态。"""
        try:
            return await engine.status_for(settings)
        except (httpx.InvalidURL, UnicodeError):
            status = await self.binary_status(engine.name)
            status.status_text = f"{engine.name} 的服务地址或认证信息格式无效"
            return status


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


def register_default_engines(
    registry: EngineRegistry, manager: EngineManager, *, db: Database | None = None
) -> None:
    """注册六种任务引擎，并用增强版本替换原有的内置 HTTP 引擎。"""
    from app.engines.aria2_engine import Aria2Engine
    from app.engines.bbdown_engine import BBDownEngine
    from app.engines.ffmpeg_engine import FfmpegEngine
    from app.engines.http_tree_engine import HttpTreeEngine
    from app.engines.qbit_engine import QbitEngine
    from app.engines.slskd_engine import SlskdEngine
    from app.engines.ytdlp_engine import YtDlpEngine

    registry.register(HttpTreeEngine(db=db))
    for engine in (Aria2Engine, QbitEngine, YtDlpEngine, BBDownEngine, SlskdEngine, FfmpegEngine):
        registry.register(engine(manager))
