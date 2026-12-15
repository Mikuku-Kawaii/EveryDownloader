"""公网封面与图片安全代理路由（支持显式代理远端解析与 Fake-IP 识别）。"""

import asyncio
import socket
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from time import monotonic
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Header, Query, Request, Response

from app.api.deps import ApiError, ApiServices, Services
from app.core.cache import api_cache_key
from app.core.models import AppSettings
from app.engines.manager import finish
from app.providers import build_http_client

proxy_router = APIRouter()

_IMAGE_MAX_BYTES = 8 * 1024 * 1024
_IMAGE_ACCEPT = "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"
_TUN_FAKE_IP_NET = ip_network("198.18.0.0/15")
# Teredo 的前 32 位标识协议，后 32 位是服务器 IPv4。全零服务器无法路由。
_TEREDO_WITHOUT_SERVER = ip_network("2001::/64")


async def _public_image_address(url: httpx.URL, *, has_proxy: bool = False) -> tuple[str | None, bool]:
    """校验图片地址与 SSRF 边界，返回固定 IP 或是否保持原域名交给代理/TUN 解析。"""
    host = url.raw_host.decode("ascii").rstrip(".")
    if url.scheme not in ("http", "https") or not host or url.userinfo or "%" in host:
        raise ApiError(400, "INVALID_IMAGE_URL", "图片地址必须是无凭据的 HTTP 或 HTTPS URL")
    mikan_poster = (
        url.scheme == "https"
        and url.port in (None, 443)
        and host in ("mikanani.me", "mikanime.tv")
        and url.path.startswith("/images/Bangumi/")
    )
    is_literal_ip = True
    try:
        addresses = [ip_address(host)]
    except ValueError:
        is_literal_ip = False
        if "." not in host or host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".home.arpa")):
            raise ApiError(403, "IMAGE_HOST_FORBIDDEN", "图片地址必须指向公网")
        try:
            records = await asyncio.get_running_loop().getaddrinfo(
                host + ".", url.port or (443 if url.scheme == "https" else 80), type=socket.SOCK_STREAM,
            )
            addresses = [ip_address(record[4][0]) for record in records]
        except (OSError, ValueError) as exc:
            if has_proxy:
                # 常规 HTTP/SOCKS5 代理场景下本地 DNS 可能被污染或无法解析外网域名，安全校验通过后交给代理远端解析。
                return None, True
            raise ApiError(502, "IMAGE_DNS_FAILED", "无法解析图片服务器地址") from exc

    # Mikan 有时同时返回有效的 A 记录和缺少服务器的 Teredo AAAA。
    # 仅移除这个不可路由候选，其余记录仍逐个校验，并固定连接选出的 IPv4。
    pin_ipv4 = False
    if mikan_poster and any(isinstance(addr, IPv4Address) for addr in addresses):
        candidates = [addr for addr in addresses if addr not in _TEREDO_WITHOUT_SERVER]
        pin_ipv4 = len(candidates) < len(addresses)
        addresses = candidates

    public_addresses = []
    fake_ip_addresses = []
    for address in addresses:
        if isinstance(address, IPv6Address):
            if address.scope_id or address.is_site_local or address.sixtofour:
                raise ApiError(403, "IMAGE_HOST_FORBIDDEN", "图片地址必须指向公网")
            address = address.ipv4_mapped or address
        # 合法公网域名在本机 TUN 代理（Clash/Mihomo/Sing-box）下会解析到 RFC 2544 Fake-IP 段 198.18.0.0/15；
        # 裸 IP 字面量访问该网段仍严格拒绝，且任意真实私网/回环/链路本地记录均直接拒绝。
        if not is_literal_ip and isinstance(address, IPv4Address) and address in _TUN_FAKE_IP_NET:
            fake_ip_addresses.append(address)
            continue
        if not address.is_global or address.is_multicast or address.is_reserved:
            raise ApiError(403, "IMAGE_HOST_FORBIDDEN", "图片地址必须指向公网")
        public_addresses.append(address)

    if fake_ip_addresses:
        return str(fake_ip_addresses[0]), not pin_ipv4
    if not public_addresses:
        raise ApiError(502, "IMAGE_DNS_FAILED", "无法解析图片服务器地址")
    if has_proxy and not is_literal_ip:
        # 启用显式 HTTP/SOCKS5 代理且未命中 Fake-IP 时，保留原域名交由代理远端解析，防止本地污染 IP 导致 TLS 失败。
        return None, True
    return str(min(public_addresses, key=lambda address: address.version)), False


