"""电影、电影元数据与并行字幕聚合引擎。"""

import asyncio
import os
from collections.abc import Mapping
from typing import Any

from app.core.models import AppSettings, ProviderHealth, SubtitleItem, SubtitleSearchResponse
from app.providers.base import SubtitleProvider
from app.providers.movie.opensubtitles import OpenSubtitlesProvider
from app.providers.movie.opensubtitles_v3 import OpenSubtitlesV3Provider
from app.providers.movie.subhd import SubHdProvider, _filter_subtitles, _imdb_number, make_subtitle_item
from app.providers.movie.tmdb import TmdbProvider, _DUNE_IMDB, _is_dune_part_two
from app.providers.movie.tpb import TpbProvider
from app.providers.movie.xunlei_sub import XunleiSubtitleProvider
from app.providers.movie.yifysubtitles import YifySubtitlesProvider
from app.providers.movie.zimuku import ZimukuProvider
from app.providers.runtime import build_health, health_status_of

__all__ = [
    "OpenSubtitlesProvider",
    "OpenSubtitlesV3Provider",
    "SubHdProvider",
    "TmdbProvider",
    "TpbProvider",
    "XunleiSubtitleProvider",
    "YifySubtitlesProvider",
    "ZimukuProvider",
    "search_all_subtitles",
]

_PER_SOURCE_TIMEOUT = 6.0
_SUBTITLE_SNAPSHOT = (
    ("subhd", "沙丘2.BluRay.简英双语特效.ass", "简英双语", "ASS", 98),
    ("subhd", "Dune.Part.Two.官方中英双语.srt", "中英双语", "SRT", 94),
    ("xunlei_sub", "沙丘2.繁英精校双语.ass", "繁英双语", "ASS", 89),
)


def _subtitle_snapshot(query: str, imdb_id: str | None, lang: str | None) -> list[SubtitleItem]:
    """为原型电影提供无下载链接的离线配对示例。"""
    imdb = _imdb_number(imdb_id)
    matches = imdb == _imdb_number(_DUNE_IMDB) if imdb else _is_dune_part_two(query)
    if not matches:
        return []
    return _filter_subtitles([
        make_subtitle_item(
            id=f"{provider}-offline-dune-{index}",
            provider=provider,
            title=title,
            language=language,
            format=fmt,
            match_score=score,
            download_url=None,
            direct_download=False,
        )
        for index, (provider, title, language, fmt, score) in enumerate(_SUBTITLE_SNAPSHOT, 1)
    ], lang)


def _is_direct(item: SubtitleItem) -> bool:
    """判断字幕是否支持随正片直接下载绑定（SubHD 默认仅作网页外链参考）。"""
    direct_flag = getattr(item, "direct_download", item.provider != "subhd")
    return bool(item.download_url and direct_flag and not item.requires_manual_verify)


async def _run_subtitle_source(
    provider: SubtitleProvider,
    query: str,
    imdb_id: str | None,
    lang: str | None,
    settings: AppSettings,
    *,
    runtime: Any = None,
) -> tuple[list[SubtitleItem], ProviderHealth]:
    """为单个字幕源施加 6 秒独立超时预算，接入运行时熔断保护。"""
    if runtime is not None:
        return await runtime.run_guarded(
            provider.name,
            lambda: provider.search(query, imdb_id, lang, settings),
            settings=settings,
            timeout=_PER_SOURCE_TIMEOUT,
        )
    try:
        async with asyncio.timeout(_PER_SOURCE_TIMEOUT):
            return await provider.search(query, imdb_id, lang, settings)
    except TimeoutError:
        return [], build_health(
            ok=False,
            count=0,
            status="offline",
            error_code="TIMEOUT",
            message=f"{provider.display_name} 请求超时（>{int(_PER_SOURCE_TIMEOUT)}s）",
        )


