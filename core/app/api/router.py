"""按前后端契约提供本地 REST API 和任务 WebSocket。"""

import asyncio
import logging
import socket
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from contextlib import nullcontext
from dataclasses import dataclass, field
from hmac import compare_digest
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from time import monotonic
from typing import Annotated, Any, Literal, TypeVar
from uuid import uuid4

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request, Response, WebSocket
from pydantic import BaseModel
from starlette.websockets import WebSocketDisconnect

from app import __version__
from app.core import proxy
from app.core.cache import ApiResponseCache, DiskImageCache, api_cache_key
from app.core.models import (
    AppSettings,
    AsmrWorkDetail,
    AudioSubtype,
    CreateRssRequest,
    CreateTaskRequest,
    DownloadTask,
    EngineCheckUpdatesResponse,
    EngineListResponse,
    EngineStatus,
    EngineType,
    EngineUpdateResponse,
    HealthResponse,
    MediaCategory,
    MovieMeta,
    ProviderHealth,
    RssListResponse,
    RssSubscription,
    RssSyncResponse,
    SearchResponse,
    SniffRequest,
    SniffResponse,
    StreamParseRequest,
    StreamParseResult,
    SubtitleSearchResponse,
    TasksResponse,
    UpdateRssRequest,
)
from app.core.orchestrator import TaskOrchestrator
from app.core.rss_scheduler import RssScheduler
from app.db import Database
from app.engines.base import EngineError, EngineRegistry
from app.engines.manager import EngineManager, finish
from app.providers import BaseProvider, ProviderRegistry, build_http_client
from app.providers.movie import search_all_subtitles
from app.providers.movie.search import MovieLookup
from app.providers.movie.tmdb import movie_query_parts, needs_movie_alias
from app.providers.torrent_feeds import bt_hash

logger = logging.getLogger(__name__)

RssSync = Callable[[AppSettings, Database, TaskOrchestrator], Awaitable[RssSyncResponse]]
_Item = TypeVar("_Item")
_IMAGE_MAX_BYTES = 8 * 1024 * 1024
_IMAGE_ACCEPT = "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"
_TUN_FAKE_IP_NET = ip_network("198.18.0.0/15")
# Teredo 的前 32 位标识协议，后 32 位是服务器 IPv4。全零服务器无法路由。
_TEREDO_WITHOUT_SERVER = ip_network("2001::/64")


class ApiError(HTTPException):
    """附有稳定错误代码的 REST 错误。"""

    def __init__(self, status_code: int, code: str, detail: str) -> None:
        super().__init__(status_code, detail)
        self.code = code


class EngineInstallAllResponse(EngineListResponse):
    """基础引擎的批量安装回执。"""

    ok: bool
    installed: list[str]
    failed: dict[str, str]
    message: str


class EngineConfigureRequest(BaseModel):
    """引擎局部设置及本次操作选项。"""

    settings_patch: dict[str, Any]
    set_as_default_bt: bool = False
    test_connection: bool = True


class EngineConfigureResponse(BaseModel):
    """返回保存后的设置、引擎状态和连通性结果。"""

    ok: bool
    connected: bool
    engine: EngineStatus
    settings: AppSettings
    message: str


