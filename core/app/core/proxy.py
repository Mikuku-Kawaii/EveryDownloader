"""读取系统当前启用的显式代理服务器地址。"""

import sys
from urllib.parse import SplitResult, urlsplit
from urllib.request import getproxies


def _server_url(value: str, default_scheme: str = "http") -> str:
    """补全系统省略的协议，并确认主机与端口可供 HTTP 客户端使用。"""
    if not value:
        return ""
    url = value if "://" in value else f"{default_scheme}://{value}"
    try:
        parts = urlsplit(url)
        if (parts.scheme in {"http", "https", "socks5", "socks5h"} and parts.hostname
                and parts.port != 0 and parts.path in ("", "/") and not parts.query and not parts.fragment):
            return url.rstrip("/")
    except ValueError:
        pass
    return ""


def _windows_server(value: str) -> str:
    """选取全局代理地址，或从分协议列表中优先取 HTTPS 目的站点的代理。"""
    servers = {}
    for entry in value.replace(";", " ").split():
        name, sep, server = entry.partition("=")
        if sep and "://" not in name:
            name = name.lower()
            servers[name] = _server_url(server, "socks5" if name == "socks" else "http")
        else:
            servers["all"] = _server_url(entry)
    return next((servers[key] for key in ("https", "http", "all", "socks") if servers.get(key)), "")


def system_proxy_url() -> str:
    """按当前用户的系统开关取地址，忽略 Windows 关闭代理后保留的旧端口。"""
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
                if not winreg.QueryValueEx(key, "ProxyEnable")[0]:
                    return ""
                value = winreg.QueryValueEx(key, "ProxyServer")[0]
        except OSError:
            return ""
        return _windows_server(value) if isinstance(value, str) else ""
    proxies = getproxies()
    return next((url for key in ("https", "http", "all") if (url := _server_url(proxies.get(key, "")))), "")


def display_address(url: str) -> str:
    """仅保留可展示的协议和服务器地址。"""
    if not url:
        return ""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc.rsplit('@', 1)[-1]}"


def _split_url(url: str) -> tuple[SplitResult, bool] | None:
    """解析带协议或省略协议（user:pass@host:port）的 URL，返回解析结果与原串是否含协议。"""
    stripped = url.strip()
    if not stripped:
        return None
    has_scheme = "://" in stripped
    candidate = stripped if has_scheme else f"http://{stripped}"
    try:
        return urlsplit(candidate), has_scheme
    except ValueError:
        return None


def has_credentials(url: str) -> bool:
    """判断代理或引擎服务 URL 是否包含用户名或密码凭证（兼容省略协议写法）。"""
    parsed = _split_url(url)
    if parsed is None:
        return False
    parts, _ = parsed
    return bool(parts.username or parts.password)


def mask_url(url: str) -> str:
    """对含凭证的 URL 进行密码掩码展示，保留原始协议（或无协议）与主机端口。"""
    parsed = _split_url(url)
    if parsed is None:
        return url
    parts, has_scheme = parsed
    if not (parts.username or parts.password):
        return url
    host_port = parts.netloc.rsplit("@", 1)[-1]
    masked_auth = f"{parts.username}:***" if parts.password is not None and parts.username else "***"
    path = parts.path or ""
    query = f"?{parts.query}" if parts.query else ""
    prefix = f"{parts.scheme}://" if has_scheme else ""
    return f"{prefix}{masked_auth}@{host_port}{path}{query}"
