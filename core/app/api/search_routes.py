"""聚合搜索、融合搜索、来源健康诊断、电影字幕、ASMR 文件树与流媒体解析路由。"""

import asyncio
import importlib
import inspect
import logging
import re
from collections.abc import Awaitable, Callable
from time import monotonic
from typing import Annotated, Any, Literal, TypeVar
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app.api.deps import ApiError, Services, require_token
from app.api.proxy_routes import _proxied_cover
from app.core.cache import api_cache_key
from app.core.models import (
    AppSettings,
    AsmrTag,
    AsmrWorkDetail,
    AudioSubtype,
    EngineType,
    MediaCategory,
    MediaItem,
    MovieMeta,
    ProviderHealth,
    ProviderHealthItem,
    ProviderHealthListResponse,
    ProviderHealthSummary,
    ProviderProbeResponse,
    SearchResponse,
    SniffRequest,
    SniffResponse,
    StreamParseRequest,
    StreamParseResult,
    StreamingDiscoverResponse,
    SubtitleSearchResponse,
    UnifiedSearchResponse,
)
from app.providers import BaseProvider, build_http_client
from app.providers.audio.asmr_one import asmr_filter_terms
from app.providers.audio.nyaa_audio import _fill_covers as _fill_audio_covers
from app.providers.cloud.platforms import PLATFORMS
from app.providers.cloud.public_libraries import LIBRARIES, search_library
from app.providers.movie import search_all_subtitles
from app.providers.movie.search import MovieLookup
from app.providers.movie.tmdb import TmdbProvider, movie_query_parts, needs_movie_alias
from app.providers.movie.tpb import _fill_movie_covers
from app.providers.torrent_feeds import bt_hash

logger = logging.getLogger(__name__)

search_router = APIRouter(prefix="/api", tags=["search"], dependencies=[Depends(require_token)])

_Item = TypeVar("_Item")
_WORK_ID_PATTERN = re.compile(r"^(?:RJ)?[0-9]{1,12}$", re.I)
_LIVE_VERSION_RE = re.compile(r"(?:\b(?:live|cover|remix|dj|karaoke|instrumental)\b|翻唱|伴奏|纯音乐|演唱会)", re.I)


def _norm_key(text: str) -> str:
    """归一化标题或艺人名用于相关度比较与跨源去重。"""
    return re.sub(r"[\W_]+", "", text.casefold())


def _is_downloadable_audio(item: MediaItem) -> bool:
    """判断音频条目是否具备可直接提交下载引擎的载荷（不含仅外链或试听条目）。"""
    if item.provider == "asmr_one":
        return True
    if getattr(item.metadata, "access_mode", None) in ("platform", "preview"):
        return False
    payload = item.download_payload.model_dump(exclude_none=True)
    return any(bool(value) for value in payload.values())


def _score_search_item(category: MediaCategory, item: MediaItem, query: str) -> float:
    """计算检索条目与关键词的综合相关度，优先高相关与可直接下载的曲目。"""
    q_norm = _norm_key(query)
    title_norm = _norm_key(item.title)
    sub_norm = _norm_key(f"{item.subtitle or ''} {getattr(item.metadata, 'artist', '') or ''}")
    score = 0.0
    if q_norm:
        if title_norm == q_norm:
            score += 120.0
        elif title_norm.startswith(q_norm):
            score += 75.0
        elif q_norm in title_norm:
            score += 55.0
        else:
            tokens = [t for t in re.findall(r"[^\W_]+", query.casefold()) if t]
            raw_title = item.title.casefold()
            if tokens and all(tok in raw_title for tok in tokens):
                score += 36.0
        if q_norm == sub_norm or (q_norm and q_norm in sub_norm):
            score += 24.0
    if category == MediaCategory.AUDIO:
        mode = getattr(item.metadata, "access_mode", None)
        if _is_downloadable_audio(item):
            score += 28.0
        elif mode in ("preview", "platform"):
            score -= 10.0
        if _LIVE_VERSION_RE.search(item.title) and not _LIVE_VERSION_RE.search(query):
            score -= 18.0
    if category == MediaCategory.ANIME and item.seeders:
        score += min(item.seeders, 600) * 0.04
    return score


def _cross_source_identity(category: MediaCategory, item: MediaItem, *, cross_source: bool) -> str:
    """生成列表去重键；聚合检索下仅对不同来源的同款单曲或同体积动画种子做轻量跨源去重。"""
    base = getattr(item.metadata, "info_hash", None) or item.download_payload.torrent_url
    if base:
        return f"torrent:{base}"
    if not cross_source:
        return f"id:{item.provider}:{item.id}"
    title_key = _norm_key(item.title)
    if not title_key:
        return f"id:{item.provider}:{item.id}"
    if category == MediaCategory.AUDIO and item.subtype == AudioSubtype.SINGLE:
        artist = _norm_key(getattr(item.metadata, "artist", None) or item.subtitle or "")
        return f"audio_single:{title_key}:{artist}"
    if category == MediaCategory.ANIME and item.size_bytes:
        return f"anime:{title_key}:{item.size_bytes}"
    return f"id:{item.provider}:{item.id}"