@dataclass(slots=True)
class ApiServices:
    """REST 与 WebSocket 共用的服务依赖。"""

    db: Database
    orchestrator: TaskOrchestrator
    providers: ProviderRegistry
    engines: EngineRegistry
    session_token: str
    started_at: float
    rss_sync: RssSync | None = None
    on_shutdown: Callable[[], None] | None = None
    engine_manager: EngineManager | None = None
    rss_scheduler: RssScheduler | None = None
    use_default_subtitles: bool = False
    image_cache: OrderedDict[str, tuple[float, bytes, str]] = field(default_factory=OrderedDict)
    image_disk_cache: DiskImageCache = field(init=False)
    image_loads: dict[tuple, asyncio.Task] = field(default_factory=dict)
    music_login_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    music_challenge: tuple[str, str, float] | None = field(default=None, repr=False)
    api_cache: ApiResponseCache[BaseModel] = field(default_factory=ApiResponseCache)
    startup_bangumi_key: tuple[Hashable, ...] | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        """将图片缓存放在当前数据库旁，共用应用生命周期。"""
        self.image_disk_cache = DiskImageCache(self.db.path.parent / "cache" / "images", memory=self.image_cache)

    def token_matches(self, token: str | None) -> bool:
        """空 Token 对应开发模式，其余模式校验会话 Token。"""
        return not self.session_token or (
            token is not None and compare_digest(token.encode("utf-8"), self.session_token.encode("utf-8"))
        )

    async def stop_image_loads(self) -> None:
        """退出时收回脱离页面后仍在共用的封面下载，等待已开始的缓存写入结束。"""
        tasks = list(self.image_loads.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def shutdown(self) -> None:
        """停止下载并通知 Sidecar 退出。"""
        try:
            await self.orchestrator.shutdown()
        finally:
            if self.on_shutdown is not None:
                self.on_shutdown()


def get_services(request: Request) -> ApiServices:
    """获取应用生命周期内的服务依赖。"""
    return request.app.state.services


Services = Annotated[ApiServices, Depends(get_services)]


async def require_token(
    services: Services, token: Annotated[str | None, Header(alias="X-ED-Token")] = None
) -> None:
    """拒绝会话 Token 缺失或校验失败的 REST 请求。"""
    if not services.token_matches(token):
        raise ApiError(401, "UNAUTHORIZED", "会话 Token 无效或缺失")


router = APIRouter()
api = APIRouter(prefix="/api", dependencies=[Depends(require_token)])


async def _public_image_address(url: httpx.URL) -> tuple[str, bool]:
    """校验图片地址和所用地址族的全部记录，返回连接目标及是否需要按域名路由。"""
    host = url.raw_host.decode("ascii").rstrip(".")
    if url.scheme not in ("http", "https") or not host or url.userinfo or "%" in host:
        raise ApiError(400, "INVALID_IMAGE_URL", "图片地址必须是无凭据的 HTTP 或 HTTPS URL")
    mikan_poster = (url.scheme == "https" and url.port in (None, 443)
                    and host in ("mikanani.me", "mikanime.tv") and url.path.startswith("/images/Bangumi/"))
    is_literal_ip = True
    try:
        addresses = [ip_address(host)]
    except ValueError:
        is_literal_ip = False
        if "." not in host or host.endswith((".localhost", ".local", ".internal", ".home.arpa")):
            raise ApiError(403, "IMAGE_HOST_FORBIDDEN", "图片地址必须指向公网")
        try:
            records = await asyncio.get_running_loop().getaddrinfo(
                host + ".", url.port or (443 if url.scheme == "https" else 80), type=socket.SOCK_STREAM,
            )
            addresses = [ip_address(record[4][0]) for record in records]
        except (OSError, ValueError) as exc:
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
    return str(min(public_addresses, key=lambda address: address.version)), False


async def _fetch_image(url: httpx.URL, settings: AppSettings) -> tuple[bytes, str]:
    """逐跳检查目标，用固定 IP（或 TUN Fake-IP 下的已校验域名）下载受大小限制的图片。"""
    proxy = settings.active_proxy_url
    for _ in range(6):
        address, via_fake_ip = await _public_image_address(url)
        host = url.raw_host.decode("ascii").rstrip(".")
        headers = {"Accept": _IMAGE_ACCEPT, "Accept-Encoding": "identity"}
        if any(host == domain or host.endswith("." + domain) for domain in ("hdslb.com", "bilibili.com")):
            headers["Referer"] = "https://www.bilibili.com/"
        elif any(host == domain or host.endswith("." + domain) for domain in ("mikanani.me", "mikanime.tv")):
            headers["Referer"] = "https://mikanani.me/"

        if via_fake_ip:
            # 本机 DNS 返回 TUN Fake-IP（198.18.0.0/15）时保持已校验公网域名发包，
            # 让本机 TUN 或系统 HTTP 代理正确完成 TLS SNI 与域名路由，并继续逐跳校验重定向。
            request_url = url
            extensions: dict[str, Any] = {}
        else:
            headers["Host"] = url.netloc.decode("ascii")
            request_url = url.copy_with(host=address)

            async def tunnel_sni(event: str, info: dict) -> None:
                """在 HTTP 代理隧道内按原始域名校验证书。"""
                if event == "proxy.start_tls.started":
                    info["server_hostname"] = host

            if proxy and httpx.URL(proxy).scheme in ("http", "https"):
                # HTTP CONNECT 的 TLS 握手不读取 sni_hostname 扩展。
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
            if declared_size and int(declared_size) > _IMAGE_MAX_BYTES:
                raise ApiError(413, "IMAGE_TOO_LARGE", "图片大小超过 8 MiB")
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


@router.get("/api/proxy/image", name="image_proxy")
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
                exc.status_code >= 500 if isinstance(exc, ApiError) else exc.response.status_code >= 500)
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
    """为直接读取 API 封面字段的桌面图片组件生成本地地址。"""
    proxy_url = request.url_for("image_proxy").include_query_params(url=url)
    if services.session_token:
        proxy_url = proxy_url.include_query_params(token=services.session_token)
    return str(proxy_url)


