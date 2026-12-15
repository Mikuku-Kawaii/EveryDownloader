"""2026 已验证数据源快速实测探针脚本（命令行运行，验证真实网络连通与解析）。"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

# 允许直接运行 python core/scripts/probe_sources.py
_CORE_ROOT = Path(__file__).resolve().parents[1]
if str(_CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(_CORE_ROOT))

from app.core.models import AppSettings, AudioSubtype, MediaCategory  # noqa: E402
from app.providers.anime import AniListProvider, BangumiProvider, SubsPleaseProvider  # noqa: E402
from app.providers.audio.asmr_feeds import AsmrFeedProvider  # noqa: E402
from app.providers.audio.new_sources import (  # noqa: E402
    DeezerProvider,
    HearthisProvider,
    KnabenAudioProvider,
    LibriVoxProvider,
    OpenverseAudioProvider,
)
from app.providers.cloud.public_libraries import search_library  # noqa: E402
from app.providers.movie import OpenSubtitlesV3Provider, TmdbProvider, XunleiSubtitleProvider  # noqa: E402
from app.providers.movie.catalogs import EztvProvider, KnabenAnimeProvider, KnabenTvProvider, TorrentsCsvProvider, YtsProvider  # noqa: E402
from app.providers.streaming import discover_streaming  # noqa: E402
from app.providers.torrent_feeds import AnimeFeedProvider  # noqa: E402


async def _run_probe(domain: str, name: str, coro_factory: Callable[[], Awaitable[tuple[bool, int, str]]]) -> dict[str, Any]:
    """执行单项真实探针并记录延迟与首个命中样例。"""
    started = time.monotonic()
    try:
        async with asyncio.timeout(12.0):
            ok, count, sample = await coro_factory()
        latency_ms = round((time.monotonic() - started) * 1000)
        return {"domain": domain, "name": name, "ok": ok, "count": count, "latency_ms": latency_ms, "sample": sample}
    except Exception as exc:
        latency_ms = round((time.monotonic() - started) * 1000)
        return {"domain": domain, "name": name, "ok": False, "count": 0, "latency_ms": latency_ms, "sample": f"ERR: {exc}"}


def _build_probes(settings: AppSettings) -> list[tuple[str, str, Callable[[], Awaitable[tuple[bool, int, str]]]]]:
    """构建各媒体域核心 2026 新源探针列表。"""
    async def p_bangumi():
        wall = await BangumiProvider().list_bangumi("all", "", settings)
        return (not wall.is_fallback and wall.total > 0), wall.total, (wall.items[0].title if wall.items else wall.message or "")

    async def p_subsplease():
        items, health = await SubsPleaseProvider().search("", {}, 1, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_anilist():
        rows = await AniListProvider().search_anime("Frieren", settings, per_page=3)
        return bool(rows), len(rows), (rows[0].get("title", "") if rows else "")

    async def p_kisssub():
        items, health = await AnimeFeedProvider("kisssub", "爱恋动漫", "https://kisssub.org/rss.xml", MediaCategory.ANIME).search("", {}, 1, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_knaben_anime():
        items, health = await KnabenAnimeProvider().search("Frieren", {}, 1, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_yts():
        items, health = await YtsProvider().search("Dune", {}, 1, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_eztv():
        items, health = await EztvProvider().search("tt0903747", {}, 1, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_tcsv():
        items, health = await TorrentsCsvProvider().search("Dune", {}, 1, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_knaben_tv():
        items, health = await KnabenTvProvider().search("Breaking Bad", {}, 1, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_meta():
        meta = await TmdbProvider().get_meta("Interstellar", settings)
        return (not meta.is_fallback and bool(meta.overview)), 1, f"{meta.title} (rating={meta.tmdb_rating})"

    async def p_osv3():
        items, health = await OpenSubtitlesV3Provider().search("Dune", "tt15239678", None, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_xunlei_sub():
        items, health = await XunleiSubtitleProvider().search("沙丘", None, None, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_podcasts():
        items, health = await AsmrFeedProvider("podcasts").search("asmr", {"subtype": AudioSubtype.ASMR}, 1, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_librivox():
        items, health = await LibriVoxProvider().search("Alice", {"subtype": AudioSubtype.ASMR}, 1, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_deezer():
        items, health = await DeezerProvider().search("Daft Punk", {}, 1, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_openverse_audio():
        items, health = await OpenverseAudioProvider().search("rain", {}, 1, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_hearthis():
        items, health = await HearthisProvider().search("ambient", {}, 1, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_knaben_audio():
        items, health = await KnabenAudioProvider().search("Pink Floyd", {}, 1, settings)
        return health.ok, len(items), (items[0].title if items else health.message or "")

    async def p_bili_discover():
        res = await discover_streaming("bilibili", q="", settings=settings)
        items = res["items"]
        return res["provider_status"]["bilibili"].ok, len(items), (items[0].title if items else "")

    async def p_nico_discover():
        res = await discover_streaming("niconico", q="ASMR", settings=settings)
        items = res["items"]
        return res["provider_status"]["niconico"].ok, len(items), (items[0].title if items else "")

    async def p_peertube_discover():
        res = await discover_streaming("peertube", q="blender", settings=settings)
        items = res["items"]
        return res["provider_status"]["peertube"].ok, len(items), (items[0].title if items else "")

    async def p_modelscope():
        res = await search_library(settings, "modelscope", "Qwen")
        return bool(res.items), res.total, (res.items[0].title if res.items else "")

    async def p_openlibrary():
        res = await search_library(settings, "openlibrary", "Dune")
        return bool(res.items), res.total, (res.items[0].title if res.items else "")

    async def p_arxiv():
        res = await search_library(settings, "arxiv", "transformer")
        return bool(res.items), res.total, (res.items[0].title if res.items else "")

    async def p_openverse_img():
        res = await search_library(settings, "openverse", "mountain")
        return bool(res.items), res.total, (res.items[0].title if res.items else "")

    async def p_fdroid():
        res = await search_library(settings, "fdroid", "vlc")
        return bool(res.items), res.total, (res.items[0].title if res.items else "")

    return [
        ("anime", "bangumi_calendar", p_bangumi),
        ("anime", "subsplease", p_subsplease),
        ("anime", "anilist", p_anilist),
        ("anime", "kisssub", p_kisssub),
        ("anime", "knaben_anime", p_knaben_anime),
        ("movie", "yts_new", p_yts),
        ("movie", "eztv", p_eztv),
        ("movie", "torrents_csv", p_tcsv),
        ("movie", "knaben_tv", p_knaben_tv),
        ("movie", "meta_cinemeta_tvmaze", p_meta),
        ("subtitle", "opensubtitles_v3", p_osv3),
        ("subtitle", "xunlei_sub", p_xunlei_sub),
        ("audio", "itunes_podcasts", p_podcasts),
        ("audio", "librivox", p_librivox),
        ("audio", "deezer", p_deezer),
        ("audio", "openverse_audio", p_openverse_audio),
        ("audio", "hearthis", p_hearthis),
        ("audio", "knaben_audio", p_knaben_audio),
        ("streaming", "bilibili_discover", p_bili_discover),
        ("streaming", "niconico_discover", p_nico_discover),
        ("streaming", "peertube_discover", p_peertube_discover),
        ("cloud", "modelscope", p_modelscope),
        ("cloud", "openlibrary", p_openlibrary),
        ("cloud", "arxiv", p_arxiv),
        ("cloud", "openverse_images", p_openverse_img),
        ("cloud", "fdroid", p_fdroid),
    ]


async def main_async(domain: str, as_json: bool) -> int:
    """并发运行选定分类的新源实测探针并输出摘要。"""
    settings = AppSettings()
    probes = [
        (d, n, fn)
        for d, n, fn in _build_probes(settings)
        if domain == "all" or d == domain
    ]
    results = await asyncio.gather(*(_run_probe(d, n, fn) for d, n, fn in probes))
    if as_json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        ok_count = sum(1 for r in results if r["ok"])
        print(f"=== EveryDownloader 2026 新源实时探针 ({ok_count}/{len(results)} 正常) ===")
        for r in results:
            flag = "OK  " if r["ok"] else "FAIL"
            print(f"[{flag}] {r['domain']:9s} | {r['name']:22s} | {r['count']:3d} 条 | {r['latency_ms']:5d} ms | {r['sample'][:60]}")
    return 0 if any(r["ok"] for r in results) else 1


def main() -> None:
    """CLI 入口。"""
    parser = argparse.ArgumentParser(description="探测 EveryDownloader 2026 新接入数据源连通性与解析")
    parser.add_argument(
        "--domain",
        choices=("all", "anime", "movie", "subtitle", "audio", "streaming", "cloud"),
        default="all",
        help="选择探测的媒体分类",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main_async(args.domain, args.json)))


if __name__ == "__main__":
    main()
