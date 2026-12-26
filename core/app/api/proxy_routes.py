"""公网封面与图片安全代理路由（支持显式代理远端解析与 Fake-IP 识别）。"""

import asyncio
import importlib.util
import socket
import zlib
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
_IMAGE_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)
_TUN_FAKE_IP_NET = ip_network("198.18.0.0/15")
# Teredo 的前 32 位标识协议，后 32 位是服务器 IPv4。全零服务器无法路由。
_TEREDO_WITHOUT_SERVER = ip_network("2001::/64")

_HTTPS_UPGRADE_HOSTS = (
    "music.126.net",
    "y.gtimg.cn",
    "hdslb.com",
    "m.media-amazon.com",
    "image.tmdb.org",
    "static.tvmaze.com",
    "cdn-images.dzcdn.net",
    "bcbits.com",
    "yts.mx",
    "movies-api.accel.li",
)

_IMAGE_REFERERS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("hdslb.com", "bilibili.com"), "https://www.bilibili.com/"),
    (("mikanani.me", "mikanime.tv"), "https://mikanani.me/"),
    (("lain.bgm.tv", "bgm.tv", "chii.in"), "https://bgm.tv/"),
    (("doubanio.com",), "https://movie.douban.com/"),
    (("music.126.net",), "https://music.163.com/"),
    (("y.gtimg.cn",), "https://y.qq.com/"),
    (("dlsite.jp",), "https://www.dlsite.com/"),
    (("pic.weeabo0.xyz",), "https://japaneseasmr.com/"),
    (("nimg.jp", "nicovideo.jp"), "https://www.nicovideo.jp/"),
    (("vgmsite.com", "vgmtreasurechest.com", "khinsider.com"), "https://downloads.khinsider.com/"),
    (("bcbits.com",), "https://bandcamp.com/"),
    (("yts.mx",), "https://yts.mx/"),
)


def _normalize_image_url(url: httpx.URL) -> httpx.URL:
    """修正已知站点的大小写跳转陷阱并将支持 HTTPS 的封面链接统一升级为 HTTPS。"""
    host = url.raw_host.decode("ascii").rstrip(".").lower() if url.raw_host else ""
    if url.scheme == "https" and host in ("mikanime.tv", "mikanani.me") and url.path.lower().startswith("/images/bangumi/"):
        fixed_path = "/images/Bangumi/" + url.path[len("/images/bangumi/"):]
        return url.copy_with(host="mikanani.me", path=fixed_path)
    if url.scheme == "http" and any(host == domain or host.endswith("." + domain) for domain in _HTTPS_UPGRADE_HOSTS):
        return url.copy_with(scheme="https", port=None)
    return url


def _referer_for_host(host: str) -> str | None:
    """按图片宿主域名返回防盗链所需 Referer。"""
    lowered = host.lower()
    for domains, referer in _IMAGE_REFERERS:
        if any(lowered == domain or lowered.endswith("." + domain) for domain in domains):
            return referer
    return None


def _sniff_image_type(head: bytes) -> str | None:
    """根据文件魔数识别上游声明为 octet-stream 的常见图片格式。"""
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(head) >= 12 and head[4:8] == b"ftyp" and head[8:12] in (b"avif", b"avis", b"mif1"):
        return "image/avif"
    return None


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