@api.get("/health")
async def health(services: Services) -> HealthResponse:
    """查询 Sidecar 运行状态和磁盘空间。"""
    summary = await services.orchestrator.get_summary()
    return HealthResponse(
        version=__version__,
        uptime_sec=round(monotonic() - services.started_at, 3),
        free_disk_bytes=summary.free_disk_bytes,
        free_disk_text=summary.free_disk_text,
    )


@api.post("/system/shutdown")
async def shutdown(services: Services, background: BackgroundTasks) -> dict[str, bool]:
    """先返回关闭回执，再停止任务和 Sidecar。"""
    background.add_task(services.shutdown)
    return {"ok": True}


@api.post("/sniff")
async def sniff(body: SniffRequest, services: Services) -> SniffResponse:
    """识别剪贴板文本中的媒体链接。"""
    sniffer = services.providers.stream_sniffer
    if sniffer is None:
        return SniffResponse(matched=False)
    return await sniffer.sniff(body.text, await services.db.get_settings())


def _read_windows_clipboard_text() -> str:
    """使用 Win32 API 零开销读取当前系统剪贴板的纯文本内容。"""
    import ctypes
    import sys

    if sys.platform != "win32":
        return ""
    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_int
    user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
    user32.IsClipboardFormatAvailable.restype = ctypes.c_int
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = ctypes.c_int
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_int

    if not user32.OpenClipboard(None):
        return ""
    try:
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ""
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            text = ctypes.wstring_at(ptr)
            # 限制单次返回长度防止剪贴板超大文本拖慢嗅探
            return text[:8192] if text else ""
        finally:
            kernel32.GlobalUnlock(handle)
    except Exception:
        return ""
    finally:
        user32.CloseClipboard()


@api.get("/system/clipboard")
async def read_system_clipboard() -> dict[str, str]:
    """读取本机剪贴板纯文本，供桌面端自动/手动抓取链接。"""
    text = await asyncio.to_thread(_read_windows_clipboard_text)
    return {"text": text}


async def _query_provider(
    name: str, query: Awaitable[tuple[list[_Item], ProviderHealth]]
) -> tuple[list[_Item], ProviderHealth]:
    """保留单个数据源的失败回执，让其他数据源仍可返回结果。"""
    try:
        return await query
    except Exception:
        logger.exception("查询数据源失败：%s", name)
        return [], ProviderHealth(ok=False, message="数据源查询失败，请检查网络、Cookie 或代理设置")