async def search_all_subtitles(
    query: str,
    imdb_id: str | None,
    source: str | None,
    lang: str | None,
    settings: AppSettings,
    *,
    providers: Mapping[str, SubtitleProvider] | None = None,
    runtime: Any = None,
) -> SubtitleSearchResponse:
    """并行查询全部健康字幕源（单源 6s 超时），直链源优先，隔离 blocked 源不连坐。"""
    default_pool: dict[str, SubtitleProvider] = {
        "xunlei_sub": XunleiSubtitleProvider(),
        "opensubtitles_v3": OpenSubtitlesV3Provider(),
        "yifysubtitles": YifySubtitlesProvider(),
        "subhd": SubHdProvider(),
        "opensubtitles": OpenSubtitlesProvider(),
        "zimuku": ZimukuProvider(),
    }
    if providers is None:
        pool = default_pool
    else:
        pool = dict(providers)
        # 兼容尚未升级主装配的注册表，自动补齐 2026 免 Key 直链字幕源
        if "xunlei_sub" not in pool:
            pool["xunlei_sub"] = default_pool["xunlei_sub"]
        if "opensubtitles_v3" not in pool:
            pool["opensubtitles_v3"] = default_pool["opensubtitles_v3"]

    selected_source = (source or "all").strip().casefold()
    if selected_source != "all":
        if selected_source not in pool:
            return SubtitleSearchResponse(
                is_fallback=True,
                provider_status={selected_source: build_health(ok=False, status="offline", message="字幕数据源尚未接入")},
            )
        targets = [pool[selected_source]]
    else:
        # 全部检索时跳过静态反爬拦截源（除非配置了 OpenSubtitles v1 Key）
        has_os_key = bool(os.environ.get("OPENSUBTITLES_API_KEY", "").strip())
        priority = ("xunlei_sub", "opensubtitles_v3", "yifysubtitles", "subhd", "opensubtitles", "zimuku")
        ordered_names = [name for name in priority if name in pool] + [
            name for name in pool if name not in priority
        ]
        targets = []
        skipped_statuses: dict[str, ProviderHealth] = {}
        for name in ordered_names:
            prov = pool[name]
            if name == "zimuku" or (name == "opensubtitles" and not has_os_key):
                _, st = await prov.search(query, imdb_id, lang, settings)
                skipped_statuses[name] = st
            else:
                targets.append(prov)
        results = await asyncio.gather(
            *(_run_subtitle_source(prov, query, imdb_id, lang, settings, runtime=runtime) for prov in targets)
        )
        statuses: dict[str, ProviderHealth] = {}
        all_items: list[SubtitleItem] = []
        active_ok = False
        for prov, (found, health) in zip(targets, results, strict=True):
            statuses[prov.name] = health
            if health.ok:
                active_ok = True
            all_items.extend(item for item in found if not item.requires_manual_verify)
        statuses.update(skipped_statuses)

        # 排序：可直下字幕优先于网页外链，其次按匹配度降序
        all_items.sort(key=lambda item: (_is_direct(item), item.match_score), reverse=True)
        primary = next((item.provider for item in all_items if _is_direct(item)), None)
        if primary and primary in pool:
            primary_label = pool[primary].display_name
        elif all_items and all_items[0].provider in pool:
            primary_label = pool[all_items[0].provider].display_name
        else:
            primary_label = None

        if not all_items and not active_ok:
            snapshot = _subtitle_snapshot(query, imdb_id, lang)
            return SubtitleSearchResponse(
                items=snapshot,
                total=len(snapshot),
                primary_source=pool[snapshot[0].provider].display_name if snapshot and snapshot[0].provider in pool else None,
                is_fallback=True,
                provider_status=statuses,
            )

        return SubtitleSearchResponse(
            items=all_items,
            total=len(all_items),
            primary_source=primary_label,
            is_fallback=False,
            provider_status=statuses,
        )

    # 显式指定单个字幕源
    prov = targets[0]
    found, health = await _run_subtitle_source(prov, query, imdb_id, lang, settings, runtime=runtime)
    statuses = {prov.name: health}
    st_code = health_status_of(health)
    if not health.ok and st_code != "blocked":
        snapshot = [item for item in _subtitle_snapshot(query, imdb_id, lang) if item.provider == prov.name]
        return SubtitleSearchResponse(
            items=snapshot,
            total=len(snapshot),
            primary_source=prov.display_name if snapshot else None,
            is_fallback=True,
            provider_status=statuses,
        )
    return SubtitleSearchResponse(
        items=found,
        total=len(found),
        primary_source=prov.display_name if found else None,
        is_fallback=False,
        provider_status=statuses,
    )