async def _read_bounded_image(upstream: httpx.Response, encoding: str) -> bytes:
    """按严格 8 MiB 输出预算流式读取或增量解压图片响应，拒绝不支持编码与解压炸弹。"""
    if encoding in ("", "identity"):
        data = bytearray()
        async for chunk in upstream.aiter_raw():
            if len(data) + len(chunk) > _IMAGE_MAX_BYTES:
                raise ApiError(413, "IMAGE_TOO_LARGE", "图片大小超过 8 MiB")
            data.extend(chunk)
        return bytes(data)

    if encoding == "br":
        if importlib.util.find_spec("brotli") is None and importlib.util.find_spec("brotlicffi") is None:
            raise ApiError(502, "INVALID_IMAGE_ENCODING", "远端返回了不支持的图片传输编码")
        mod_name = "brotli" if importlib.util.find_spec("brotli") is not None else "brotlicffi"
        br_mod = __import__(mod_name)
        decompressor = br_mod.Decompressor()
        data = bytearray()
        try:
            async for chunk in upstream.aiter_raw():
                out = decompressor.process(chunk)
                if len(data) + len(out) > _IMAGE_MAX_BYTES:
                    raise ApiError(413, "IMAGE_TOO_LARGE", "图片大小超过 8 MiB")
                data.extend(out)
        except Exception as exc:
            if isinstance(exc, ApiError):
                raise
            raise ApiError(502, "INVALID_IMAGE_ENCODING", "图片 Brotli 解压失败") from exc
        return bytes(data)

    if encoding in ("gzip", "deflate"):
        wbits = 16 + zlib.MAX_WBITS if encoding == "gzip" else zlib.MAX_WBITS
        decomp = zlib.decompressobj(wbits)
        data = bytearray()
        tried_raw_deflate = False
        try:
            async for chunk in upstream.aiter_raw():
                if not chunk:
                    continue
                remaining = _IMAGE_MAX_BYTES - len(data)
                try:
                    out = decomp.decompress(chunk, remaining + 1)
                except zlib.error:
                    if encoding == "deflate" and not tried_raw_deflate and len(data) == 0:
                        tried_raw_deflate = True
                        decomp = zlib.decompressobj(-zlib.MAX_WBITS)
                        out = decomp.decompress(chunk, remaining + 1)
                    else:
                        raise
                if len(out) > remaining or decomp.unconsumed_tail:
                    raise ApiError(413, "IMAGE_TOO_LARGE", "图片大小超过 8 MiB")
                data.extend(out)
            remaining = _IMAGE_MAX_BYTES - len(data)
            tail = decomp.flush(remaining + 1)
            if len(tail) > remaining:
                raise ApiError(413, "IMAGE_TOO_LARGE", "图片大小超过 8 MiB")
            data.extend(tail)
        except zlib.error as exc:
            raise ApiError(502, "INVALID_IMAGE_ENCODING", "图片压缩流解码失败") from exc
        return bytes(data)

    raise ApiError(502, "INVALID_IMAGE_ENCODING", "远端返回了不支持的图片传输编码")


async def _fetch_image(url: httpx.URL, settings: AppSettings) -> tuple[bytes, str]:
    """逐跳检查目标，使用已校验的域名或固定 IP 下载受大小限制的图片。"""
    proxy_url = settings.active_proxy_url
    proxy_scheme = httpx.URL(proxy_url).scheme.lower() if proxy_url else ""
    has_explicit_proxy = proxy_scheme in ("http", "https", "socks5", "socks5h")
    url = _normalize_image_url(url)

    for _ in range(6):
        url = _normalize_image_url(url)
        address, keep_domain = await _public_image_address(url, has_proxy=has_explicit_proxy)
        host = url.raw_host.decode("ascii").rstrip(".")
        headers = {"Accept": _IMAGE_ACCEPT, "Accept-Encoding": "identity", "User-Agent": _IMAGE_USER_AGENT}
        if referer := _referer_for_host(host):
            headers["Referer"] = referer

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
        async with build_http_client(settings, timeout=10.0) as client, client.stream(
            "GET", request_url, headers=headers, extensions=extensions, follow_redirects=False,
        ) as upstream:
            if upstream.has_redirect_location:
                url = _normalize_image_url(url.join(upstream.headers["location"]))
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
            is_octet = media_type in ("", "application/octet-stream", "binary/octet-stream")
            if not media_type.startswith("image/") and not is_octet:
                raise ApiError(415, "INVALID_IMAGE_TYPE", "远端响应不是图片")
            encoding = upstream.headers.get("content-encoding", "").strip().lower()
            payload = await _read_bounded_image(upstream, encoding)
            if is_octet:
                sniffed = _sniff_image_type(payload[:16])
                if not sniffed:
                    raise ApiError(415, "INVALID_IMAGE_TYPE", "远端响应不是图片")
                media_type = sniffed
            return payload, media_type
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
            async with asyncio.timeout(15):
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