async def _fetch_image(url: httpx.URL, settings: AppSettings) -> tuple[bytes, str]:
    """逐跳检查目标，使用已校验的域名或固定 IP 下载受大小限制的图片。"""
    proxy_url = settings.active_proxy_url
    proxy_scheme = httpx.URL(proxy_url).scheme.lower() if proxy_url else ""
    has_explicit_proxy = proxy_scheme in ("http", "https", "socks5", "socks5h")

    for _ in range(6):
        address, keep_domain = await _public_image_address(url, has_proxy=has_explicit_proxy)
        host = url.raw_host.decode("ascii").rstrip(".")
        headers = {"Accept": _IMAGE_ACCEPT, "Accept-Encoding": "identity"}
        if any(host == domain or host.endswith("." + domain) for domain in ("hdslb.com", "bilibili.com")):
            headers["Referer"] = "https://www.bilibili.com/"
        elif any(host == domain or host.endswith("." + domain) for domain in ("mikanani.me", "mikanime.tv")):
            headers["Referer"] = "https://mikanani.me/"

        if keep_domain:
            request_url = url
            extensions: dict[str, Any] = {}
        else:
            assert address is not None
            headers["Host"] = url.netloc.decode("ascii")
            request_url = url.copy_with(host=address)

            async def tunnel_sni(event: str, info: dict) -> None:
                """在 HTTP 代理隧道内按原始域名校验证书。"""
                if event == "proxy.start_tls.started":
                    info["server_hostname"] = host

            if proxy_scheme in ("http", "https"):
                extensions = {"trace": tunnel_sni}
            else:
                extensions = {"sni_hostname": host}

        # 每跳独立建连，避免同一 IP 上的多个域名共用已建立的 TLS 会话。
        async with build_http_client(settings, timeout=8.0) as client, client.stream(
            "GET", request_url, headers=headers, extensions=extensions, follow_redirects=False,
        ) as upstream:
            if upstream.has_redirect_location:
                url = url.join(upstream.headers["location"])
                continue
            upstream.raise_for_status()
            declared_size = upstream.headers.get("content-length")
            if declared_size:
                try:
                    if int(declared_size) > _IMAGE_MAX_BYTES:
                        raise ApiError(413, "IMAGE_TOO_LARGE", "图片大小超过 8 MiB")
                except ValueError:
                    pass
            media_type = upstream.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if not media_type.startswith("image/"):
                raise ApiError(415, "INVALID_IMAGE_TYPE", "远端响应不是图片")
            if upstream.headers.get("content-encoding", "identity").strip().lower() != "identity":
                raise ApiError(502, "INVALID_IMAGE_ENCODING", "远端返回了不支持的图片传输编码")
            data = bytearray()
            async for chunk in upstream.aiter_bytes():
                if len(data) + len(chunk) > _IMAGE_MAX_BYTES:
                    raise ApiError(413, "IMAGE_TOO_LARGE", "图片大小超过 8 MiB")
                data.extend(chunk)
            return bytes(data), media_type
    raise ApiError(502, "IMAGE_REDIRECT_LIMIT", "图片服务器重定向次数过多")


@proxy_router.get("/api/proxy/image", name="image_proxy")
async def image_proxy(
    services: Services,
    url: str,
    token: Annotated[str | None, Query()] = None,
    header_token: Annotated[str | None, Header(alias="X-ED-Token")] = None,
) -> Response:
    """使用会话 Token 鉴权后返回公网图片，允许 img 标签通过查询参数鉴权。"""
    if not services.token_matches(header_token or token):
        raise ApiError(401, "UNAUTHORIZED", "会话 Token 无效或缺失")

    cache = services.image_disk_cache
    generation = cache.generation
    browser_ttl = 86400
    cached = await asyncio.to_thread(cache.get, url, now_monotonic=monotonic())
    if cached is not None:
        data, media_type = cached
    else:
        settings = await services.db.get_settings()
        key = api_cache_key(settings, url, generation)

        async def fetch():
            """同一张图首次加载、详情页及短暂重试共用一次下载。"""
            available = await asyncio.to_thread(cache.get, url, now_monotonic=monotonic())
            if available is not None:
                return available
            async with asyncio.timeout(12):
                data, media_type = await _fetch_image(httpx.URL(url), settings)
            await finish(asyncio.to_thread(
                cache.put, url, data, media_type, now_monotonic=monotonic(), generation=generation,
            ))
            return data, media_type

        def finished(task):
            """及时移除已完成的下载，包括所有视图已离开的情况。"""
            services.image_loads.pop(key, None)
            if not task.cancelled():
                task.exception()

        pending = services.image_loads.get(key)
        if pending is None:
            pending = services.image_loads[key] = asyncio.create_task(fetch())
            pending.add_done_callback(finished)
        try:
            data, media_type = await asyncio.shield(pending)
        except (httpx.InvalidURL, ValueError) as exc:
            raise ApiError(400, "INVALID_IMAGE_URL", "图片地址无效") from exc
        except (httpx.HTTPError, TimeoutError, ApiError) as exc:
            transient = not isinstance(exc, (ApiError, httpx.HTTPStatusError)) or (
                exc.status_code >= 500 if isinstance(exc, ApiError) else exc.response.status_code >= 500
            )
            old = await asyncio.to_thread(cache.get, url, now_monotonic=monotonic(), stale_if_error=True) if transient else None
            if old is None:
                if isinstance(exc, ApiError):
                    raise
                raise ApiError(502, "IMAGE_FETCH_FAILED", "图片请求失败，请检查网络或代理") from exc
            data, media_type = old
            browser_ttl = 60
    return Response(data, media_type=media_type, headers={
        "Cache-Control": f"public, max-age={browser_ttl}",
        "Content-Security-Policy": "sandbox; default-src 'none'",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    })


def _proxied_cover(request: Request, services: ApiServices, url: str) -> str:
    """为直接读取 API 封面字段的桌面图片组件生成本地代理地址，避免重复包装。"""
    if url.startswith("/api/proxy/image") or "/api/proxy/image?" in url:
        return url
    proxy_url = request.url_for("image_proxy").include_query_params(url=url)
    if services.session_token:
        proxy_url = proxy_url.include_query_params(token=services.session_token)
    return str(proxy_url)