@search_router.post("/sniff")
async def sniff(body: SniffRequest, services: Services) -> SniffResponse:
    """识别剪贴板文本中的媒体链接。"""
    sniffer = services.providers.stream_sniffer
    if sniffer is None:
        return SniffResponse(matched=False)
    return await sniffer.sniff(body.text, await services.db.get_settings())


async def _query_provider(
    name: str,
    call: Callable[[], Awaitable[tuple[list[_Item], ProviderHealth]]],
    *,
    services: Services | None = None,
    settings: AppSettings | None = None,
) -> tuple[list[_Item], ProviderHealth]:
    """经由运行时熔断与并发治理执行数据源查询，保留单源失败回执。"""
    runtime = getattr(services.providers, "runtime", None) if services is not None else None
    if runtime is not None:
        return await runtime.run_guarded(name, call, settings=settings)
    try:
        return await call()
    except Exception:
        logger.exception("查询数据源失败：%s", name)
        return [], ProviderHealth(
            ok=False,
            status="degraded",
            error_code="PROVIDER_ERROR",
            message="数据源查询失败，请检查网络、Cookie 或代理设置",
        )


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


async def _search_source(
    services: Services, source: BaseProvider, q: str, filters: dict[str, Any], page: int,
    settings: AppSettings, refresh: bool, *, source_timeout: float | None = None,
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
        """仅缓存这个来源的真实回执，不在共享任务内施加调用方短超时。"""
        source_filters = filters.copy()
        if refresh:
            source_filters["refresh"] = True
        started = monotonic()
        if q and filters["category"] == MediaCategory.MOVIE:
            title, _ = movie_query_parts(q)
            meta = None
            if needs_movie_alias(title):
                try:
                    # 电影别名解析独立限时 2.0s，超时后降级使用原始关键词继续搜索各目录。
                    meta = await asyncio.wait_for(
                        _cached_movie_meta(services, q, settings, refresh),
                        timeout=2.0 if source_timeout is not None else 4.5,
                    )
                except TimeoutError:
                    meta = None
            lookup = MovieLookup.from_query(q, meta)
            items, status = await _query_provider(
                source.name,
                lambda: lookup.search(source, source_filters, page, settings),
                services=services,
                settings=settings,
            )
        else:
            items, status = await _query_provider(
                source.name,
                lambda: source.search(q, source_filters, page, settings),
                services=services,
                settings=settings,
            )
            if filters["category"] == MediaCategory.AUDIO and filters["subtype"] in (AudioSubtype.SINGLE, AudioSubtype.OST):
                items = [item for item in items if item.subtype == filters["subtype"]]
                status = status.model_copy(update={"count": len(items)})
            if filters["category"] == MediaCategory.AUDIO and filters.get("direct_only"):
                items = [item for item in items if _is_downloadable_audio(item)]
                status = status.model_copy(update={"count": len(items)})
        elapsed_ms = round((monotonic() - started) * 1000)
        if status.latency_ms is None:
            status = status.model_copy(update={"latency_ms": elapsed_ms})
        services.provider_health[source.name] = status
        for item in items:
            if info := bt_hash(item.download_payload.magnet):
                item.metadata.info_hash = info
        is_source_fallback = (not status.ok) or bool(status.is_fallback)
        response = SearchResponse(
            items=items, total=len(items), page=page, is_fallback=is_source_fallback,
            provider_status={source.name: status},
        )
        return response, 300 if items and status.ok else 30

    task = services.api_cache.refresh("search", key, load)
    if source_timeout is None:
        return await asyncio.shield(task)
    started = monotonic()
    try:
        # 融合搜索超时仅作用于外部 shield 等待，绝不取消共享加载或污染普通搜索缓存。
        return await asyncio.wait_for(asyncio.shield(task), timeout=source_timeout)
    except TimeoutError:
        elapsed_ms = round((monotonic() - started) * 1000)
        timeout_status = ProviderHealth(
            ok=False,
            status="degraded",
            error_code="TIMEOUT",
            message=f"{getattr(source, 'display_name', source.name)} 响应较慢，已先返回其他结果",
            latency_ms=elapsed_ms,
        )
        return SearchResponse(
            items=[], total=0, page=page, is_fallback=True, provider_status={source.name: timeout_status},
        )


def _fill_anime_covers_from_cache(services: Services, items: list[MediaItem]) -> None:
    """利用已缓存的番剧墙封面，零请求补全动漫种子的封面图。"""
    values_fn = getattr(services.api_cache, "values", None)
    if not callable(values_fn):
        return
    missing = [item for item in items if not item.cover_url]
    if not missing:
        return
    candidates: list[tuple[str, str]] = []
    for wall in values_fn("bangumi_list"):
        for card in getattr(wall, "items", None) or ():
            cover = getattr(card, "cover_url", None)
            title = getattr(card, "title", "")
            if not cover or cover.startswith("/api/proxy/image") or "/api/proxy/image?" in cover:
                continue
            key = _norm_key(title)
            if len(key) >= 3:
                candidates.append((key, cover))
    if not candidates:
        return
    candidates.sort(key=lambda pair: len(pair[0]), reverse=True)
    for item in missing:
        norm_title = _norm_key(item.title)
        for key, cover in candidates:
            if key in norm_title:
                item.cover_url = cover
                break


class _AnimeCoverEntry(BaseModel):
    """缓存番剧标题对应封面，避免重复远程检索。"""

    url: str | None = None


_ANIME_BRACKETS = re.compile(r"\[[^\]]*\]|【[^】]*】|\([^)]*\)|（[^）]*）")
_ANIME_EP_SUFFIX = re.compile(
    r"(?:\s*[-–—~]\s*\d{1,3}(?:v\d)?\b|\bEP?\d{1,3}\b|第\s*\d{1,3}\s*[话集話]).*$",
    re.I,
)


def _clean_anime_terms(title: str) -> list[str]:
    """从动漫发行标题中剥离字幕组、集数与封装标签，提取 1~2 个候选番名。"""
    cleaned = _ANIME_BRACKETS.sub(" ", title)
    cleaned = _ANIME_EP_SUFFIX.sub("", cleaned)
    terms: list[str] = []
    for part in re.split(r"\s*/\s*|\s*｜\s*", cleaned):
        text = " ".join(part.split()).strip(" -–—~·:：")
        if len(text) >= 2 and text not in terms:
            terms.append(text)
    return terms[:2]


async def _fetch_anime_cover(client: httpx.AsyncClient, terms: list[str]) -> str | None:
    """依次查询 Bangumi.tv 动画条目与 AniList GraphQL 获取封面。"""
    for term in terms:
        try:
            resp = await client.get(
                f"https://api.bgm.tv/search/subject/{quote(term, safe='')}",
                params={"type": 2, "responseGroup": "small"},
            )
            if resp.status_code == 200:
                rows = resp.json().get("list") or []
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    images = row.get("images") or {}
                    if isinstance(images, dict):
                        for size in ("large", "common", "medium"):
                            img = images.get(size)
                            if isinstance(img, str) and img.startswith(("https://", "http://")):
                                return ("https://" + img[7:]) if img.startswith("http://") else img
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            pass
    for term in terms:
        try:
            gql = await client.post(
                "https://graphql.anilist.co",
                json={
                    "query": "query ($s: String) { Media(search: $s, type: ANIME) { coverImage { large medium } } }",
                    "variables": {"s": term},
                },
            )
            if gql.status_code == 200:
                media = (gql.json().get("data") or {}).get("Media") or {}
                img = media.get("coverImage") or {}
                cover = img.get("large") or img.get("medium")
                if isinstance(cover, str) and cover.startswith("https://"):
                    return cover
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            pass
    return None


async def _fill_anime_covers_remote(
    items: list[MediaItem], settings: AppSettings, cache: Any, *, max_groups: int = 10,
) -> None:
    """对仍缺封面的前几组动漫条目异步补全 Bangumi/AniList 封面，严格限流超时。"""
    groups: dict[str, tuple[list[str], list[MediaItem]]] = {}
    for item in [entry for entry in items if not entry.cover_url][:24]:
        terms = _clean_anime_terms(item.title)
        if not terms:
            continue
        key = _norm_key(terms[0])
        if len(key) < 2:
            continue
        cached = cache.get("anime-cover", api_cache_key(settings, key)) if cache is not None else None
        if isinstance(cached, _AnimeCoverEntry):
            item.cover_url = cached.url
            continue
        if key in groups or len(groups) < max_groups:
            groups.setdefault(key, (terms, []))[1].append(item)
    if not groups:
        return

    slots = asyncio.Semaphore(4)
    try:
        async with asyncio.timeout(4.5), build_http_client(settings, timeout=4.5) as client:
            async def resolve_group(key: str, terms: list[str], target_items: list[MediaItem]) -> None:
                """单组检索失败时静默返回，绝不阻塞搜索主流程。"""
                async with slots:
                    cover = await _fetch_anime_cover(client, terms)
                if cache is not None:
                    cache.set(
                        "anime-cover",
                        api_cache_key(settings, key),
                        _AnimeCoverEntry(url=cover),
                        ttl_seconds=1800,
                    )
                if cover:
                    for entry in target_items:
                        entry.cover_url = cover

            await asyncio.gather(
                *(resolve_group(k, t, grp) for k, (t, grp) in groups.items()),
                return_exceptions=True,
            )
    except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, ValueError):
        pass


