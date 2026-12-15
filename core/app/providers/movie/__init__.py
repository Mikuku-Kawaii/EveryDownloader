"""电影、电影元数据与字幕数据源。"""

from collections.abc import Mapping

from app.core.models import AppSettings, ProviderHealth, SubtitleItem, SubtitleSearchResponse
from app.providers.base import SubtitleProvider
from app.providers.movie.opensubtitles import OpenSubtitlesProvider
from app.providers.movie.subhd import SubHdProvider, _filter_subtitles, _imdb_number
from app.providers.movie.tmdb import TmdbProvider, _DUNE_IMDB, _is_dune_part_two
from app.providers.movie.tpb import TpbProvider
from app.providers.movie.yifysubtitles import YifySubtitlesProvider
from app.providers.movie.zimuku import ZimukuProvider

__all__ = [
    "OpenSubtitlesProvider", "SubHdProvider", "TmdbProvider", "TpbProvider",
    "YifySubtitlesProvider", "ZimukuProvider", "search_all_subtitles",
]

_SUBTITLE_SNAPSHOT = (
    ("subhd", "沙丘2.BluRay.简英双语特效.ass", "简英双语", "ASS", 98),
    ("subhd", "Dune.Part.Two.官方中英双语.srt", "中英双语", "SRT", 94),
    ("zimuku", "沙丘2.繁英精校双语.ass", "繁英双语", "ASS", 89),
)


def _subtitle_snapshot(query: str, imdb_id: str | None, lang: str | None) -> list[SubtitleItem]:
    """为原型电影提供无下载链接的离线配对示例。"""
    imdb = _imdb_number(imdb_id)
    matches = imdb == _imdb_number(_DUNE_IMDB) if imdb else _is_dune_part_two(query)
    if not matches:
        return []
    return _filter_subtitles([
        SubtitleItem(
            id=f"{provider}-offline-dune-{index}", provider=provider, title=title, language=language,
            format=fmt, match_score=score,
        )
        for index, (provider, title, language, fmt, score) in enumerate(_SUBTITLE_SNAPSHOT, 1)
    ], lang)


async def search_all_subtitles(
    query: str, imdb_id: str | None, source: str | None, lang: str | None, settings: AppSettings,
    *, providers: Mapping[str, SubtitleProvider] | None = None,
) -> SubtitleSearchResponse:
    """从主源开始查找可匹配字幕，保留各次尝试的状态。"""
    if providers is None:
        providers = {provider.name: provider for provider in (SubHdProvider(), ZimukuProvider(), OpenSubtitlesProvider())}
    source = (source or "all").strip().casefold()
    if source != "all" and source not in providers:
        return SubtitleSearchResponse(
            is_fallback=True, provider_status={source: ProviderHealth(ok=False, message="字幕数据源尚未接入")},
        )
    primary = "subhd" if source == "all" else source
    order = [primary, *(name for name in providers if name != primary)]
    statuses: dict[str, ProviderHealth] = {}
    manual_items: list[SubtitleItem] = []
    listing: SubtitleSearchResponse | None = None
    for name in order:
        provider = providers[name]
        items, health = await provider.search(query, imdb_id, lang, settings)
        statuses[name] = health
        if items and health.ok:
            result = SubtitleSearchResponse(
                items=items, total=len(items), primary_source=provider.display_name,
                is_fallback=name != primary, provider_status=statuses,
            )
            if source != "all" or any(item.download_url and not item.requires_manual_verify for item in items):
                return result
            if listing is None:
                listing = result
        manual_items.extend(item for item in items if item.requires_manual_verify)

    if listing is not None:
        return listing.model_copy(update={"provider_status": statuses})
    snapshot = _subtitle_snapshot(query, imdb_id, lang) if all(not health.ok for health in statuses.values()) else []
    items = snapshot + manual_items
    return SubtitleSearchResponse(
        items=items, total=len(items), primary_source=providers[snapshot[0].provider].display_name if snapshot else None,
        is_fallback=any(not health.ok for health in statuses.values()), provider_status=statuses,
    )
