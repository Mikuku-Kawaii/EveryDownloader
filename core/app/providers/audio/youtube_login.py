"""YouTube Music 本机浏览器会话与 cookies.txt 认证辅助。"""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.models import AppSettings
    from app.engines.manager import EngineManager

SUPPORTED_BROWSERS = ("edge", "chrome", "firefox", "brave", "opera")
BROWSER_LABELS = {
    "edge": "Microsoft Edge",
    "chrome": "Google Chrome",
    "firefox": "Mozilla Firefox",
    "brave": "Brave",
    "opera": "Opera",
}
MAX_COOKIES_TXT_BYTES = 2 * 1024 * 1024
_YOUTUBE_DOMAIN_RE = re.compile(r"(?:^|\.)(?:youtube\.com|google\.com|googleusercontent\.com|youtu\.be)$", re.I)


def serialize_youtube_session(mode: str, *, browser: str = "", cookies_txt: str = "") -> str:
    """校验并序列化 YouTube Music 会话配置，供 DPAPI 加密落盘。"""
    clean_mode = (mode or "").strip().lower()
    if clean_mode == "browser":
        clean_browser = (browser or "").strip().lower()
        if clean_browser not in SUPPORTED_BROWSERS:
            raise ValueError(f"不支持的浏览器类型，请选择：{', '.join(BROWSER_LABELS.values())}")
        return json.dumps({"mode": "browser", "browser": clean_browser}, ensure_ascii=False)

    if clean_mode == "cookies_txt":
        raw = (cookies_txt or "").replace("\r\n", "\n").strip()
        if not raw:
            raise ValueError("请粘贴或选择有效的 Netscape cookies.txt 内容")
        encoded = raw.encode("utf-8")
        if len(encoded) > MAX_COOKIES_TXT_BYTES:
            raise ValueError("cookies.txt 文件过大，请控制在不高于 2 MiB")
        valid_lines = 0
        has_yt_domain = False
        for line in raw.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) != 7:
                continue
            domain = parts[0].strip().lstrip(".")
            if domain and parts[5].strip():
                valid_lines += 1
                if _YOUTUBE_DOMAIN_RE.search(domain):
                    has_yt_domain = True
        if valid_lines == 0 or not has_yt_domain:
            raise ValueError("未能识别包含 YouTube / Google 域名的有效 Netscape cookies.txt 行")
        return json.dumps({"mode": "cookies_txt", "cookies_txt": raw + "\n"}, ensure_ascii=False)

    raise ValueError("请选择「读取本机浏览器」或「导入 cookies.txt」认证方式")


def parse_youtube_session(raw: str | None) -> dict[str, str] | None:
    """解析内存中的 YouTube Music 会话配置，无效时返回 None。"""
    if not raw or not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    mode = str(data.get("mode") or "")
    if mode == "browser":
        browser = str(data.get("browser") or "").lower()
        if browser in SUPPORTED_BROWSERS:
            return {"mode": "browser", "browser": browser}
    elif mode == "cookies_txt":
        text = str(data.get("cookies_txt") or "")
        if text.strip():
            return {"mode": "cookies_txt", "cookies_txt": text}
    return None


def youtube_display_label(config: dict[str, str] | None) -> str:
    """生成用于设置在界面展示的简短账号说明。"""
    if not config:
        return ""
    if config.get("mode") == "browser":
        return f"{BROWSER_LABELS.get(config['browser'], config['browser'])} 浏览器"
    if config.get("mode") == "cookies_txt":
        return "cookies.txt 会话"
    return ""


@contextmanager
def ytdlp_cookie_args(settings: "AppSettings | None") -> Iterator[list[str]]:
    """为 yt-dlp 生成安全受控的 Cookie CLI 参数，并在退出时销毁临时 cookies 文件。"""
    secret = getattr(settings, "_youtube_music_session", None) if settings is not None else None
    config = parse_youtube_session(secret.get_secret_value()) if secret is not None else None
    if not config:
        yield []
        return
    if config["mode"] == "browser":
        yield ["--cookies-from-browser", config["browser"]]
        return

    fd, temp_name = tempfile.mkstemp(prefix="ed-ytcookies-", suffix=".txt")
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(config["cookies_txt"])
        yield ["--cookies", str(temp_path)]
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass


async def verify_youtube_auth(
    raw_session: str,
    settings: "AppSettings",
    engine_manager: "EngineManager | None",
) -> tuple[bool, str, str]:
    """使用只读 yt-dlp 检测验证 YouTube Music 会话，返回 (是否有效, 展示名称, 提示详情)。"""
    from app.engines.manager import js_runtime_args, process_scope

    config = parse_youtube_session(raw_session)
    if not config:
        return False, "", "YouTube Music 会话格式无效，请重新配置"
    label = youtube_display_label(config)

    ytdlp_bin = engine_manager.find_binary("yt-dlp") if engine_manager is not None else None
    if ytdlp_bin is None:
        return True, label, "凭证格式校验通过，已保存；安装 yt-dlp 后将自动生效"

    proxy = settings.active_proxy_url
    temp_settings = settings.model_copy()
    from pydantic import SecretStr

    temp_settings._youtube_music_session = SecretStr(raw_session)
    resolver = engine_manager.find_binary if engine_manager is not None else (lambda _name: None)
    with ytdlp_cookie_args(temp_settings) as cookie_args:
        args = [
            str(ytdlp_bin),
            "--ignore-config",
            "--no-warnings",
            "--simulate",
            "--flat-playlist",
            "--playlist-items",
            "1",
            "--socket-timeout",
            "10",
            "--proxy",
            proxy,
            *js_runtime_args(resolver),
            *cookie_args,
            "--",
            "https://music.youtube.com/library",
        ]
        try:
            async with asyncio.timeout(20), process_scope(args, separate_stderr=True) as proc:
                stdout, stderr = await proc.communicate()
        except TimeoutError:
            return False, label, "连接 YouTube Music 超时，请检查代理后重试"
        except OSError:
            return False, label, "无法启动 yt-dlp 进行登录验证"

    out_text = (stdout or b"").decode("utf-8", errors="replace")
    err_text = (stderr or b"").decode("utf-8", errors="replace")
    combined = f"{err_text}\n{out_text}"
    if proc.returncode == 0:
        return True, label, "YouTube Music 登录状态有效"
    if re.search(r"Could not copy.*cookie|database is locked|Permission denied.*Cookies", combined, re.I):
        return False, label, f"无法读取 {label} 的 Cookie 数据库，请先完全关闭浏览器进程后重试，或改用「导入 cookies.txt」"
    if re.search(r"not signed in|sign in|cookies? (?:are|is) required|HTTP Error 401|HTTP Error 403", combined, re.I):
        return False, label, f"{label} 中未检测到有效的 Google / YouTube 登录状态，请先在浏览器登录后重试"
    if re.search(r"proxy|timed? out|connection refused|getaddrinfo|Unable to connect", combined, re.I):
        return False, label, "无法访问 YouTube Music，请检查代理设置后重试"
    return False, label, "未能确认 YouTube Music 登录状态，请检查浏览器登录情况或代理后重试"