async def _run_category_search(
    request: Request,
    services: Services,
    *,
    category: Literal[MediaCategory.ANIME, MediaCategory.MOVIE, MediaCategory.AUDIO],
    subtype: AudioSubtype | None = None,
    provider: str = "all",
    q: str = "",
    day: str | None = None,
    quality: str | None = None,
    genre: str | None = None,
    subtitle_lang: str | None = None,
    sort: str | None = None,
    min_seeders: int | None = None,
    has_lrc_only: bool | None = None,
    asmr_tag: list[str] | None = None,
    asmr_age: str | None = None,
    direct_only: bool | None = None,
    page: int = 1,
    refresh: bool = False,
    settings: AppSettings | None = None,
    source_timeout: float | None = None,
) -> SearchResponse:
    """执行分类检索，按严格非连坐语义计算整页 is_fallback，补全并代理化封面。"""
    filters = {
        "category": category, "subtype": subtype, "day": day, "quality": quality, "genre": genre,
        "subtitle_lang": subtitle_lang, "sort": sort, "min_seeders": min_seeders,
        "has_lrc_only": has_lrc_only, "direct_only": bool(direct_only),
    }
    if asmr_tag or asmr_age is not None:
        if category != MediaCategory.AUDIO or subtype != AudioSubtype.ASMR or provider not in {"all", "asmr_one"}:
            raise ApiError(400, "INVALID_ASMR_FILTER", "作品标签和分级只适用于 asmr.one 音声")
        try:
            filters["asmr_tags"] = asmr_filter_terms(q, asmr_tag or [], asmr_age)
        except ValueError as exc:
            raise ApiError(400, "INVALID_ASMR_FILTER", str(exc)) from exc
        filters["asmr_age"] = asmr_age
        provider = "asmr_one"
    settings = settings if settings is not None else await services.db.get_settings()
    if provider == "all":
        sources = services.providers.for_category(category)
        if category == MediaCategory.AUDIO and not settings.slskd_api_key.strip():
            # 未配置 Soulseek API 密钥时，不将其纳入全量音频默认并发，避免干扰正常来源返回
            sources = [source for source in sources if source.name != "slskd"]
        if category == MediaCategory.AUDIO and direct_only:
            # 仅看可下载视图自动跳过无登录 0% 可下载的纯浏览曲库
            sources = [source for source in sources if source.name not in ("qqmusic", "deezer")]
    else:
        selected = services.providers.get(provider)
        sources = [selected] if selected is not None and category in selected.supported_categories else []
    if not sources and provider != "all":
        return SearchResponse(
            page=page, is_fallback=True,
            provider_status={provider: ProviderHealth(ok=False, status="offline", message="当前分类暂无此数据源")},
        )
    keyword = q.strip()
    results = await asyncio.gather(*(
        _search_source(
            services, source, keyword, filters, page, settings, refresh, source_timeout=source_timeout,
        ) for source in sources
    ))
    has_live_items = any(result.items and not result.is_fallback for result in results)
    live_items = provider == "all" and subtype != AudioSubtype.ASMR and has_live_items
    visible = [result for result in results if not result.is_fallback] if live_items else results
    raw_items = [item for result in visible for item in result.items]
    if keyword and category == MediaCategory.MOVIE and sort in (None, "相关度"):
        raw_items.sort(key=lambda item: getattr(item.metadata, "search_relevance", 0), reverse=True)
    elif keyword and category in (MediaCategory.ANIME, MediaCategory.AUDIO) and sort in (None, "相关度", "来源推荐"):
        raw_items.sort(key=lambda item: _score_search_item(category, item, keyword), reverse=True)
    elif not keyword and category == MediaCategory.AUDIO and sort in (None, "相关度", "来源推荐"):
        raw_items.sort(key=lambda item: 0 if _is_downloadable_audio(item) else 1)

    if category == MediaCategory.MOVIE and isinstance(services.providers.movie_meta_provider, TmdbProvider):
        # TpbProvider 内部已完成封面填充，此处仅为其他缺图影视来源补齐海报
        missing_movie_items = [item for item in raw_items[:25] if not item.cover_url and item.provider != "tpb"]
        if missing_movie_items:
            copied_items = [item.model_copy(deep=True) for item in raw_items[:25]]
            target_items = [item for item in copied_items if not item.cover_url and item.provider != "tpb"]
            known_poster: tuple[str, str | None] | None = None
            if keyword:
                title_part, _ = movie_query_parts(keyword)
                if needs_movie_alias(title_part):
                    cached_meta = services.api_cache.get(
                        "movie_meta",
                        api_cache_key(
                            settings,
                            keyword,
                            id(services.providers.movie_meta_provider),
                            provider_settings=(settings.tmdb_api_key,),
                        ),
                    )
                    if isinstance(cached_meta, MovieMeta) and cached_meta.poster_url:
                        known_poster = (cached_meta.poster_url, cached_meta.imdb_id)
            await _fill_movie_covers(
                target_items,
                settings,
                services.api_cache,
                max_groups=25,
                known_poster=known_poster,
            )
            raw_items[:25] = copied_items
    elif category == MediaCategory.ANIME and any(not item.cover_url for item in raw_items):
        raw_items = [item.model_copy(deep=True) for item in raw_items]
        _fill_anime_covers_from_cache(services, raw_items)
        if any(not item.cover_url for item in raw_items[:24]):
            await _fill_anime_covers_remote(raw_items, settings, services.api_cache)
    elif category == MediaCategory.AUDIO and any(not item.cover_url for item in raw_items[:24]):
        copied_audio = [item.model_copy(deep=True) for item in raw_items[:24]]
        await _fill_audio_covers(copied_audio, settings, services.api_cache)
        raw_items[:24] = copied_audio

    items: list[MediaItem] = []
    seen_ids: set[str] = set()
    seen_cross: dict[str, str] = {}
    cross_source = provider == "all" and len(sources) > 1 and bool(keyword)
    for item in raw_items:
        exact_key = f"exact:{item.provider}:{item.id}"
        if exact_key in seen_ids:
            continue
        identity = _cross_source_identity(category, item, cross_source=cross_source)
        if identity.startswith(("torrent:", "audio_single:", "anime:")):
            prev_provider = seen_cross.get(identity)
            if prev_provider is not None and (identity.startswith("torrent:") or prev_provider != item.provider):
                continue
            seen_cross[identity] = item.provider
        seen_ids.add(exact_key)
        if item.cover_url:
            item = item.model_copy(update={"cover_url": _proxied_cover(request, services, item.cover_url)})
        items.append(item)
    statuses = {name: status for result in results for name, status in result.provider_status.items()}
    # 严格非连坐语义：仅当无任何参与源返回真实有效结果，且存在失败/降级回退时，整页才标记 is_fallback=True。
    page_fallback = (not statuses) or (not has_live_items and any(result.is_fallback for result in results))
    return SearchResponse(
        items=items, total=len(items), page=page,
        is_fallback=page_fallback, provider_status=statuses,
    )


