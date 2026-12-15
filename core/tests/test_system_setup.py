"""验证独立系统路由、自动配置和原生交互的参数与回执。"""

import json
import platform
import re
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import pytest_asyncio
import respx

from app.api.system_routes import system_router
from app.config import Settings
from app.core import system_setup as setup
from app.main import create_app

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def api(tmp_path, monkeypatch):
    """单独挂载系统路由，使用真实数据库和引擎管理器，替换本机外部操作。"""
    config = Settings(data_dir=tmp_path / "数据", session_token="test-session-token")
    app = create_app(config, rss_sync=AsyncMock())
    app.include_router(system_router)
    monkeypatch.setattr(setup, "_WINDOWS", True)
    monkeypatch.setattr(setup.proxy, "system_proxy_url", Mock(return_value=""))
    monkeypatch.setattr(setup, "_tcp_open", AsyncMock(return_value=False))
    monkeypatch.setattr(setup.shutil, "which", Mock(return_value=None))
    monkeypatch.setattr(platform, "machine", lambda: "AMD64")
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        monkeypatch.delenv(variable, raising=False)
    popen = Mock(return_value=Mock(poll=Mock(return_value=None)))
    startfile = Mock()
    browser = Mock(return_value=True)
    monkeypatch.setattr(setup.subprocess, "Popen", popen)
    monkeypatch.setattr(setup.os, "startfile", startfile, raising=False)
    monkeypatch.setattr(setup.webbrowser, "open", browser)
    with respx.mock(assert_all_called=False) as network:
        aria = network.post(re.compile(r"http://(?:127\.0\.0\.1|localhost):\d+/jsonrpc")).respond(503)
        qbit = network.get("http://127.0.0.1:8080/api/v2/app/version").respond(503)
        network.get("http://127.0.0.1:5030/api/v0/application/version").respond(503)
        async with app.router.lifespan_context(app):
            services = app.state.services
            monkeypatch.setattr(services.engine_manager, "_version", AsyncMock(return_value="1.2.3"))
            settings = await services.db.get_settings()
            settings.download_dir = str(tmp_path / "下载" / "子目录")
            await services.db.save_settings(settings)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                yield SimpleNamespace(
                    client=client, headers={"X-ED-Token": config.session_token}, config=config, services=services,
                    popen=popen, startfile=startfile, browser=browser, aria=aria, qbit=qbit,
                )


async def post(api, path, body, status=200):
    """发送带会话 Token 的请求并检查 HTTP 状态。"""
    response = await api.client.post(path, json=body, headers=api.headers)
    assert response.status_code == status, response.text
    return response.json()


async def configure(api, **changes):
    """在隔离数据库中保存测试需要的设置。"""
    settings = await api.services.db.get_settings()
    for key, value in changes.items():
        setattr(settings, key, value)
    await api.services.db.save_settings(settings)
    return settings


_FAKE_PE_HEADER = bytearray(b"MZ" + b"\x00" * 62 + b"PE\x00\x00")
_FAKE_PE_HEADER[0x3C:0x40] = (64).to_bytes(4, "little")
_FAKE_PE_BYTES = bytes(_FAKE_PE_HEADER)