async def _search_source(
    services: Services, source: BaseProvider, q: str, filters: dict[str, Any], page: int,
    settings: AppSettings, refresh: bool,
) -> SearchResponse:
    """单源和聚合视图共用该来源的一页数据，也共用尚未完成的查询。"""
    key = api_cache_key(
        settings, source.name, id(source), q, page, *filters.values(),
        settings._music_revision if source.name == "netease" else "",
        provider_settings=(settings.slskd_url, settings.slskd_api_key)
        if filters["category"] == MediaCategory.AUDIO else (settings.tmdb_api_key,),
    )
    cached = None if refresh else services.api_cache.get("search", key)
    if isinstance(cached, SearchResponse):
        return cached

    async def load() -> tuple[SearchResponse, int]:
        """仅缓存这个来源的回执，失败来源使用较短有效期。"""
        source_filters = filters.copy()
        if refresh:
            source_filters["refresh"] = True
        if q and filters["category"] == MediaCategory.MOVIE:
            title, _ = movie_query_parts(q)
            meta = await _cached_movie_meta(services, q, settings, refresh) if needs_movie_alias(title) else None
            lookup = MovieLookup.from_query(q, meta)
            items, status = await _query_provider(source.name, lookup.search(source, source_filters, page, settings))
        else:
            items, status = await _query_provider(source.name, source.search(q, source_filters, page, settings))
            if filters["category"] == MediaCategory.AUDIO and filters["subtype"] in (AudioSubtype.SINGLE, AudioSubtype.OST):
                items = [item for item in items if item.subtype == filters["subtype"]]
                status = status.model_copy(update={"count": len(items)})
        for item in items:
            if info := bt_hash(item.download_payload.magnet):
                item.metadata.info_hash = info
        response = SearchResponse(
            items=items, total=len(items), page=page, is_fallback=not status.ok,
            provider_status={source.name: status},
        )
        return response, 300 if items and status.ok else 30

    return await asyncio.shield(services.api_cache.refresh("search", key, load))


@api.get("/search")
async def search(
    request: Request,
    services: Services,
    category: Literal[MediaCategory.ANIME, MediaCategory.MOVIE, MediaCategory.AUDIO],
    subtype: AudioSubtype | None = None,
    provider: str = "all",
    q: str = "",
    day: str | None = None,
    quality: str | None = None,
    genre: str | None = None,
    subtitle_lang: str | None = None,
    sort: str | None = None,
    min_seeders: Annotated[int | None, Query(ge=0)] = None,
    has_lrc_only: bool | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    refresh: bool = False,
) -> SearchResponse:
    """按分类搜索媒体数据源，支持穿透缓存实时刷新。"""
    filters = {
        "category": category, "subtype": subtype, "day": day, "quality": quality, "genre": genre,
        "subtitle_lang": subtitle_lang, "sort": sort, "min_seeders": min_seeders,
        "has_lrc_only": has_lrc_only,
    }
    if provider == "all":
        sources = services.providers.for_category(category)
    else:
        selected = services.providers.get(provider)
        sources = [selected] if selected is not None and category in selected.supported_categories else []
    settings = await services.db.get_settings()
    if not sources and provider != "all":
        return SearchResponse(
            page=page, is_fallback=True,
            provider_status={provider: ProviderHealth(ok=False, message="当前分类暂无此数据源")},
        )
    results = await asyncio.gather(*(
        _search_source(services, source, q.strip(), filters, page, settings, refresh) for source in sources
    ))
    live_items = (
        provider == "all" and subtype != AudioSubtype.ASMR
        and any(result.items and not result.is_fallback for result in results)
    )
    visible = [result for result in results if not result.is_fallback] if live_items else results
    items = []
    seen = set()
    for result in visible:
        for item in result.items:
            identity = getattr(item.metadata, "info_hash", None) or item.download_payload.torrent_url or item.id
            if identity in seen:
                continue
            seen.add(identity)
            if item.cover_url:
                item = item.model_copy(update={"cover_url": _proxied_cover(request, services, item.cover_url)})
            items.append(item)
    if q.strip() and category == MediaCategory.MOVIE and sort in (None, "相关度"):
        items.sort(key=lambda item: getattr(item.metadata, "search_relevance", 0), reverse=True)
    statuses = {name: status for result in results for name, status in result.provider_status.items()}
    return SearchResponse(
        items=items, total=len(items), page=page,
        is_fallback=not statuses or any(not status.ok for status in statuses.values()), provider_status=statuses,
    )