def _health_item_from_provider(
    provider: Any,
    health: ProviderHealth | None,
    *,
    category: str,
    settings: AppSettings,
) -> ProviderHealthItem:
    """将数据源插件与观测健康态合并为契约标准的诊断项。"""
    if health is None:
        if provider.name == "slskd" and not settings.slskd_api_key.strip():
            health = ProviderHealth(
                ok=False, status="auth_required", error_code="AUTH_REQUIRED", message="未配置 slskd API 密钥",
            )
        else:
            health = ProviderHealth(ok=True, status="healthy")
    data = health.model_dump()
    return ProviderHealthItem(
        id=provider.name,
        name=getattr(provider, "display_name", provider.name),
        category=category,
        access_mode=str(getattr(provider, "access_mode", "direct")),
        channel=str(getattr(provider, "channel", "proxy_or_direct")),
        fallback_alternatives=list(getattr(provider, "fallback_alternatives", [])),
        **data,
    )


def _summarize_health(items: list[ProviderHealthItem]) -> ProviderHealthSummary:
    """统计各类健康状态的数量分布。"""
    counts = {
        "online": 0,
        "degraded": 0,
        "proxy_required": 0,
        "auth_required": 0,
        "blocked": 0,
        "offline": 0,
    }
    for item in items:
        if item.status == "healthy":
            counts["online"] += 1
        elif item.status == "circuit_open":
            counts["degraded"] += 1
        elif item.status in counts:
            counts[item.status] += 1
        else:
            counts["degraded"] += 1
    return ProviderHealthSummary(**counts, total=len(items))