def fake_executable(path, content=_FAKE_PE_BYTES):
    """写入用于测试的 Windows 可执行文件头。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    path.chmod(0o755)
    return path.resolve()


async def open_target(api, target_type, target=""):
    """请求系统打开指定目标。"""
    return await post(api, "/api/system/open", {"target_type": target_type, "target": target})


async def test_auto_configure_local_proxy_download_aria_and_bt(api):
    """发现本机代理和 aria2c 后创建下载目录，保留用户选定的 qBittorrent。"""
    settings = await configure(api, bt_engine="qbit", aria2_rpc_url="http://localhost:16800/jsonrpc", aria2_rpc_secret="测试密钥")
    executable = fake_executable(api.config.bin_dir / "aria2c.exe")

    async def tcp(host, port):
        """模拟代理监听和启动后的 aria2 RPC 监听。"""
        return (host, port) == ("127.0.0.1", 10809) or (port == 16800 and api.popen.called)

    setup._tcp_open.side_effect = tcp
    result = await post(api, "/api/settings/auto-configure", {})
    actions = {item["key"]: item for item in result["actions"]}
    assert result["ok"]
    assert result["settings"]["proxy_url"] == "http://127.0.0.1:10809"
    assert result["settings"]["proxy_enabled"] is True
    assert result["settings"]["bt_engine"] == "qbit"
    assert "bt_engine" not in actions
    assert {key: actions[key]["status"] for key in ("proxy", "download_dir", "aria2c")} == {
        "proxy": "applied", "download_dir": "ok", "aria2c": "applied",
    }
    assert {item["name"] for item in result["engines"]} == {"aria2c", "qBittorrent", "slskd", "yt-dlp", "BBDown", "ffmpeg"}
    directory = Path(settings.download_dir)
    assert directory.is_dir() and not list(directory.iterdir())
    assert result["settings"]["aria2_rpc_secret"] == "" and result["settings"]["has_aria2_rpc_secret"] is True
    assert (await api.services.db.get_settings()).redacted().model_dump(mode="json") == result["settings"]
    assert api.popen.call_args.args == ([
        str(executable), "--enable-rpc", "--rpc-listen-all=false", "--rpc-listen-port=16800",
        f"--dir={directory}", "--continue=true", "--rpc-secret=测试密钥",
    ],)
    assert api.popen.call_args.kwargs["creationflags"] == setup._NO_WINDOW
    assert not api.popen.call_args.kwargs.get("shell")
    assert [call.args[1] for call in setup._tcp_open.await_args_list[:6]] == list(setup._PROXY_PORTS)


@pytest.mark.parametrize("existing,expected_status", [(True, "ok"), (False, "applied")])
async def test_auto_configure_preserves_current_proxy_or_prefers_system(api, existing, expected_status):
    """手动代理可达时保留配置，否则优先使用可达的系统代理。"""
    original = "http://127.0.0.1:18080"
    await configure(api, proxy_enabled=existing, proxy_url=original)
    setup.proxy.system_proxy_url.return_value = "http://127.0.0.1:18888"
    setup._tcp_open.return_value = True
    result = await post(api, "/api/settings/auto-configure", {"start_local_services": False})
    assert result["settings"]["proxy_url"] == original
    assert result["settings"]["proxy_follow_system"] is (not existing)
    assert result["actions"][0]["status"] == expected_status
    setup._tcp_open.assert_awaited_once_with("127.0.0.1", 18080 if existing else 18888)
    assert setup.proxy.system_proxy_url.called is not existing
    api.popen.assert_not_called()


async def test_auto_configure_falls_back_to_user_downloads(api, tmp_path, monkeypatch):
    """下载目录为空白时保存默认目录，找不到代理时使用直连。"""
    await configure(api, download_dir=" ")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    result = await post(api, "/api/settings/auto-configure", {"start_local_services": False})
    default = tmp_path / "Downloads" / "EveryDownloader"
    assert result["settings"]["download_dir"] == str(default)
    assert default.is_dir()
    assert [(action["key"], action["status"]) for action in result["actions"]] == [
        ("proxy", "skipped"), ("download_dir", "applied"),
    ]
    assert "直连" in result["actions"][0]["detail"]


async def test_auto_configure_reports_install_result_and_uses_webui(api, tmp_path, monkeypatch):
    """报告目录与安装失败，并把默认 BT 引擎切换到在线的 WebUI。"""
    await configure(api, download_dir=str(fake_executable(tmp_path / "占用目录名.exe")))
    manager = api.services.engine_manager
    install = AsyncMock(return_value=(False, ["ffmpeg"], {"aria2c": "安装失败"}, [], "安装结束，失败 1 个"))
    monkeypatch.setattr(manager, "install_all_core", install)
    api.qbit.respond(200, text="v5.0.4")
    result = await post(api, "/api/settings/auto-configure", {"detect_proxy": False, "install_missing_engines": True})
    actions = {item["key"]: item for item in result["actions"]}
    assert actions["download_dir"]["status"] == "warn"
    assert actions["install_engines"]["detail"] == "安装结束，失败 1 个"
    assert actions["aria2c"]["status"] == "warn"
    assert actions["qBittorrent"]["status"] == "ok"
    assert result["settings"]["bt_engine"] == "qbit"
    install.assert_awaited_once()
    api.popen.assert_not_called()


async def test_auto_configure_finds_qbit_installation_without_launching(api, tmp_path, monkeypatch):
    """发现常见路径中的 qBittorrent，并保留已在线的默认 aria2 RPC。"""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    executable = fake_executable(tmp_path / "Programs" / "qBittorrent" / "qbittorrent.exe")
    setup._tcp_open.return_value = True
    api.aria.respond(200, json={"result": {"version": "1.37.0"}})
    result = await post(api, "/api/settings/auto-configure", {"detect_proxy": False})
    actions = {item["key"]: item for item in result["actions"]}
    assert actions["aria2c"]["status"] == "ok"
    assert actions["qBittorrent"]["status"] == "ok"
    assert "启动 qBittorrent" in actions["qBittorrent"]["detail"]
    assert "bt_engine" not in actions
    assert next(item["path"] for item in result["engines"] if item["name"] == "qBittorrent") == str(executable)
    assert (await api.services.db.get_settings()).qbit_path == str(executable)
    engines = (await api.client.get("/api/engines", headers=api.headers)).raise_for_status().json()["engines"]
    assert next(item["path"] for item in engines if item["name"] == "qBittorrent") == str(executable)
    api.popen.assert_not_called()


async def test_auto_configure_starts_local_slskd_and_generates_api_key(api):
    """本地存在 slskd.exe 且未配置 API 密钥时，自动生成密钥并以回环地址和下载目录启动。"""
    executable = fake_executable(api.config.bin_dir / "slskd.exe")

    async def tcp(host, port):
        """模拟启动后的 slskd 监听 5030 端口。"""
        return (host, port) == ("127.0.0.1", 5030) and api.popen.called

    setup._tcp_open.side_effect = tcp
    result = await post(api, "/api/settings/auto-configure", {"detect_proxy": False})
    actions = {item["key"]: item for item in result["actions"]}
    assert actions["slskd"]["status"] == "applied"
    assert "API 密钥" in actions["slskd"]["detail"]
    assert result["settings"]["slskd_api_key"] == "" and result["settings"]["has_slskd_api_key"] is True
    api_key = (await api.services.db.get_settings()).slskd_api_key
    assert len(api_key) >= 24
    args = api.popen.call_args.args[0]
    assert args[0] == str(executable)
    assert "--http-ip-address" in args and "127.0.0.1" in args
    assert "--http-port" in args and "5030" in args
    assert "--api-key" in args and api_key in args
    assert "--downloads" in args and str(Path(result["settings"]["download_dir"]) / "slskd") in args
    assert api.popen.call_args.kwargs["creationflags"] == setup._NO_WINDOW


@pytest.mark.parametrize("target_type", ["download_dir", "bin_dir", "data_dir"])
async def test_open_standard_directory(api, target_type):
    """从设置或应用服务解析标准目录，按需创建后交给资源管理器。"""
    settings = await api.services.db.get_settings()
    directory = {
        "download_dir": Path(settings.download_dir), "bin_dir": api.config.bin_dir, "data_dir": api.config.data_dir,
    }[target_type]
    result = await open_target(api, target_type)
    assert result["ok"] and result["opened_path"] == str(directory)
    assert directory.is_dir()
    api.popen.assert_called_once_with(["explorer.exe", str(directory)])


@pytest.mark.parametrize("fallback", [False, True])
async def test_open_config_file_exports_latest_utf8_json(api, fallback):
    """覆盖旧设置导出，脱敏隐藏密码/密钥/Cookie 绝不写出明文凭证。"""
    settings = await configure(api, theme="深色", qbit_password="测试密码", tmdb_api_key="测试密钥", subhd_cookie="测试 Cookie")
    path = api.config.data_dir / "settings.json"
    path.write_text("{}", encoding="utf-8")
    if fallback:
        api.startfile.side_effect = OSError("没有文件关联")
    result = await open_target(api, "config_file")
    assert result["ok"] and result["opened_path"] == str(path)
    assert "脱敏" in result["message"] and "密码" in result["message"]
    content = path.read_text(encoding="utf-8")
    assert '\n  "theme": "深色"' in content
    for secret in ("测试密码", "测试密钥", "测试 Cookie"):
        assert secret not in content
    assert json.loads(content) == settings.redacted().model_dump(mode="json")
    api.startfile.assert_called_once_with(str(path))
    if fallback:
        api.popen.assert_called_once_with(["explorer.exe", "/select,", str(path)])
    else:
        api.popen.assert_not_called()


async def test_open_engine_file_and_directory(api, tmp_path):
    """使用引擎别名高亮程序文件，并在未安装时打开核心引擎目录。"""
    executable = fake_executable(tmp_path / "外部工具" / "yt-dlp.exe")
    setup.shutil.which.side_effect = lambda name: str(executable) if name == "yt-dlp" else None
    result = await open_target(api, "engine_file", "YTDLP")
    assert result["ok"] and result["opened_path"] == str(executable)
    api.popen.assert_called_once_with(["explorer.exe", "/select,", str(executable)])
    assert (await open_target(api, "engine_dir", "YTDLP"))["opened_path"] == str(executable.parent)
    assert (await open_target(api, "engine_dir", "ffmpeg"))["opened_path"] == str(api.config.bin_dir)
    assert not (await open_target(api, "engine_file", "ffmpeg"))["ok"]
    assert not (await open_target(api, "engine_file", "未知引擎"))["ok"]


@pytest.mark.parametrize("name", ["qbit", "QBittorrent", "aria2", "bbdown_login", "slskd"])
async def test_open_whitelisted_app(api, tmp_path, monkeypatch, name):
    """启动受支持的程序，检查 aria2 和 BBDown 的后台与控制台参数。"""
    if name.casefold() in {"qbit", "qbittorrent"}:
        monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path))
        executable = fake_executable(tmp_path / "qBittorrent" / "qbittorrent.exe")
    elif name == "bbdown_login":
        executable = fake_executable(tmp_path / "B 站 & 工具 %PATH%" / "BBDown.exe")
        setup.shutil.which.side_effect = lambda engine: str(executable) if engine == "BBDown" else None
    else:
        executable = fake_executable(api.config.bin_dir / f"{'aria2c' if name == 'aria2' else name}.exe")
    setup._tcp_open.side_effect = lambda *args: api.popen.called
    result = await open_target(api, "app", name)
    assert result["ok"] and result["opened_path"] == str(executable)
    args = api.popen.call_args.args[0]
    kwargs = api.popen.call_args.kwargs
    assert not kwargs.get("shell")
    if name == "bbdown_login":
        assert args[0] == "cmd.exe" and "/k" in args and args[-1] == "login"
        assert str(executable) not in " ".join(args)
        assert kwargs["env"]["ED_BBDOWN_EXE"] == str(executable)
        assert kwargs["creationflags"] == setup._NEW_CONSOLE
    else:
        assert args[0] == str(executable)
        if name == "aria2":
            assert "--rpc-listen-port=6800" in args
            assert kwargs["creationflags"] == setup._NO_WINDOW


@pytest.mark.parametrize("name", ["aria2c", "qbittorrent", "slskd", "bbdown", "cmd.exe"])
async def test_open_missing_or_unknown_app(api, name):
    """在程序缺失或不在白名单中时返回恢复提示。"""
    assert not (await open_target(api, "app", name))["ok"]
    api.popen.assert_not_called()


@pytest.mark.parametrize("url", ["http://localhost:8080/path?q=1", "https://example.com/中文", "http://[::1]:8080/"])
async def test_open_http_url(api, url):
    """将有效的 HTTP 和 HTTPS 地址交给默认浏览器。"""
    result = await open_target(api, "url", url)
    assert result["ok"] and result["opened_path"] == url
    api.browser.assert_called_once_with(url)


@pytest.mark.parametrize("url", [
    "file:///C:/test.exe", "javascript:alert(1)", "cmd:whoami", "ftp://example.com", "https:///example.com",
    "https://example.com:99999", "http://:80", "http://example.com\\other", "https://example.com/\nx", " https://example.com",
])
async def test_open_invalid_url(api, url):
    """拒绝非白名单协议、地址缺失、无效端口及歧义字符。"""
    assert not (await open_target(api, "url", url))["ok"]
    api.browser.assert_not_called()


async def test_open_existing_paths_and_reject_missing_paths(api, tmp_path):
    """仅允许通过资源管理器打开或定位下载目录/数据目录内的安全路径，拒绝目录外、UNC 与可执行脚本。"""
    settings = await api.services.db.get_settings()
    download_dir = Path(settings.download_dir)
    download_dir.mkdir(parents=True, exist_ok=True)
    document = download_dir / "文档.txt"
    document.write_text("测试", encoding="utf-8")
    assert (await open_target(api, "path", str(document)))["opened_path"] == str(document)
    api.popen.assert_called_once_with(["explorer.exe", "/select,", str(document)])
    api.startfile.assert_not_called()
    assert (await open_target(api, "path", str(download_dir)))["opened_path"] == str(download_dir)
    assert api.popen.call_args.args == (["explorer.exe", str(download_dir)],)

    outside = tmp_path / "越界文档.txt"
    outside.write_text("不允许", encoding="utf-8")
    for suffix in (".exe", ".bat", ".cmd", ".ps1", ".lnk", ".vbs", ".msi"):
        script = download_dir / f"evil{suffix}"
        script.write_text("x", encoding="utf-8")
        assert not (await open_target(api, "path", str(script)))["ok"]
    for target in (
        str(outside),
        r"\\127.0.0.1\c$\Windows\System32\cmd.exe",
        str(download_dir / "缺失"),
        str(download_dir / "子目录" / ".." / "文档.txt"),
        "",
        "bad\x00path",
    ):
        assert not (await open_target(api, "path", target))["ok"]
    assert api.startfile.call_count == 0 and api.popen.call_count == 2


@pytest.mark.parametrize("mode,path", [
    ("directory", r"D:\中文下载"), ("executable", r"D:\工具\aria2c.exe"), ("file", r"D:\字幕\样例.ass"),
    ("directory", None),
])
async def test_native_picker_mode_cancel_and_safe_parameters(api, monkeypatch, mode, path):
    """验证原生选择框的模式、UTF-8 结果、取消和环境变量传参。"""
    title = "引号'; Write-Host '测试字符串"
    initial = r"D:\初始目录'; throw '测试字符串"
    child = Mock(returncode=0, communicate=AsyncMock(return_value=((path or "").encode("utf-8"), b"")))
    spawn = AsyncMock(return_value=child)
    monkeypatch.setattr(setup.asyncio, "create_subprocess_exec", spawn)
    result = await post(api, "/api/system/pick", {"mode": mode, "title": title, "initial_dir": initial})
    assert result["ok"] and result["cancelled"] is (path is None) and result["path"] == path
    launch = spawn.call_args
    assert launch.args[:4] == ("powershell", "-NoProfile", "-STA", "-Command")
    script = launch.args[4]
    assert all(fragment in script for fragment in (
        "FolderBrowserDialog", "OpenFileDialog", "*.exe", "*.*", "TopMost = $true", "ShowDialog($owner)",
        "$env:ED_PICK_MODE", "$env:ED_PICK_TITLE", "$env:ED_PICK_INITIAL_DIR", "UTF8Encoding",
    ))
    assert title not in script and initial not in script
    assert launch.kwargs["creationflags"] == setup._NO_WINDOW
    assert {key: launch.kwargs["env"][key] for key in ("ED_PICK_TITLE", "ED_PICK_INITIAL_DIR", "ED_PICK_MODE")} == {
        "ED_PICK_TITLE": title, "ED_PICK_INITIAL_DIR": initial, "ED_PICK_MODE": mode,
    }


async def test_native_picker_timeout_reaps_process(api, monkeypatch):
    """选择器超时后终止并回收 PowerShell 进程。"""
    child = Mock(returncode=None, communicate=AsyncMock(side_effect=TimeoutError), wait=AsyncMock())
    monkeypatch.setattr(setup.asyncio, "create_subprocess_exec", AsyncMock(return_value=child))
    result = await post(api, "/api/system/pick", {})
    assert not result["ok"] and not result["cancelled"] and result["path"] is None
    assert "超时" in result["message"]
    child.kill.assert_called_once()
    child.wait.assert_awaited_once()


@pytest.fixture
def verification(monkeypatch):
    """捕获真实冒烟入口的参数，以模拟程序输出代替执行测试文件。"""
    program = Mock(returncode=0, communicate=AsyncMock(return_value=(b"aria2 version 1.37.0\r\n", None)))
    commands = []

    @asynccontextmanager
    async def process(args):
        """记录执行的程序及参数，并返回测试进程。"""
        commands.append(args)
        yield program

    monkeypatch.setattr(setup, "process_scope", process)
    return SimpleNamespace(program=program, commands=commands)


@pytest.mark.parametrize("name,canonical,option,output", [
    ("Aria2", "aria2c", "--version", b"aria2 version 1.37.0"),
    ("ytdlp", "yt-dlp", "--help", b"https://github.com/yt-dlp/yt-dlp#readme"),
    ("bbdown", "BBDown", "--help", b"Usage: BBDown --use-tv-api"),
    ("FFmpeg", "ffmpeg", "-version", b"ffmpeg version 8.0"),
    ("slskd", "slskd", "--help", b"--no-share-scan"),
])
async def test_import_valid_pe_atomically(api, tmp_path, verification, name, canonical, option, output):
    """验证暂存程序后替换目标，并返回规范引擎名及实时状态。"""
    source = fake_executable(tmp_path / "本机" / "程序.exe")
    target = fake_executable(api.config.bin_dir / f"{canonical}.exe", b"MZold")
    verification.program.communicate.return_value = (output, None)
    result = await post(api, f"/api/engines/{name}/import", {"executable_path": str(source), "launch_after_import": False})
    assert result["ok"] and result["engine"]["name"] == canonical
    assert result["engine"]["path"] == str(target) and result["engine"]["installed"]
    assert target.read_bytes() == source.read_bytes()
    [(staged, requested_option)] = verification.commands
    assert requested_option == option
    staged = Path(staged)
    assert staged.name == target.name and staged.parent.parent == target.parent
    assert not staged.parent.exists()
    api.popen.assert_not_called()


async def test_import_wrong_engine_preserves_existing_binary(api, tmp_path, verification):
    """引擎标识不匹配时保留原程序，并清除暂存文件。"""
    source = fake_executable(tmp_path / "程序.exe")
    target = fake_executable(api.config.bin_dir / "aria2c.exe", b"MZold")
    verification.program.communicate.return_value = (b"ffmpeg version 8.0", None)
    result = await post(api, "/api/engines/aria2c/import", {"executable_path": str(source)}, status=422)
    assert "aria2c" in result["detail"]
    assert target.read_bytes() == b"MZold"
    assert list(target.parent.iterdir()) == [target]
    api.popen.assert_not_called()


@pytest.mark.parametrize("scenario,status", [("non_pe", 422), ("missing", 404), ("suffix", 422), ("directory", 422), ("large", 422), ("empty", 422)])
async def test_import_rejects_invalid_executable(api, tmp_path, monkeypatch, verification, scenario, status):
    """在冒烟执行前拒绝无效的程序路径、文件类型、大小或 PE 文件头。"""
    source = tmp_path / ("程序.txt" if scenario == "suffix" else "程序.exe")
    if scenario == "directory":
        source.mkdir()
    elif scenario != "missing":
        fake_executable(source, {"non_pe": b"ZZ", "empty": b""}.get(scenario, b"MZtest"))
    if scenario == "large":
        monkeypatch.setattr(setup, "_MAX_EXE_BYTES", 4)
    await post(api, "/api/engines/aria2c/import", {"executable_path": str(source)}, status=status)
    assert not verification.commands
    api.popen.assert_not_called()


async def test_import_aria_already_installed_launches_rpc(api, verification):
    """导入目标文件自身时就地验证，并使用该程序启动 RPC。"""
    target = fake_executable(api.config.bin_dir / "aria2c.exe")
    setup._tcp_open.side_effect = lambda host, port: api.popen.called
    result = await post(api, "/api/engines/aria2c/import", {"executable_path": str(target)})
    assert result["ok"] and "已自动启动本地 aria2 RPC" in result["message"]
    assert verification.commands == [[str(target), "--version"]]
    assert api.popen.call_args.args[0][0] == str(target)


@pytest.mark.parametrize("launch,connected", [(True, False), (True, True), (False, False)])
async def test_import_qbittorrent_launch_and_webui(api, tmp_path, launch, connected):
    """qBittorrent 保留原安装位置，按请求启动并报告 WebUI 探测结果。"""
    source = fake_executable(tmp_path / "qBittorrent" / "qbittorrent.exe")
    if connected:
        api.qbit.respond(200, text="v5.0.4")
    result = await post(api, "/api/engines/qbit/import", {"executable_path": str(source), "launch_after_import": launch})
    assert result["ok"] and result["engine"]["installed"] and result["engine"]["path"] == str(source)
    assert api.qbit.called
    assert ("已连接 qBittorrent WebUI" if connected else "启用 WebUI") in result["message"]
    assert not api.config.bin_dir.exists()
    if launch:
        api.popen.assert_called_once_with([str(source)])
    else:
        api.popen.assert_not_called()


async def test_import_qbittorrent_rejects_other_executable(api, tmp_path):
    """在启动前校验 qBittorrent 所选程序的文件名。"""
    source = fake_executable(tmp_path / "aria2c.exe")
    error = await post(api, "/api/engines/qbit/import", {"executable_path": str(source)}, status=422)
    assert "qbittorrent.exe" in error["detail"]
    api.popen.assert_not_called()


@pytest.mark.parametrize("path,body", [
    ("/api/settings/auto-configure", {}),
    ("/api/system/open", {"target_type": "bin_dir"}),
    ("/api/system/pick", {}),
    ("/api/engines/aria2/import", {"executable_path": "aria2c.exe"}),
])
async def test_system_routes_require_token(api, path, body):
    """独立路由拒绝缺失或不匹配的会话 Token。"""
    for headers in ({}, {"X-ED-Token": "invalid"}):
        response = await api.client.post(path, json=body, headers=headers)
        assert response.status_code == 401 and response.json()["code"] == "UNAUTHORIZED"
    api.popen.assert_not_called()


async def test_open_app_qbit_ignores_unsafe_qbit_path(api, tmp_path):
    """P1-06：启动 qBittorrent 时若已保存的 qbit_path 为非法程序或非 PE 文件，不得执行启动。"""
    evil = fake_executable(tmp_path / "calc.exe", b"MZevil")
    await api.services.db._execute(
        "UPDATE settings SET settings_json = json_set(settings_json, '$.qbit_path', ?) WHERE id = 1",
        (str(evil),),
    )
    res = await open_target(api, "app", "qbit")
    assert res["ok"] is False
    api.popen.assert_not_called()


async def test_auto_discovery_ignores_non_pe_qbittorrent(api, tmp_path, monkeypatch):
    """P1-06：自动发现路径里的非 PE 伪造 qbittorrent.exe 不得被选中或返回。"""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "none1"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "none2"))
    monkeypatch.setattr(setup.shutil, "which", lambda _: None)
    fake_qb = tmp_path / "Programs" / "qBittorrent" / "qbittorrent.exe"
    fake_qb.parent.mkdir(parents=True)
    fake_qb.write_bytes(b"NOT_A_PE_BINARY")
    assert setup._find_executable(api.services.engine_manager, "qBittorrent", await api.services.db.get_settings()) is None