@api.get("/movies/meta")
async def movie_meta(
    request: Request, services: Services, q: Annotated[str, Query(min_length=1)], refresh: bool = False,
) -> MovieMeta:
    """短期复用电影元数据，服务不可用时保留用户输入供手动匹配。"""
    settings = await services.db.get_settings()
    meta = await _cached_movie_meta(services, q.strip(), settings, refresh)
    if meta.poster_url:
        return meta.model_copy(update={"poster_url": _proxied_cover(request, services, meta.poster_url)})
    return meta


async def _cached_movie_meta(services: Services, q: str, settings: AppSettings, refresh: bool) -> MovieMeta:
    """多个资源来源和资料卡共用同一次片名解析，缓存原始海报地址。"""
    provider = services.providers.movie_meta_provider
    key = api_cache_key(settings, q, id(provider), provider_settings=(settings.tmdb_api_key,))
    meta = None if refresh else services.api_cache.get("movie_meta", key)
    if not isinstance(meta, MovieMeta):
        async def fetch() -> tuple[MovieMeta, int]:
            """取回电影元数据，为上游降级结果安排较短的缓存时间。"""
            if provider is not None:
                try:
                    result = await provider.get_meta(q, settings)
                    return result, 30 if result.is_fallback else 900
                except Exception:
                    logger.exception("查询电影元数据失败")
            return MovieMeta(title=q, is_fallback=True), 30

        meta = await asyncio.shield(services.api_cache.refresh("movie_meta", key, fetch))
    return meta


@api.get("/subtitles/search")
async def subtitle_search(
    services: Services,
    q: Annotated[str, Query(min_length=1)],
    imdb_id: str | None = None,
    source: str = "all",
    lang: str | None = None,
) -> SubtitleSearchResponse:
    """按优先顺序查询已注册的字幕源。"""
    sources = services.providers.subtitle_providers
    if services.use_default_subtitles:
        settings = await services.db.get_settings()
        return await search_all_subtitles(q, imdb_id, source, lang, settings, providers=sources)

    providers = list(sources.values())
    if source != "all":
        selected = sources.get(source.casefold())
        if selected is None:
            return SubtitleSearchResponse(
                is_fallback=True,
                provider_status={source: ProviderHealth(ok=False, message="字幕数据源尚未接入")},
            )
        providers = [selected]

    settings = await services.db.get_settings()
    results = await asyncio.gather(*(
        _query_provider(provider.name, provider.search(q, imdb_id, lang, settings)) for provider in providers
    ))
    items = [item for found, _ in results for item in found]
    statuses = {provider.name: status for provider, (_, status) in zip(providers, results)}
    primary = next((provider.display_name for provider, (found, _) in zip(providers, results) if found), None)
    return SubtitleSearchResponse(
        items=items, total=len(items), primary_source=primary,
        is_fallback=not statuses or any(not status.ok for status in statuses.values()),
        provider_status=statuses,
    )


@api.get("/asmr/{work_id}/tracks")
async def asmr_tracks(work_id: str, request: Request, services: Services) -> AsmrWorkDetail:
    """获取 ASMR 作品文件树。"""
    provider = services.providers.asmr_provider
    if provider is None:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "ASMR 数据源尚未接入")
    detail = await provider.get_tracks(work_id, await services.db.get_settings())
    if detail.cover_url:
        detail = detail.model_copy(update={"cover_url": _proxied_cover(request, services, detail.cover_url)})
    return detail