def _all_registered_providers(services: Services) -> list[tuple[Any, str]]:
    """收集媒体搜索与字幕数据源，保持稳定顺序且去重。"""
    seen: set[str] = set()
    entries: list[tuple[Any, str]] = []
    for cat in (MediaCategory.ANIME, MediaCategory.MOVIE, MediaCategory.AUDIO):
        for source in services.providers.for_category(cat):
            key = source.name.casefold()
            if key not in seen:
                seen.add(key)
                entries.append((source, cat.value))
    for sub in services.providers.subtitle_providers.values():
        key = sub.name.casefold()
        if key not in seen:
            seen.add(key)
            entries.append((sub, "subtitle"))
    return entries


@search_router.get("/providers/health")
async def providers_health(services: Services) -> ProviderHealthListResponse:
    """返回全部数据源的实时健康快照与分类汇总。"""
    settings = await services.db.get_settings()
    snapshot_fn = getattr(services.providers, "health_snapshot", None)
    if callable(snapshot_fn):
        result = snapshot_fn(settings)
        if inspect.isawaitable(result):
            result = await result
        if isinstance(result, ProviderHealthListResponse):
            return result
        if isinstance(result, dict):
            return ProviderHealthListResponse.model_validate(result)

    runtime = getattr(services.providers, "runtime", None)
    items: list[ProviderHealthItem] = []
    for provider, category in _all_registered_providers(services):
        observed = None
        if runtime is not None and callable(getattr(runtime, "get_health", None)):
            observed = runtime.get_health(provider.name)
        if observed is None:
            observed = services.provider_health.get(provider.name)
        items.append(_health_item_from_provider(provider, observed, category=category, settings=settings))
    return ProviderHealthListResponse(ok=True, summary=_summarize_health(items), providers=items)


