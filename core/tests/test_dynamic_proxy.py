"""验证系统代理在运行时换端口和关闭时的实际请求路径。"""

import asyncio
import sys
from contextlib import AsyncExitStack, nullcontext

import httpx
import pytest

from app.config import Settings
from app.core import proxy
from app.core.models import AppSettings, EngineType, MediaCategory, MediaItem, ProviderHealth
from app.main import create_app
from app.providers import build_http_client


@pytest.mark.skipif(sys.platform != "win32", reason="验证 Windows 系统代理开关")
def test_windows_proxy_switch_and_address(monkeypatch):
    """系统关闭后忽略残留地址，分协议地址保留端口、协议和认证信息。"""
    import winreg

    values = {"ProxyEnable": 0, "ProxyServer": "127.0.0.1:14522"}
    monkeypatch.setattr(winreg, "OpenKey", lambda *args: nullcontext())
    monkeypatch.setattr(winreg, "QueryValueEx", lambda key, name: (values[name], None))
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1234")
    assert proxy.system_proxy_url() == ""
    values["ProxyEnable"] = 1
    assert proxy.system_proxy_url() == "http://127.0.0.1:14522"
    values["ProxyServer"] = "http=127.0.0.1:1080;https=socks5://test:pass@[::1]:1081"
    assert proxy.system_proxy_url() == "socks5://test:pass@[::1]:1081"
    assert proxy.display_address(proxy.system_proxy_url()) == "socks5://[::1]:1081"
    values["ProxyServer"] = "http=127.0.0.1:1080;https=127.0.0.1:1082"
    assert proxy.system_proxy_url() == "http://127.0.0.1:1082"
    values["ProxyEnable"] = 0
    assert proxy.system_proxy_url() == ""


@pytest.mark.asyncio
async def test_search_follows_changed_proxy_without_restart(tmp_path, monkeypatch):
    """用真实 HTTP 连接核对两次换路、缓存、直连与手动地址的持久化。"""
    seen = []
    async with AsyncExitStack() as stack:
        async def server(label):
            """在独立本机端口返回来源标签，记录实际经过的连接。"""
            async def reply(reader, writer):
                """响应直连或 HTTP 转发代理收到的请求。"""
                try:
                    await reader.readuntil(b"\r\n\r\n")
                    body = label.encode()
                    writer.write(f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
                    await writer.drain()
                    seen.append(label)
                finally:
                    writer.close()
                    await writer.wait_closed()

            listener = await stack.enter_async_context(await asyncio.start_server(reply, "127.0.0.1", 0))
            return f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}"

        origin = await server("direct")
        first = await server("first")
        second = await server("second")
        current = first
        monkeypatch.setattr(proxy, "system_proxy_url", lambda: current)
        app = create_app(Settings(data_dir=tmp_path))
        await stack.enter_async_context(app.router.lifespan_context(app))
        api = await stack.enter_async_context(httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://app"))

        async def search(q, filters, page, settings):
            """经实际媒体 HTTP 客户端请求测试来源。"""
            async with build_http_client(settings) as client:
                response = await client.get(origin)
            item = MediaItem(id="1", title=response.text, provider="tpb", category=MediaCategory.MOVIE,
                             preferred_engine=EngineType.ARIA2)
            return [item], ProviderHealth(ok=True, count=1)

        monkeypatch.setattr(app.state.services.providers.get("tpb"), "search", search)

        async def title():
            """从正常搜索入口读取同一缓存键，不主动刷新。"""
            res = await api.get("/api/search", params={"category": "movie", "provider": "tpb"})
            return res.raise_for_status().json()["items"][0]["title"]

        (await api.put("/api/settings", json={"proxy_enabled": True, "proxy_follow_system": True, "proxy_url": first})).raise_for_status()
        assert await title() == await title() == "first"
        assert seen == ["first"]
        current = second
        assert (await api.get("/api/settings/system-proxy")).json() == {"address": second}
        assert await title() == "second"
        current = ""
        assert (await api.get("/api/settings/system-proxy")).json() == {"address": ""}
        assert await title() == "direct"
        assert seen == ["first", "second", "direct"]
        assert (await api.get("/api/settings")).json()["proxy_url"] == first
        current = second
        (await api.put("/api/settings", json={"proxy_follow_system": False})).raise_for_status()
        assert await title() == "first"
        (await api.put("/api/settings", json={"proxy_enabled": False})).raise_for_status()
        assert await title() == "direct"


def test_legacy_proxy_modes_ignore_system(monkeypatch):
    """没有新字段的旧设置继续使用用户选定的手动地址或直连。"""
    monkeypatch.setattr(proxy, "system_proxy_url", lambda: pytest.fail("旧配置不应探测系统代理"))
    raw = {"proxy_enabled": True, "proxy_url": "http://127.0.0.1:7890"}
    assert AppSettings.model_validate(raw).active_proxy_url == raw["proxy_url"]
    assert AppSettings.model_validate({**raw, "proxy_enabled": False}).active_proxy_url == ""