@api.post("/streaming/parse")
async def parse_stream(body: StreamParseRequest, request: Request, services: Services) -> StreamParseResult:
    """调用流媒体解析插件获取分集和画质。"""
    sniffer = services.providers.stream_sniffer
    if sniffer is None:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "流媒体解析模块尚未接入")
    result = await sniffer.parse(body, await services.db.get_settings())
    if result.cover_url:
        result = result.model_copy(update={"cover_url": _proxied_cover(request, services, result.cover_url)})
    return result


@api.get("/tasks")
async def list_tasks(services: Services) -> TasksResponse:
    """列出下载任务和当前队列统计。"""
    return await services.orchestrator.list_tasks()


@api.post("/tasks", status_code=201)
async def create_task(body: CreateTaskRequest, services: Services) -> DownloadTask:
    """提交下载任务。"""
    return await services.orchestrator.create_task(body)


@api.post("/tasks/pause-all")
async def pause_all(services: Services) -> dict[str, int]:
    """暂停所有排队或执行中的任务。"""
    return {"affected": await services.orchestrator.pause_all()}


@api.post("/tasks/resume-all")
async def resume_all(services: Services) -> dict[str, int]:
    """恢复所有已暂停的任务。"""
    return {"affected": await services.orchestrator.resume_all()}


@api.post("/tasks/clear-completed")
async def clear_completed(services: Services) -> dict[str, int]:
    """清理已完成与已取消的历史任务。"""
    return {"removed": await services.orchestrator.clear_completed()}


class ClearInactiveRequest(BaseModel):
    """清空非下载中任务的请求参数。"""

    delete_files: bool = False


@api.post("/tasks/clear-inactive")
async def clear_inactive_tasks(
    services: Services,
    body: ClearInactiveRequest | None = None,
) -> dict[str, int]:
    """删除除正在下载/处理中之外的全部任务，可选同步删除已下载源文件。"""
    delete_files = body.delete_files if body is not None else False
    removed, deleted_files, skipped_active = await services.orchestrator.clear_inactive(
        delete_files=delete_files,
    )
    return {
        "removed": removed,
        "deleted_files": deleted_files,
        "skipped_active": skipped_active,
    }


@api.post("/tasks/{task_id}/pause")
async def pause_task(task_id: str, services: Services) -> DownloadTask:
    """暂停指定任务。"""
    return await services.orchestrator.pause_task(task_id)


@api.post("/tasks/{task_id}/resume")
async def resume_task(task_id: str, services: Services) -> DownloadTask:
    """恢复指定任务。"""
    return await services.orchestrator.resume_task(task_id)


@api.post("/tasks/{task_id}/retry")
async def retry_task(task_id: str, services: Services) -> DownloadTask:
    """重试失败或已取消的任务。"""
    return await services.orchestrator.retry_task(task_id)


@api.delete("/tasks/{task_id}")
async def delete_task(task_id: str, services: Services) -> dict[str, bool | str]:
    """停止指定任务并删除队列记录。"""
    await services.orchestrator.delete_task(task_id)
    return {"ok": True, "id": task_id}


@api.get("/rss/subscriptions")
async def list_subscriptions(services: Services) -> RssListResponse:
    """返回 RSS 订阅及自动同步间隔。"""
    settings = await services.db.get_settings()
    return RssListResponse(
        items=await services.db.list_subscriptions(), interval_minutes=settings.rss_interval_minutes
    )


@api.post("/rss/subscriptions", status_code=201)
async def create_subscription(body: CreateRssRequest, services: Services) -> RssSubscription:
    """新增 RSS 订阅，若已存在相同订阅地址则直接返回现有记录避免重复。"""
    normalized_url = body.feed_url.strip()
    for existing in await services.db.list_subscriptions():
        if existing.feed_url.strip() == normalized_url:
            return existing
    subscription = RssSubscription(id=f"rss-{uuid4().hex}", **body.model_dump())
    await services.db.insert_subscription(subscription)
    return subscription