@search_router.post("/providers/{provider_id}/probe")
async def probe_provider(provider_id: str, services: Services) -> ProviderProbeResponse:
    """重置对应数据源熔断状态并执行单源实时探测。"""
    settings = await services.db.get_settings()
    probe_fn = getattr(services.providers, "probe_provider", None)
    if callable(probe_fn):
        try:
            result = probe_fn(provider_id, settings)
            if inspect.isawaitable(result):
                result = await result
        except (KeyError, LookupError) as exc:
            raise ApiError(404, "PROVIDER_NOT_FOUND", f"数据源 {provider_id} 不存在") from exc
        if isinstance(result, ProviderProbeResponse):
            return result
        if isinstance(result, dict) and "provider" in result:
            return ProviderProbeResponse.model_validate(result)
        return ProviderProbeResponse(ok=True, provider=ProviderHealthItem.model_validate(result))

    provider = services.providers.get(provider_id)
    category = ""
    is_subtitle = False
    if provider is not None:
        category = provider.supported_categories[0].value if provider.supported_categories else "other"
    else:
        provider = services.providers.subtitle_providers.get(provider_id.casefold())
        if provider is None:
            raise ApiError(404, "PROVIDER_NOT_FOUND", f"数据源 {provider_id} 不存在")
        category = "subtitle"
        is_subtitle = True

    runtime = getattr(services.providers, "runtime", None)
    if runtime is not None and callable(getattr(runtime, "reset", None)):
        runtime.reset(provider.name)

    started = monotonic()
    try:
        async with asyncio.timeout(8):
            if is_subtitle:
                found, health = await provider.search("Dune", None, None, settings)
            else:
                found, health = await provider.search("", {"category": provider.supported_categories[0]}, 1, settings)
        latency_ms = round((monotonic() - started) * 1000)
        health = health.model_copy(update={"count": len(found), "latency_ms": latency_ms, "cached": False})
    except Exception as exc:
        latency_ms = round((monotonic() - started) * 1000)
        health = ProviderHealth(
            ok=False,
            count=0,
            status="offline",
            error_code="TIMEOUT" if isinstance(exc, TimeoutError) else "PROBE_FAILED",
            message=f"探测失败：{exc}",
            latency_ms=latency_ms,
        )
    services.provider_health[provider.name] = health
    return ProviderProbeResponse(
        ok=True,
        provider=_health_item_from_provider(provider, health, category=category, settings=settings),
    )


async def _search_public_library_group(
    request: Request, services: Services, q: str, limit: int, settings: AppSettings,
) -> tuple[list[MediaItem], ProviderHealth]:
    """并行检索公开文件库并转换为统一 MediaItem 列表，单库独立限时防阻塞。"""
    started = monotonic()

    async def query_one(lib: str):
        try:
            async with asyncio.timeout(4.5):
                return await search_library(settings, lib, q)
        except Exception as exc:
            return exc

    try:
        async with asyncio.timeout(5.5):
            responses = await asyncio.gather(
                *(query_one(lib) for lib in LIBRARIES),
                return_exceptions=True,
            )
    except TimeoutError:
        return [], ProviderHealth(
            ok=False, status="degraded", error_code="TIMEOUT", message="公开资源库检索超时",
            latency_ms=round((monotonic() - started) * 1000),
        )

    items: list[MediaItem] = []
    seen_urls: set[str] = set()
    had_success = False
    for lib, resp in zip(LIBRARIES, responses, strict=True):
        if isinstance(resp, BaseException):
            continue
        if not resp.is_fallback:
            had_success = True
        for hit in resp.items:
            if hit.url in seen_urls:
                continue
            seen_urls.add(hit.url)
            cover = _proxied_cover(request, services, hit.cover_url) if hit.cover_url else None
            label = PLATFORMS[lib].label if lib in PLATFORMS else hit.platform_label
            items.append(MediaItem(
                id=hit.id,
                provider=hit.platform,
                category=MediaCategory.CLOUD,
                title=hit.title,
                subtitle=label,
                cover_url=cover,
                preferred_engine=EngineType.HTTP_TREE,
                metadata={"platform": hit.platform, "platform_label": label, "validity": hit.validity},
                download_payload={"url": hit.url, "passcode": hit.passcode},
            ))
            if len(items) >= limit:
                break
        if len(items) >= limit:
            break

    elapsed_ms = round((monotonic() - started) * 1000)
    health = ProviderHealth(
        ok=had_success or bool(items),
        count=len(items),
        status="healthy" if (had_success or items) else "degraded",
        latency_ms=elapsed_ms,
    )
    return items[:limit], health


