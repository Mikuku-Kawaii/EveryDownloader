"""读取系统当前启用的显式代理服务器地址。"""

import sys
from urllib.parse import urlsplit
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