@api.patch("/rss/subscriptions/{sub_id}")
async def update_subscription(sub_id: str, body: UpdateRssRequest, services: Services) -> RssSubscription:
    """修改 RSS 订阅表单字段。"""
    subscription = await services.db.update_subscription(
        sub_id, body.model_dump(exclude_unset=True, exclude_none=True)
    )
    if subscription is None:
        raise ApiError(404, "RSS_NOT_FOUND", "RSS 订阅不存在")
    return subscription


@api.delete("/rss/subscriptions/{sub_id}")
async def delete_subscription(sub_id: str, services: Services) -> dict[str, bool]:
    """删除一条 RSS 订阅。"""
    if not await services.db.delete_subscription(sub_id):
        raise ApiError(404, "RSS_NOT_FOUND", "RSS 订阅不存在")
    return {"ok": True}


@api.post("/rss/sync")
async def rss_sync(services: Services) -> RssSyncResponse:
    """触发 RSS 插件同步并返回本次统计。"""
    if services.rss_sync is None:
        return RssSyncResponse(synced_count=0, new_tasks=0, message="RSS 同步模块尚未接入")
    settings = await services.db.get_settings()
    return await services.rss_sync(settings, services.db, services.orchestrator)


@api.get("/settings")
async def get_settings(services: Services) -> AppSettings:
    """读取已保存的应用设置。"""
    return await services.db.get_settings()


@api.get("/settings/system-proxy")
def get_system_proxy() -> dict[str, str]:
    """返回当前系统代理的可展示地址，供桌面端同步联网状态。"""
    return {"address": proxy.display_address(proxy.system_proxy_url())}


@api.put("/settings")
async def put_settings(body: AppSettings, services: Services) -> AppSettings:
    """保存设置并更新任务并发限制和 RSS 同步周期。"""
    manager = services.engine_manager
    async with manager.settings_write_lock if manager is not None else nullcontext():
        current = await services.db.get_settings()
        patch = body.model_dump(exclude_unset=True)
        qbit_fields = {"qbit_path", "qbit_url", "qbit_username", "qbit_password", "bt_engine"}
        if qbit_fields < patch.keys() and all(
            patch[key] == AppSettings.model_fields[key].default for key in qbit_fields
        ):
            # 桌面端读取设置前也能保存主题或代理，此时会带上整组初始引擎配置。
            for key in qbit_fields:
                patch.pop(key)
        if "qbit_path" in patch and not patch["qbit_path"].strip():
            patch.pop("qbit_path")
        body = current.model_copy(update=patch)
        await services.orchestrator.save_settings(body)
        if services.rss_scheduler is not None:
            services.rss_scheduler.set_interval(body.rss_interval_minutes)
    return body


@api.get("/engines")
async def list_engines(services: Services) -> EngineListResponse:
    """查询下载引擎状态。"""
    if services.engine_manager is not None:
        settings = await services.db.get_settings()
        return EngineListResponse(engines=await services.engine_manager.list_statuses(settings))
    return EngineListResponse(engines=await services.engines.list_statuses())


@api.post("/engines/check-updates")
async def check_engine_updates(services: Services) -> EngineCheckUpdatesResponse:
    """重新检查各引擎更新状态。"""
    if services.engine_manager is not None:
        settings = await services.db.get_settings()
        engines, message = await services.engine_manager.check_updates(settings)
        return EngineCheckUpdatesResponse(engines=engines, message=message)
    return EngineCheckUpdatesResponse(
        engines=await services.engines.list_statuses(check_updates=True),
        message="已检查下载引擎更新状态",
    )