@search_router.get("/search/unified")
async def unified_search(
    request: Request,
    services: Services,
    q: Annotated[str, Query(min_length=1)],
    limit_per_category: Annotated[int, Query(ge=1, le=20)] = 4,
    refresh: bool = False,
) -> UnifiedSearchResponse:
    """首页融合搜索：并行检索动画、影视、音频和公开资源库。"""
    keyword = q.strip()
    if not keyword:
        raise ApiError(422, "VALIDATION_ERROR", "请输入搜索关键词")
    started = monotonic()
    settings = await services.db.get_settings()
    anime_res, movie_res, audio_res, (public_items, public_health) = await asyncio.gather(
        _run_category_search(
            request, services, category=MediaCategory.ANIME, q=keyword, refresh=refresh, settings=settings, source_timeout=5.0,
        ),
        _run_category_search(
            request, services, category=MediaCategory.MOVIE, q=keyword, refresh=refresh, settings=settings, source_timeout=5.0,
        ),
        _run_category_search(
            request, services, category=MediaCategory.AUDIO, q=keyword, refresh=refresh, settings=settings, source_timeout=5.0,
        ),
        _search_public_library_group(request, services, keyword, limit_per_category, settings),
    )
    downloadable_audio = [item for item in audio_res.items if _is_downloadable_audio(item)]
    audio_items = downloadable_audio if downloadable_audio else audio_res.items
    groups = {
        "anime": anime_res.items[:limit_per_category],
        "movie": movie_res.items[:limit_per_category],
        "audio": audio_items[:limit_per_category],
        "public_library": public_items[:limit_per_category],
    }
    provider_status = {
        **anime_res.provider_status,
        **movie_res.provider_status,
        **audio_res.provider_status,
        "public_library": public_health,
    }
    return UnifiedSearchResponse(
        query=keyword,
        elapsed_ms=round((monotonic() - started) * 1000),
        total_count=sum(len(group) for group in groups.values()),
        groups=groups,
        provider_status=provider_status,
    )


@search_router.get("/search")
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
    asmr_tag: Annotated[list[str] | None, Query()] = None,
    asmr_age: str | None = None,
    direct_only: bool | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    refresh: bool = False,
) -> SearchResponse:
    """按分类搜索媒体数据源，支持穿透缓存实时刷新。"""
    return await _run_category_search(
        request,
        services,
        category=category,
        subtype=subtype,
        provider=provider,
        q=q,
        day=day,
        quality=quality,
        genre=genre,
        subtitle_lang=subtitle_lang,
        sort=sort,
        min_seeders=min_seeders,
        has_lrc_only=has_lrc_only,
        asmr_tag=asmr_tag,
        asmr_age=asmr_age,
        direct_only=direct_only,
        page=page,
        refresh=refresh,
    )


@search_router.get("/movies/meta")
async def movie_meta(
    request: Request, services: Services, q: Annotated[str, Query(min_length=1)], refresh: bool = False,
) -> MovieMeta:
    """短期复用电影元数据，服务不可用时保留用户输入供手动匹配。"""
    settings = await services.db.get_settings()
    meta = await _cached_movie_meta(services, q.strip(), settings, refresh)
    if meta.poster_url:
        return meta.model_copy(update={"poster_url": _proxied_cover(request, services, meta.poster_url)})
    return meta


@search_router.get("/subtitles/search")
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
        runtime = getattr(services.providers, "runtime", None)
        response = await search_all_subtitles(
            q, imdb_id, source, lang, settings, providers=sources, runtime=runtime,
        )
        services.provider_health.update(response.provider_status)
        return response

    providers = list(sources.values())
    if source != "all":
        selected = sources.get(source.casefold())
        if selected is None:
            return SubtitleSearchResponse(
                is_fallback=True,
                provider_status={source: ProviderHealth(ok=False, status="offline", message="字幕数据源尚未接入")},
            )
        providers = [selected]

    settings = await services.db.get_settings()
    results = await asyncio.gather(*(
        _query_provider(
            provider.name,
            lambda p=provider: p.search(q, imdb_id, lang, settings),
            services=services,
            settings=settings,
        )
        for provider in providers
    ))
    items = [item for found, _ in results for item in found]
    statuses = {provider.name: status for provider, (_, status) in zip(providers, results)}
    services.provider_health.update(statuses)
    primary = next((provider.display_name for provider, (found, _) in zip(providers, results) if found), None)
    return SubtitleSearchResponse(
        items=items, total=len(items), primary_source=primary,
        is_fallback=not statuses or any(not status.ok for status in statuses.values()),
        provider_status=statuses,
    )


@search_router.get("/asmr/tags")
async def asmr_tags(services: Services, refresh: bool = False) -> list[AsmrTag]:
    """只在打开标签页时加载目录，合并并发请求，不缓存失败。"""
    provider = services.providers.asmr_provider
    if provider is None or not hasattr(provider, "list_tags"):
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "音声标签来源尚未接入")
    settings = await services.db.get_settings()
    key = api_cache_key(settings, id(provider))
    cached = None if refresh else services.api_cache.get("asmr_tags", key)
    if cached is not None:
        return cached

    async def load():
        """缓存成功获取的站点标签，空目录短期重试。"""
        tags = await provider.list_tags(settings)
        return tags, 1800 if tags else 30

    try:
        return await asyncio.shield(services.api_cache.refresh("asmr_tags", key, load))
    except (httpx.HTTPError, ValueError, TimeoutError) as exc:
        raise ApiError(502, "ASMR_TAGS_UNAVAILABLE", "未能加载 asmr.one 标签，请检查网络或稍后重试") from exc


