"""自动配置本地引擎，并处理 Windows 桌面交互。"""

import asyncio
import os
import secrets
import shutil
import stat
import subprocess
import tempfile
import webbrowser
from contextlib import nullcontext, suppress
from ipaddress import ip_address
from pathlib import Path, PureWindowsPath
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AnyHttpUrl, BaseModel, Field

from app.config import validate_qbit_path
from app.core import proxy
from app.core.models import AppSettings, EngineStatus, EngineType, MediaCategory
from app.db import Database
from app.engines.base import EngineError, EngineRegistry
from app.engines.manager import EngineManager, finish, process_scope

_WINDOWS = os.name == "nt"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
_PROXY_PORTS = (7897, 7890, 10809, 10808, 20171, 7891)
_MAX_EXE_BYTES = 256 * 1024**2
_FORBIDDEN_OPEN_SUFFIXES = frozenset({".exe", ".bat", ".cmd", ".ps1", ".lnk", ".vbs", ".msi"})
_ARIA_MISSING = "未找到 aria2c.exe，请一键下载基础引擎或导入本地程序"
_QBIT_MISSING = "未找到 qBittorrent，请选择 qbittorrent.exe 或前往官网下载"
_QBIT_ONLINE = "qBittorrent WebUI 已连接"
_SLSKD_MISSING = "未找到 slskd.exe，请先下载或选择本地程序"
_SLSKD_ONLINE = "slskd API 已连接"
_PICK_SCRIPT = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Windows.Forms
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
$owner.ShowInTaskbar = $false
$owner.StartPosition = 'CenterScreen'
$owner.Opacity = 0
$dialog = $null
try {
    if ($env:ED_PICK_MODE -eq 'directory') {
        $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
        $dialog.Description = $env:ED_PICK_TITLE
        if ($dialog.PSObject.Properties['UseDescriptionForTitle']) { $dialog.UseDescriptionForTitle = $true }
        if ($env:ED_PICK_INITIAL_DIR) { $dialog.SelectedPath = $env:ED_PICK_INITIAL_DIR }
        $resultProperty = 'SelectedPath'
    } else {
        $dialog = New-Object System.Windows.Forms.OpenFileDialog
        $dialog.Title = $env:ED_PICK_TITLE
        if ($env:ED_PICK_INITIAL_DIR) { $dialog.InitialDirectory = $env:ED_PICK_INITIAL_DIR }
        if ($env:ED_PICK_MODE -eq 'executable') {
            $dialog.Filter = '可执行文件 (*.exe)|*.exe'
        } elseif ($env:ED_PICK_MODE -eq 'media_files') {
            $dialog.Multiselect = $true
            $dialog.Filter = '媒体文件 (*.mp4;*.mkv;*.webm;*.mov;*.avi;*.flv;*.ts;*.m4v;*.flac;*.wav;*.mp3;*.m4a;*.opus;*.ogg;*.aac)|*.mp4;*.mkv;*.webm;*.mov;*.avi;*.flv;*.ts;*.m4v;*.flac;*.wav;*.mp3;*.m4a;*.opus;*.ogg;*.aac|所有文件 (*.*)|*.*'
        } else {
            $dialog.Filter = '所有文件 (*.*)|*.*'
        }
        $dialog.CheckFileExists = $true
        $resultProperty = if ($env:ED_PICK_MODE -eq 'media_files') { 'FileNames' } else { 'FileName' }
    }
    $owner.Show()
    $owner.Activate()
    if ($dialog.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
        if ($env:ED_PICK_MODE -eq 'media_files') {
            [Console]::Write(($dialog.FileNames -join "`n"))
        } else {
            [Console]::Write($dialog.$resultProperty)
        }
    }
} finally {
    if ($null -ne $dialog) { $dialog.Dispose() }
    $owner.Dispose()
}
"""


class AutoConfigureRequest(BaseModel):
    """控制代理探测、服务启动和基础引擎安装。"""

    detect_proxy: bool = True
    start_local_services: bool = True
    install_missing_engines: bool = False


class AutoConfigAction(BaseModel):
    """描述一项自动配置操作的结果。"""

    key: str
    label: str
    status: Literal["applied", "ok", "skipped", "warn"]
    detail: str


class AutoConfigureResponse(BaseModel):
    """返回配置回执、已保存的设置和实时引擎状态。"""

    ok: bool
    actions: list[AutoConfigAction]
    settings: AppSettings
    engines: list[EngineStatus]
    message: str


class SystemOpenRequest(BaseModel):
    """指定交给系统打开的目标类别与值。"""

    target_type: Literal[
        "download_dir", "bin_dir", "data_dir", "config_file", "engine_dir", "engine_file", "app", "url", "path",
    ]
    target: str = ""


class SystemOpenResponse(BaseModel):
    """返回系统是否已接受打开请求。"""

    ok: bool
    opened_path: str | None = None
    message: str


class SystemPickRequest(BaseModel):
    """设置原生选择器的类型、标题和初始目录。"""

    mode: Literal["directory", "executable", "file", "media_files"] = "directory"
    title: str = "选择路径"
    initial_dir: str | None = None


class SystemPickResponse(BaseModel):
    """返回选择的路径或用户取消的结果。"""

    ok: bool
    cancelled: bool = False
    path: str | None = None
    paths: list[str] = Field(default_factory=list)
    message: str


class EngineImportRequest(BaseModel):
    """指定从本机导入的引擎程序以及是否启动支持的服务。"""

    executable_path: str
    launch_after_import: bool = True


class EngineImportResponse(BaseModel):
    """返回导入后的引擎状态和操作提示。"""

    ok: bool
    engine: EngineStatus
    message: str


async def _tcp_open(host: str, port: int, timeout: float = 0.35) -> bool:
    """在指定时间内检查 TCP 端口并释放连接。"""
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, TimeoutError, UnicodeError):
        return False
    writer.close()
    with suppress(OSError):
        await writer.wait_closed()
    return True


def _proxy_address(value: str) -> tuple[str, int] | None:
    """解析配置或操作系统提供的代理地址及默认端口。"""
    defaults = {"http": 80, "https": 443, "socks4": 1080, "socks5": 1080, "socks5h": 1080}
    try:
        url = urlsplit(value if "://" in value else f"http://{value}")
        if url.hostname and url.scheme in defaults and url.port != 0:
            return url.hostname, url.port or defaults[url.scheme]
    except ValueError:
        pass
    return None


async def _configure_proxy(settings: AppSettings) -> AutoConfigAction:
    """保留可连通的手动配置，优先探测系统代理。"""
    action = AutoConfigAction(key="proxy", label="网络代理", status="skipped", detail="")
    if settings.proxy_enabled and settings.proxy_follow_system:
        address = proxy.display_address(settings.active_proxy_url)
        action.status = "ok"
        action.detail = f"正在跟随系统代理 {address}" if address else "正在跟随系统，当前使用直连"
        return action
    if settings.proxy_enabled and (current := _proxy_address(settings.proxy_url)) and await _tcp_open(*current):
        action.status = "ok"
        action.detail = "当前代理可以连接，已保留现有设置"
        return action

    system = proxy.system_proxy_url()
    if (address := _proxy_address(system)) and await _tcp_open(*address):
        settings.proxy_enabled = True
        settings.proxy_follow_system = True
        action.status = "applied"
        action.detail = f"已切换为跟随系统代理 {proxy.display_address(system)}"
        return action

    listening = await asyncio.gather(*(_tcp_open("127.0.0.1", port) for port in _PROXY_PORTS))
    port = next((port for port, online in zip(_PROXY_PORTS, listening) if online), None)
    if port is None:
        action.detail = "未探测到可用代理，已保留现有设置" if settings.proxy_enabled else "未探测到可用代理，继续使用直连模式"
        return action

    settings.proxy_url = f"http://127.0.0.1:{port}"
    settings.proxy_enabled = True
    settings.proxy_follow_system = False
    action.status = "applied"
    action.detail = f"已自动开启代理 {settings.proxy_url}"
    return action


def _resolve_path(value: str) -> Path:
    """归一化本机路径，并拒绝空路径、UNC 路径、无效字符和父级跳转。"""
    stripped = value.strip()
    if not stripped or "\x00" in value or stripped.startswith(("\\\\", "//")):
        raise ValueError("本机路径无效")
    win_path = PureWindowsPath(stripped)
    if win_path.drive.startswith("\\\\") or ".." in win_path.parts:
        raise ValueError("本机路径无效")
    resolved = Path(stripped).resolve()
    if str(resolved).startswith("\\\\"):
        raise ValueError("不支持打开网络共享或 UNC 路径")
    return resolved


def _download_directory(settings: AppSettings, *, check_write: bool = False) -> Path:
    """创建下载目录，按需以实际写入校验目录权限。"""
    value = settings.download_dir if settings.download_dir.strip() else str(Path.home() / "Downloads" / "EveryDownloader")
    directory = _resolve_path(value)
    directory.mkdir(parents=True, exist_ok=True)
    if check_write:
        with tempfile.TemporaryFile(dir=directory) as probe:
            probe.write(b"\n")
    return directory


def _find_executable(manager: EngineManager, name: str, settings: AppSettings | None = None) -> Path | None:
    """查找引擎目录、已保存路径、PATH 和 qBittorrent 的常见安装位置（对 qBittorrent 强制 PE 校验）。"""
    if name == "qBittorrent" and settings and settings.qbit_path:
        try:
            return validate_qbit_path(settings.qbit_path, require_exists=True)
        except (OSError, ValueError):
            pass
    binary = manager.find_binary(name)
    if binary is not None and binary.suffix.casefold() == ".exe" and binary.is_file():
        if name != "qBittorrent":
            return binary
        try:
            return validate_qbit_path(str(binary), require_exists=True)
        except (OSError, ValueError):
            pass
    if name == "qBittorrent":
        for variable, subdir in (("ProgramFiles", ""), ("ProgramFiles(x86)", ""), ("LOCALAPPDATA", "Programs")):
            if root := os.environ.get(variable):
                candidate = Path(root) / subdir / "qBittorrent" / "qbittorrent.exe"
                try:
                    return validate_qbit_path(str(candidate), require_exists=True)
                except (OSError, ValueError):
                    continue
        if found := shutil.which("qbittorrent"):
            try:
                return validate_qbit_path(found, require_exists=True)
            except (OSError, ValueError):
                pass
    return None


async def _start_aria2(manager: EngineManager, settings: AppSettings) -> AutoConfigAction:
    """确保配置的本机 aria2 RPC 正在监听，并报告启动结果。"""
    action = AutoConfigAction(key="aria2c", label="aria2c 内核", status="warn", detail="")
    try:
        url = urlsplit(settings.aria2_rpc_url or "http://127.0.0.1:6800/jsonrpc")
        host = url.hostname
        port = url.port if url.port is not None else 6800
        if url.scheme not in {"http", "https"} or not host or not port:
            raise ValueError
        local = host.casefold() == "localhost" or ip_address(host).is_loopback
    except ValueError:
        local = False
    if not local:
        status, _, _ = await manager._test_connection("aria2c", settings)
        if status.status_text == "aria2 RPC 已连接":
            action.status = "ok"
            action.detail = status.status_text
        else:
            action.detail = "请检查 aria2 RPC 地址，自动启动仅支持本机回环地址"
        return action

    async with manager._update_lock:
        if await _tcp_open(host, port):
            action.status = "ok"
            action.detail = "aria2 RPC 端口已在监听"
            return action
        binary = _find_executable(manager, "aria2c")
        if binary is None:
            action.detail = _ARIA_MISSING
            return action
        try:
            directory = await asyncio.to_thread(_download_directory, settings)
            args = [
                str(binary), "--enable-rpc", "--rpc-listen-all=false", f"--rpc-listen-port={port}",
                f"--dir={directory}", "--continue=true",
            ]
            if settings.aria2_rpc_secret:
                args.append(f"--rpc-secret={settings.aria2_rpc_secret}")
            process = subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
            )
        except (OSError, ValueError, RuntimeError):
            action.detail = "无法启动 aria2c，请检查程序和下载目录权限"
            return action
        try:
            async with asyncio.timeout(1.5):
                while process.poll() is None:
                    if await _tcp_open(host, port):
                        action.status = "applied"
                        action.detail = "已自动启动本地 aria2 RPC 服务"
                        return action
                    await asyncio.sleep(0.05)
        except TimeoutError:
            pass
    action.detail = "aria2 RPC 端口未开始监听，请检查程序和端口配置后重试"
    return action


async def _start_slskd(manager: EngineManager, settings: AppSettings) -> AutoConfigAction:
    """确保配置的本机 slskd 服务正在监听，缺少 API 密钥时自动生成并传入。"""
    action = AutoConfigAction(key="slskd", label="slskd", status="warn", detail="")
    try:
        url = urlsplit(settings.slskd_url or "http://127.0.0.1:5030")
        host = url.hostname
        port = url.port if url.port is not None else 5030
        if url.scheme not in {"http", "https"} or not host or not port:
            raise ValueError
        local = host.casefold() == "localhost" or ip_address(host).is_loopback
    except ValueError:
        local = False
    if not local:
        status, _, _ = await manager._test_connection("slskd", settings)
        if status.status_text == _SLSKD_ONLINE:
            action.status = "ok"
            action.detail = status.status_text
        else:
            action.detail = "请检查 slskd 服务地址，自动启动仅支持本机回环地址"
        return action

    status, connected, _ = await manager._test_connection("slskd", settings)
    if connected and status.status_text == _SLSKD_ONLINE:
        action.status = "ok"
        action.detail = _SLSKD_ONLINE
        return action

    async with manager._update_lock:
        if await _tcp_open(host, port):
            status, connected, _ = await manager._test_connection("slskd", settings)
            if connected and status.status_text == _SLSKD_ONLINE:
                action.status = "ok"
                action.detail = _SLSKD_ONLINE
            else:
                action.detail = "slskd 端口已在监听，但 API 认证未通过，请在设置中检查 API 密钥"
            return action
        binary = _find_executable(manager, "slskd")
        if binary is None:
            action.detail = _SLSKD_MISSING
            return action
        generated_key = False
        if not settings.slskd_api_key.strip():
            settings.slskd_api_key = secrets.token_urlsafe(24)
            generated_key = True
        try:
            directory = await asyncio.to_thread(_download_directory, settings)
            slskd_downloads = directory / "slskd"
            await asyncio.to_thread(slskd_downloads.mkdir, parents=True, exist_ok=True)
            bind_ip = "127.0.0.1" if host.casefold() == "localhost" else host
            args = [
                str(binary),
                "--http-ip-address", bind_ip,
                "--http-port", str(port),
                "--no-https",
                "--api-key", settings.slskd_api_key,
                "--downloads", str(slskd_downloads),
                "--no-version-check",
            ]
            if not (binary.parent / "wwwroot").is_dir():
                args.extend(["--headless", "--content-path", "."])
            process = subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
            )
        except (OSError, ValueError, RuntimeError):
            action.detail = "无法启动 slskd，请检查程序和下载目录权限"
            return action
        try:
            async with asyncio.timeout(6.0):
                while process.poll() is None:
                    if await _tcp_open(host, port):
                        action.status = "applied"
                        action.detail = (
                            "已自动生成 API 密钥并启动本地 slskd 服务"
                            if generated_key else "已自动启动本地 slskd 服务"
                        )
                        return action
                    await asyncio.sleep(0.1)
        except TimeoutError:
            pass
    action.detail = "slskd 服务端口未开始监听，请检查程序和端口配置后重试"
    return action


async def auto_configure(
    body: AutoConfigureRequest, db: Database, manager: EngineManager | None, registry: EngineRegistry,
) -> AutoConfigureResponse:
    """探测代理和引擎，确保下载目录可写，再保存最终设置。"""
    actions: list[AutoConfigAction] = []
    qbit_binary = None
    async with manager.settings_write_lock if manager is not None else nullcontext():
        settings = await db.get_settings()
        if body.detect_proxy:
            actions.append(await _configure_proxy(settings))

        directory_action = AutoConfigAction(key="download_dir", label="下载目录", status="ok", detail="")
        try:
            directory = await asyncio.to_thread(_download_directory, settings, check_write=True)
            if str(directory) != settings.download_dir:
                settings.download_dir = str(directory)
                directory_action.status = "applied"
            directory_action.detail = f"已确认下载目录可写：{directory}"
        except (OSError, ValueError, RuntimeError):
            directory_action.status = "warn"
            directory_action.detail = "下载目录不可写，请在设置中重新选择"
            if not settings.download_dir.strip():
                settings.download_dir = str(Path.home() / "Downloads" / "EveryDownloader")
        actions.append(directory_action)

        if body.install_missing_engines:
            if manager is None:
                install_status, message = "warn", "核心引擎池尚未接入"
            else:
                ok, installed, _, _, message = await manager.install_all_core(settings)
                install_status = "warn" if not ok else "applied" if installed else "ok"
            actions.append(AutoConfigAction(key="install_engines", label="基础引擎安装", status=install_status, detail=message))

        slskd_action: AutoConfigAction | None = None
        if body.start_local_services and manager is not None:
            actions.append(await _start_aria2(manager, settings))
            (_, aria_ready, _), (qbit, qbit_ready, _) = await asyncio.gather(
                manager._test_connection("aria2c", settings), manager._test_connection("qBittorrent", settings),
            )
            qbit_binary = _find_executable(manager, "qBittorrent", settings)
            if qbit_binary and not settings.qbit_path:
                settings.qbit_path = str(qbit_binary)
            if qbit_ready:
                qbit_detail = _QBIT_ONLINE
            elif qbit_binary:
                qbit_detail = "已找到 qBittorrent，可以点击「启动 qBittorrent」并启用 WebUI"
            else:
                qbit_detail = _QBIT_MISSING
            actions.append(AutoConfigAction(
                key=qbit.name, label=qbit.display_name, status="ok" if qbit_ready or qbit_binary else "warn",
                detail=qbit_detail,
            ))
            if settings.bt_engine == EngineType.ARIA2 and not aria_ready and qbit_ready:
                settings.bt_engine = EngineType.QBIT
                actions.append(AutoConfigAction(key="bt_engine", label="默认 BT 引擎", status="applied", detail=f"已切换到 {qbit.display_name}"))
            slskd_action = await _start_slskd(manager, settings)
        elif body.start_local_services:
            actions.append(AutoConfigAction(key="local_services", label="本地引擎与服务", status="warn", detail="核心引擎池尚未接入"))

        await db.save_settings(settings)
        engines = await manager.list_statuses(settings) if manager is not None else await registry.list_statuses()

    for engine in engines:
        if engine.name == "qBittorrent" and qbit_binary and not engine.path:
            engine.path = str(qbit_binary)
            engine.installed = True
        if body.start_local_services and engine.name in {"yt-dlp", "BBDown", "ffmpeg"}:
            actions.append(AutoConfigAction(
                key=engine.name, label=engine.display_name, status="ok" if engine.installed else "warn",
                detail=engine.status_text,
            ))
    if slskd_action is not None:
        actions.append(slskd_action)
    warnings = sum(action.status == "warn" for action in actions)
    message = f"一键自动配置完成，{warnings} 项需要检查" if warnings else "一键自动配置完成"
    return AutoConfigureResponse(ok=True, actions=actions, settings=settings.redacted(), engines=engines, message=message)


def _explore(path: Path, *, select: bool = False) -> None:
    """在资源管理器中打开目录或高亮选中文件。"""
    args = ["explorer.exe", "/select,", str(path)] if select else ["explorer.exe", str(path)]
    subprocess.Popen(args)


def _export_settings(directory: Path, settings: AppSettings) -> Path:
    """在数据库同目录原子更新脱敏设置的 UTF-8 JSON，绝不写出明文凭证。"""
    path = directory / "settings.json"
    file = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False)
    temp = Path(file.name)
    try:
        with file:
            file.write(settings.redacted().model_dump_json(indent=2) + "\n")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def _open_url(target: str) -> SystemOpenResponse:
    """校验完整的 HTTP 或 HTTPS URL，并调用系统浏览器。"""
    try:
        if "\\" in target or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in target):
            raise ValueError
        url = urlsplit(target)
        if not url.hostname or url.port == 0 or url.netloc.endswith(":"):
            raise ValueError
        AnyHttpUrl(target)
    except ValueError:
        return SystemOpenResponse(ok=False, message="请填写有效的 HTTP 或 HTTPS 网址")
    if not webbrowser.open(target):
        return SystemOpenResponse(ok=False, message="无法启动系统默认浏览器")
    return SystemOpenResponse(ok=True, opened_path=target, message="已请求浏览器打开网页")


async def _open_app(target: str, db: Database, manager: EngineManager | None) -> SystemOpenResponse:
    """仅启动已知引擎程序，或在新控制台中打开 BBDown 登录。"""
    apps = {
        "aria2": "aria2c", "aria2c": "aria2c", "qbit": "qBittorrent", "qbittorrent": "qBittorrent",
        "slskd": "slskd", "bbdown_login": "BBDown", "bbdown": "BBDown",
    }
    name = apps.get(target.casefold())
    if name is None:
        return SystemOpenResponse(ok=False, message="此应用不在支持的启动列表中")
    if manager is None:
        return SystemOpenResponse(ok=False, message="核心引擎池尚未接入")
    if name == "aria2c":
        action = await _start_aria2(manager, await db.get_settings())
        binary = _find_executable(manager, name, await db.get_settings())
        return SystemOpenResponse(ok=action.status != "warn", opened_path=str(binary) if binary else None, message=action.detail)
    if name == "slskd":
        async with manager.settings_write_lock:
            settings = await db.get_settings()
            previous_key = settings.slskd_api_key
            action = await _start_slskd(manager, settings)
            if settings.slskd_api_key != previous_key:
                await db.save_settings(settings)
        binary = _find_executable(manager, name, await db.get_settings())
        return SystemOpenResponse(ok=action.status != "warn", opened_path=str(binary) if binary else None, message=action.detail)

    binary = _find_executable(manager, name, await db.get_settings())
    if binary is None:
        message = {
            "qBittorrent": _QBIT_MISSING,
            "BBDown": "未找到 BBDown.exe，请先一键下载基础引擎",
        }[name]
        return SystemOpenResponse(ok=False, message=message)
    if name == "BBDown":
        # 固定命令仅展开一次环境变量，路径中的空格及批处理特殊字符均保留在引号内。
        env = dict(os.environ, ED_BBDOWN_EXE=str(binary), ED_BBDOWN_QUOTE='"')
        subprocess.Popen(
            ["cmd.exe", "/d", "/v:off", "/k", "%ED_BBDOWN_QUOTE%%ED_BBDOWN_EXE%%ED_BBDOWN_QUOTE%", "login"],
            creationflags=_NEW_CONSOLE, env=env,
        )
        message = "已打开 BBDown 登录窗口，请扫码登录 B 站"
    else:
        subprocess.Popen([str(binary)])
        message = "已请求启动 qBittorrent"
    return SystemOpenResponse(ok=True, opened_path=str(binary), message=message)


async def open_target(body: SystemOpenRequest, db: Database, manager: EngineManager | None) -> SystemOpenResponse:
    """解析指定的系统目标，并请求对应的打开操作。"""
    try:
        match body.target_type:
            case "app":
                return await _open_app(body.target, db, manager)
            case "url":
                return await asyncio.to_thread(_open_url, body.target)
            case "download_dir":
                path = await asyncio.to_thread(_download_directory, await db.get_settings())
            case "data_dir":
                path = db.path.parent.resolve()
            case "config_file":
                path = await asyncio.to_thread(_export_settings, db.path.parent.resolve(), await db.get_settings())
                try:
                    os.startfile(str(path))
                    message = "已导出并打开脱敏设置文件（已隐藏密码、密钥和 Cookie）"
                except (AttributeError, OSError):
                    _explore(path, select=True)
                    message = "已导出并定位脱敏设置文件（已隐藏密码、密钥和 Cookie）"
                return SystemOpenResponse(ok=True, opened_path=str(path), message=message)
            case "bin_dir" | "engine_dir" | "engine_file":
                if manager is None:
                    return SystemOpenResponse(ok=False, message="核心引擎池尚未接入")
                binary = None
                if body.target_type != "bin_dir":
                    binary = _find_executable(manager, manager._engine_name(body.target))
                if body.target_type == "engine_file":
                    if binary is None:
                        return SystemOpenResponse(ok=False, message="未找到此引擎的本地可执行文件")
                    _explore(binary, select=True)
                    return SystemOpenResponse(ok=True, opened_path=str(binary), message="已在资源管理器中定位引擎程序")
                path = binary.parent if binary else manager.bin_dir
                path.mkdir(parents=True, exist_ok=True)
            case "path":
                path = _resolve_path(body.target)
                settings = await db.get_settings()
                download_value = settings.download_dir.strip() or str(Path.home() / "Downloads" / "EveryDownloader")
                download_root = _resolve_path(download_value)
                data_root = db.path.parent.resolve()
                if not (path.is_relative_to(download_root) or path.is_relative_to(data_root)):
                    convert_allowed = False
                    for item in await db.list_tasks():
                        if item.category == MediaCategory.CONVERT and item.save_path:
                            saved_target = _resolve_path(item.save_path)
                            if path == saved_target or path == saved_target.parent:
                                convert_allowed = True
                                break
                    if not convert_allowed:
                        return SystemOpenResponse(ok=False, message="仅允许打开下载目录或数据目录内的路径")
                if path.suffix.casefold() in _FORBIDDEN_OPEN_SUFFIXES:
                    return SystemOpenResponse(ok=False, message="出于安全考虑，禁止直接打开可执行或脚本文件")
                if path.is_file():
                    _explore(path, select=True)
                    return SystemOpenResponse(ok=True, opened_path=str(path), message="已在资源管理器中定位文件")
                if not path.is_dir():
                    return SystemOpenResponse(ok=False, message="路径不存在或无法打开")
        _explore(path)
        return SystemOpenResponse(ok=True, opened_path=str(path), message="已请求资源管理器打开目录")
    except EngineError as exc:
        return SystemOpenResponse(ok=False, message=str(exc))
    except (AttributeError, OSError, ValueError, RuntimeError):
        return SystemOpenResponse(ok=False, message="无法打开指定目标，请检查路径、程序关联和访问权限")


async def pick_path(body: SystemPickRequest) -> SystemPickResponse:
    """启动 Windows 原生选择器，超时或请求取消时回收 PowerShell。"""
    if not _WINDOWS:
        return SystemPickResponse(ok=False, message="原生路径选择器仅支持 Windows")
    env = dict(os.environ, ED_PICK_TITLE=body.title, ED_PICK_INITIAL_DIR=body.initial_dir or "", ED_PICK_MODE=body.mode)
    process = None
    try:
        async with asyncio.timeout(120):
            process = await asyncio.create_subprocess_exec(
                "powershell", "-NoProfile", "-STA", "-Command", _PICK_SCRIPT,
                env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, creationflags=_NO_WINDOW,
            )
            output, _ = await process.communicate()
        if process.returncode:
            return SystemPickResponse(ok=False, message="Windows 路径选择器运行失败，请重试")
        if not output:
            return SystemPickResponse(ok=True, cancelled=True, message="已取消选择")
        raw_text = output.decode("utf-8").strip()
        picked_paths = [line.strip() for line in raw_text.splitlines() if line.strip()]
        return SystemPickResponse(
            ok=True,
            path=picked_paths[0] if picked_paths else None,
            paths=picked_paths,
            message="已选择路径",
        )
    except TimeoutError:
        return SystemPickResponse(ok=False, message="路径选择已超时，请重新打开选择器")
    except (OSError, ValueError):
        return SystemPickResponse(ok=False, message="无法打开 Windows 路径选择器，请检查输入和系统配置")
    finally:
        if process is not None and process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()


def _check_pe(path: Path) -> None:
    """检查普通 .exe 文件的大小和 Windows PE 标识。"""
    info = path.stat()
    if path.suffix.casefold() != ".exe" or not stat.S_ISREG(info.st_mode):
        raise ValueError("请选择现有的 .exe 程序文件")
    if not 0 < info.st_size <= _MAX_EXE_BYTES:
        raise ValueError("程序文件大小必须大于 0 且不超过 256 MiB")
    with path.open("rb") as file:
        if file.read(2) != b"MZ":
            raise ValueError("所选程序缺少 Windows PE 文件头")


async def _verify_executable(name: str, path: Path) -> None:
    """通过短时版本或帮助命令确认实际运行的程序与引擎相符。"""
    option, marker = {
        "aria2c": ("--version", b"aria2 version"),
        "ffmpeg": ("-version", b"ffmpeg version"),
        "yt-dlp": ("--help", b"github.com/yt-dlp/yt-dlp"),
        "BBDown": ("--help", b"--use-tv-api"),
        "slskd": ("--help", b"--no-share-scan"),
    }[name]
    try:
        async with asyncio.timeout(15), process_scope([str(path), option]) as process:
            output, _ = await process.communicate()
        if process.returncode == 0 and marker in output.lower():
            return
    except (OSError, TimeoutError):
        pass
    raise ValueError(f"所选程序未通过 {name} 的验证，请选择对应的 Windows 可执行文件")


async def _install_import(manager: EngineManager, name: str, source: Path) -> None:
    """验证同目录暂存的程序，再原子替换目标文件。"""
    async with manager._update_lock:
        root = manager.bin_dir.resolve()
        target = root / f"{name}.exe"
        if source == target:
            await _verify_executable(name, source)
            return
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as directory:
            staged = Path(directory) / target.name
            await finish(asyncio.to_thread(shutil.copyfile, source, staged))
            await asyncio.to_thread(_check_pe, staged)
            await _verify_executable(name, staged)
            staged.replace(target)


async def import_engine(
    engine_name: str, body: EngineImportRequest, db: Database, manager: EngineManager,
) -> EngineImportResponse:
    """导入经过校验的程序，并按请求启动对应的服务。"""
    name = manager._engine_name(engine_name)
    source = _resolve_path(body.executable_path)
    await asyncio.to_thread(_check_pe, source)

    if name == "qBittorrent":
        source = validate_qbit_path(str(source), require_exists=True)
        async with manager.settings_write_lock:
            settings = await db.get_settings()
            settings.qbit_path = str(source)
            await db.save_settings(settings)
        launch_failed = False
        if body.launch_after_import:
            try:
                subprocess.Popen([str(source)])
            except OSError:
                launch_failed = True
        status, connected, _ = await manager._test_connection(name, await db.get_settings())
        status.installed = True
        status.path = str(source)
        if launch_failed:
            message = "已验证 qbittorrent.exe，启动失败，请检查程序后重试"
        elif connected:
            message = "已连接 qBittorrent WebUI"
        elif body.launch_after_import:
            message = "已请求启动 qBittorrent，请在软件设置中启用 WebUI 后检查连接"
        else:
            message = "已验证 qbittorrent.exe，请启动 qBittorrent 并在软件设置中启用 WebUI"
        return EngineImportResponse(ok=not launch_failed, engine=status, message=message)

    await _install_import(manager, name, source)
    message = f"已导入并验证 {name}"
    if name == "aria2c" and body.launch_after_import:
        action = await _start_aria2(manager, await db.get_settings())
        message = f"{message}。{action.detail}"
    status, _, _ = await manager._test_connection(name, await db.get_settings())
    return EngineImportResponse(ok=True, engine=status, message=message)