@api.post("/engines/install-all")
async def install_all_engines(services: Services) -> EngineInstallAllResponse:
    """依次安装缺失的基础引擎，返回每个引擎的安装结果。"""
    if services.engine_manager is None:
        raise ApiError(503, "ENGINE_UNAVAILABLE", "核心引擎池尚未接入")
    settings = await services.db.get_settings()
    ok, installed, failed, engines, message = await services.engine_manager.install_all_core(settings)
    return EngineInstallAllResponse(ok=ok, installed=installed, failed=failed, engines=engines, message=message)


@api.post("/engines/{engine_name}/configure")
async def configure_engine(
    engine_name: str, body: EngineConfigureRequest, services: Services,
) -> EngineConfigureResponse:
    """保存引擎的局部设置并按请求测试连通性。"""
    if services.engine_manager is None:
        raise ApiError(503, "ENGINE_UNAVAILABLE", "核心引擎池尚未接入")
    try:
        ok, connected, engine, settings, message = await services.engine_manager.configure_engine(
            engine_name, body.settings_patch, body.set_as_default_bt, body.test_connection, services.db,
        )
    except EngineError as exc:
        raise ApiError(404, "ENGINE_NOT_FOUND", str(exc)) from exc
    except ValueError as exc:
        raise ApiError(422, "VALIDATION_ERROR", str(exc)) from exc
    return EngineConfigureResponse(ok=ok, connected=connected, engine=engine, settings=settings, message=message)


@api.post("/engines/{engine_name}/update")
async def update_engine(engine_name: str, services: Services) -> EngineUpdateResponse:
    """调用已注册引擎的更新入口。"""
    engine = services.engines.get_by_name(engine_name)
    if services.engine_manager is not None and (engine is None or engine.engine_type != EngineType.HTTP_TREE):
        settings = await services.db.get_settings()
        try:
            ok, updated, message = await services.engine_manager.update_engine(engine_name, settings)
        except EngineError as exc:
            raise ApiError(404, "ENGINE_NOT_FOUND", str(exc)) from exc
        if not ok:
            raise ApiError(502, "ENGINE_UPDATE_FAILED", message)
        return EngineUpdateResponse(engine=updated, message=message)

    if engine is None:
        if services.engines.known_name(engine_name):
            raise ApiError(503, "ENGINE_UNAVAILABLE", "下载引擎尚未接入")
        raise ApiError(404, "ENGINE_NOT_FOUND", "下载引擎不存在")
    try:
        updated = await engine.update()
    except NotImplementedError as exc:
        raise ApiError(409, "UPDATE_UNSUPPORTED", "此下载引擎暂不支持应用内更新") from exc
    except EngineError as exc:
        raise ApiError(502, "ENGINE_UPDATE_FAILED", str(exc)) from exc
    return EngineUpdateResponse(engine=updated, message="下载引擎已更新")


@router.websocket("/ws/tasks")
async def task_events(websocket: WebSocket) -> None:
    """先推送任务快照，再推送此连接订阅的实时事件。"""
    services: ApiServices = websocket.app.state.services
    if not services.token_matches(websocket.query_params.get("token")):
        await websocket.close(code=1008, reason="会话 Token 无效或缺失")
        return

    await websocket.accept()
    orchestrator = services.orchestrator
    queue = await orchestrator.subscribe()

    async def send_events() -> None:
        """顺序发送此连接的事件。"""
        while (event := await queue.get()) is not None:
            await websocket.send_json(event)
        await websocket.close(code=1013, reason="事件接收超时，请重新连接")

    async def watch_disconnect() -> None:
        """在没有待发送事件时也能感知客户端断开。"""
        while (await websocket.receive())["type"] != "websocket.disconnect":
            pass

    workers = [asyncio.create_task(send_events()), asyncio.create_task(watch_disconnect())]
    try:
        done, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
        for worker in done:
            worker.result()
    except WebSocketDisconnect:
        pass
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        await orchestrator.events.disconnect(queue)


router.include_router(api)