@search_router.get("/asmr/{work_id}/tracks")
async def asmr_tracks(work_id: str, request: Request, services: Services) -> AsmrWorkDetail:
    """获取 ASMR 作品文件树，非法作品编号返回 400。"""
    if not _WORK_ID_PATTERN.fullmatch(work_id.strip()):
        raise ApiError(400, "INVALID_WORK_ID", "作品编号格式无效，请填写 RJ 编号或纯数字编号")
    provider = services.providers.asmr_provider
    if provider is None:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "ASMR 数据源尚未接入")
    try:
        detail = await provider.get_tracks(work_id, await services.db.get_settings())
    except ValueError as exc:
        raise ApiError(400, "INVALID_WORK_ID", str(exc) or "作品编号格式无效") from exc
    if detail.cover_url:
        detail = detail.model_copy(update={"cover_url": _proxied_cover(request, services, detail.cover_url)})
    return detail


@search_router.post("/streaming/parse")
async def parse_stream(body: StreamParseRequest, request: Request, services: Services) -> StreamParseResult:
    """调用流媒体解析插件获取分集和画质，支持 refresh 穿透缓存。"""
    sniffer = services.providers.stream_sniffer
    if sniffer is None:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "流媒体解析模块尚未接入")
    settings = await services.db.get_settings()
    key = api_cache_key(settings, body.url, body.prefer_codec or "", body.prefer_audio or "", body.proxy_policy)
    cached = None if body.refresh else services.api_cache.get("streaming_parse", key)
    if isinstance(cached, StreamParseResult):
        result = cached
    else:
        result = await sniffer.parse(body, settings)
        services.api_cache.set("streaming_parse", key, result, ttl_seconds=180)
    if result.cover_url:
        result = result.model_copy(update={"cover_url": _proxied_cover(request, services, result.cover_url)})
    return result


@search_router.get("/streaming/discover")
async def discover_streaming(
    request: Request,
    services: Services,
    source: Literal["bilibili", "niconico", "peertube"] = "bilibili",
    q: str = "",
    page: Annotated[int, Query(ge=1)] = 1,
    refresh: bool = False,
) -> StreamingDiscoverResponse:
    """站内流媒体发现：支持 Bilibili / NicoNico / PeerTube 热门榜单与关键词搜索。"""
    settings = await services.db.get_settings()
    query = q.strip()
    key = api_cache_key(settings, source, query, page)
    cached = None if refresh else services.api_cache.get("streaming_discover", key)
    if isinstance(cached, StreamingDiscoverResponse):
        items = [
            item.model_copy(update={"cover_url": _proxied_cover(request, services, item.cover_url)})
            if item.cover_url else item
            for item in cached.items
        ]
        return cached.model_copy(update={"items": items})

    discover_fn = getattr(services.providers, "discover_streaming", None)
    if not callable(discover_fn):
        discover_fn = getattr(services.providers.stream_sniffer, "discover", None)
    if not callable(discover_fn):
        try:
            module = importlib.import_module("app.providers.streaming.discover")
            discover_fn = getattr(module, "discover_streaming", None)
        except ImportError:
            discover_fn = None

    if not callable(discover_fn):
        return StreamingDiscoverResponse(
            source=source,
            items=[],
            total=0,
            provider_status={
                source: ProviderHealth(
                    ok=False, status="degraded", error_code="PROVIDER_UNAVAILABLE",
                    message="站内流媒体发现模块尚未就绪",
                )
            },
        )

    raw_result = discover_fn(source, q=query, page=page, settings=settings)
    if inspect.isawaitable(raw_result):
        raw_result = await raw_result
    if isinstance(raw_result, tuple) and len(raw_result) == 2:
        items_raw, health = raw_result
        resp = StreamingDiscoverResponse(
            source=source, items=list(items_raw), total=len(items_raw), provider_status={source: health},
        )
    elif isinstance(raw_result, StreamingDiscoverResponse):
        resp = raw_result
    elif isinstance(raw_result, dict):
        resp = StreamingDiscoverResponse.model_validate(raw_result)
    else:
        resp = StreamingDiscoverResponse.model_validate(raw_result)

    services.api_cache.set("streaming_discover", key, resp, ttl_seconds=180 if resp.items else 30)
    wrapped = [
        item.model_copy(update={"cover_url": _proxied_cover(request, services, item.cover_url)})
        if item.cover_url else item
        for item in resp.items
    ]
    return resp.model_copy(update={"items": wrapped})
