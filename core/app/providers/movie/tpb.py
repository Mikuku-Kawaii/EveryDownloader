"""The Pirate Bay 的公开电影搜索接口。"""

import asyncio
import re
from datetime import datetime, timezone
from difflib import SequenceMatcher
from hashlib import sha256
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel

from app.core.cache import ApiResponseCache, api_cache_key
from app.core.models import (
    AppSettings, EngineType, MediaCategory, MediaDownloadPayload, MediaItem, MediaMetadata, ProviderHealth,
    format_bytes,
)
from app.providers.anime.nyaa import _magnet, _matches_pattern, _nonnegative_int, _quality_matches
from app.providers.base import BaseProvider, build_http_client
from app.providers.movie.tmdb import _API, _IMDB_SUGGESTION, _POSTER, _TVMAZE, _is_dune_part_two, _title_key

_PAGE_SIZE = 25
_COVER_TIMEOUT = 4.0
_METAHUB_POSTER = "https://images.metahub.space/poster/small/{imdb_id}/img"
_THEMES = ("slate", "stone", "sand", "plum", "sage")


class _MoviePoster(BaseModel):
    """托管于 ApiResponseCache 的电影海报记录。"""

    url: str
    imdb_id: str | None = None
_RELEASE_TAG = re.compile(
    r"\b(?:2160p|1080[pi]|720p|480p|4k|uhd|blu[ -]?ray|bdrip|web[ -]?(?:dl|rip)|"
    r"[hx][ -]?26[45]|hevc|remux|hdr(?:10\+?)?|dolby vision|atmos|xvid|divx|hdtv)\b", re.I,
)
_EPISODE_TAG = re.compile(
    r"\b(?:S\d{1,2}(?:E\d{1,3}(?:[-~]E?\d{1,3})?)?|Season\s*\d+|Episode\s*\d+|COMPLETE(?:\s+SERIES)?|Mini[- ]?Series)\b",
    re.I,
)
_TRACKERS = (
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.demonii.com:1337/announce",
)
_SNAPSHOT = (
    ("oppenheimer", "Oppenheimer (2023) 2160p BluRay x265 HDR", 23.6, 1180),
    ("interstellar", "Interstellar (2014) 1080p BluRay x265", 8.2, 1040),
    ("blade-runner-2049", "Blade Runner 2049 (2017) 2160p BluRay REMUX HDR", 54.3, 760),
    ("spirited-away", "Spirited Away (2001) 1080p BluRay x265", 5.4, 690),
    ("dune-part-two", "沙丘 2 · Dune: Part Two (2024) 2160p WEB-DL Dolby Vision Atmos", 18.9, 890),
)


def _movie_title(title: str) -> tuple[str, str]:
    """提取干净片名和发行年份，剥离发布组、季集标签与编码后缀以准确匹配封面。"""
    title = re.sub(r"^(?:\s*[\[【][^\]】]{1,32}[\]】])+", " ", title)
    title = re.sub(r"[._]+", " ", title)
    title = re.sub(r"[\[(]((?:19|20)\d{2})[\])]", r" \1 ", title)
    title = re.sub(r"\[[^\]]*\]|【[^】]*】|\([^)]*\)", " ", title)
    title = _RELEASE_TAG.split(title, maxsplit=1)[0]
    title = _EPISODE_TAG.split(title, maxsplit=1)[0]
    year = ""
    for match in reversed(list(re.finditer(r"\b(?:19|20)\d{2}\b", title))):
        if title[:match.start()].strip(" -") and int(match[0]) <= datetime.now().year + 1:
            year, title = match[0], title[:match.start()]
            break
    title = title.rsplit(" · ", 1)[-1]
    return " ".join(title.split()).strip(" -–—:"), year


def _placeholder(item_id: str, title: str) -> dict[str, str]:
    """按稳定主键配色，缺图时显示短片名。"""
    theme = _THEMES[sha256(item_id.encode()).digest()[0] % len(_THEMES)]
    return {"cover_theme": theme, "cover_word": (_movie_title(title)[0] or "电影")[:14]}


async def _movie_poster(
    client: httpx.AsyncClient, title: str, year: str, imdb_id: str | None, api_key: str,
) -> tuple[str, str | None] | None:
    """依次通过 IMDb、TMDB、TVMaze 与 Metahub 补全电影或剧集海报。"""
    query = imdb_id or title
    matched_imdb = imdb_id if imdb_id and re.fullmatch(r"tt\d+", imdb_id) else None
    try:
        response = await client.get(f"{_IMDB_SUGGESTION}/{quote(query, safe='')}.json")
        suggestions = response.raise_for_status().json().get("d") or []
        clean_query = _title_key(title)
        best_fuzzy: tuple[float, dict[str, Any]] | None = None
        for row in suggestions:
            if not isinstance(row, dict) or not re.fullmatch(r"tt\d+", str(row.get("id"))):
                continue
            if row.get("qid") in ("tvEpisode", "videoGame") and not imdb_id:
                continue
            if imdb_id and row["id"] != imdb_id:
                continue
            if not imdb_id:
                if year and row.get("y") and str(row["y"]) != year:
                    continue
                row_key = _title_key(str(row.get("l") or ""))
                if not row_key:
                    continue
                if row_key != clean_query:
                    ratio = SequenceMatcher(None, clean_query, row_key).ratio()
                    if ratio >= 0.84 and (best_fuzzy is None or ratio > best_fuzzy[0]):
                        best_fuzzy = (ratio, row)
                    continue
            matched_imdb = matched_imdb or row["id"]
            image = row.get("i")
            poster = image.get("imageUrl") if isinstance(image, dict) else None
            if isinstance(poster, str) and poster.startswith(("https://", "http://")):
                return poster.replace("_V1_.jpg", "_V1_UX500_.jpg"), row["id"]
        if best_fuzzy is not None:
            row = best_fuzzy[1]
            matched_imdb = matched_imdb or row["id"]
            image = row.get("i")
            poster = image.get("imageUrl") if isinstance(image, dict) else None
            if isinstance(poster, str) and poster.startswith(("https://", "http://")):
                return poster.replace("_V1_.jpg", "_V1_UX500_.jpg"), row["id"]
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        pass
    if api_key and title:
        params = {"api_key": api_key, "query": title}
        if year:
            params["year"] = year
        response = await client.get(f"{_API}/search/movie", params=params)
        for row in response.raise_for_status().json().get("results") or []:
            path = row.get("poster_path") if isinstance(row, dict) else None
            if isinstance(path, str) and path.startswith("/"):
                return _POSTER + path, imdb_id
    if title:
        try:
            tv = await client.get(f"{_TVMAZE}/singlesearch/shows", params={"q": title})
            if tv.status_code == 200:
                show = tv.json()
                if isinstance(show, dict):
                    show_year = str(show.get("premiered") or "")[:4]
                    if not year or not show_year or show_year == year:
                        externals = show.get("externals") or {}
                        tv_imdb = externals.get("imdb") if isinstance(externals, dict) else None
                        valid_imdb = tv_imdb if isinstance(tv_imdb, str) and re.fullmatch(r"tt\d+", tv_imdb) else None
                        image = show.get("image") or {}
                        poster = (image.get("medium") or image.get("original")) if isinstance(image, dict) else None
                        if isinstance(poster, str) and poster.startswith(("https://", "http://")):
                            return poster, matched_imdb or valid_imdb
        except Exception:
            pass
    if title:
        try:
            it_res = await client.get(
                "https://itunes.apple.com/search",
                params={"term": f"{title} {year}".strip(), "media": "movie", "limit": 1},
            )
            if it_res.status_code == 200:
                rows = it_res.json().get("results") or []
                if rows and isinstance(rows[0], dict):
                    art = rows[0].get("artworkUrl100")
                    if isinstance(art, str) and art.startswith(("https://", "http://")):
                        return re.sub(r"/\d+x\d+bb\.[^/?#]+", "/600x600bb.jpg", art), matched_imdb
        except Exception:
            pass
    if matched_imdb:
        return _METAHUB_POSTER.format(imdb_id=matched_imdb), matched_imdb
    return None


async def _fill_movie_covers(
    items: list[MediaItem],
    settings: AppSettings,
    cache: ApiResponseCache[BaseModel] | None = None,
    *,
    max_groups: int = 16,
    known_poster: tuple[str, str | None] | None = None,
) -> None:
    """当前页内合并同片发行版，限时查询前 max_groups 部影片并复用统一缓存中的高清海报。"""
    groups: dict[tuple[str, str], list[MediaItem]] = {}
    for item in items:
        if item.cover_url:
            continue
        title, year = _movie_title(item.title)
        imdb_id = getattr(item.metadata, "imdb_id", None)
        if known_poster and known_poster[1] and imdb_id == known_poster[1]:
            item.cover_url = known_poster[0]
            continue
        key = (imdb_id, "") if imdb_id else (_title_key(title), year)
        if key[0]:
            groups.setdefault(key, []).append(item)

    def apply(group: list[MediaItem], poster: tuple[str, str | None]) -> None:
        """将图片和已确认的编号写回同片的所有版本。"""
        url, imdb_id = poster
        for item in group:
            item.cover_url = url
            if imdb_id:
                item.metadata.imdb_id = imdb_id

    pending = {}
    for index, (key, group) in enumerate(groups.items()):
        cached = cache.get("movie-cover", api_cache_key(settings, *key)) if cache is not None else None
        if isinstance(cached, _MoviePoster):
            apply(group, (cached.url, cached.imdb_id))
        elif index < max_groups:
            pending[key] = group
    if not pending:
        return

    slots = asyncio.Semaphore(6)
    try:
        async with asyncio.timeout(_COVER_TIMEOUT), build_http_client(settings, timeout=_COVER_TIMEOUT) as client:
            async def fetch(key: tuple[str, str], group: list[MediaItem]) -> None:
                """每组只请求一次，成功后立即回填，保留其他组的剩余时间。"""
                item = group[0]
                title, year = _movie_title(item.title)
                async with slots:
                    poster = await _movie_poster(
                        client, title, year, getattr(item.metadata, "imdb_id", None), settings.tmdb_api_key.strip(),
                    )
                if poster:
                    apply(group, poster)
                    if cache is not None:
                        cache.set(
                            "movie-cover",
                            api_cache_key(settings, *key),
                            _MoviePoster(url=poster[0], imdb_id=poster[1]),
                            ttl_seconds=1800,
                        )

            # 单个上游请求失败不应中断本页其余影片的查询。
            await asyncio.gather(*(fetch(key, group) for key, group in pending.items()), return_exceptions=True)
    except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, ValueError):
        pass


def _quality_tags(title: str) -> list[str]:
    """识别电影发行版的分辨率、来源和视听规格。"""
    tags = []
    for resolution, pattern in (("4K", r"2160p|4k|uhd"), ("1080P", r"1080p"), ("720P", r"720p")):
        if _matches_pattern(pattern, title):
            tags.append(resolution)
            break
    for label, pattern in (
        ("REMUX", r"remux"),
        ("WEB-DL", r"web(?:[. _-]?(?:dl|rip))?|\bweb\b"),
        ("BluRay", r"blu[. _-]?ray|bdrip|brrip"),
    ):
        if _matches_pattern(pattern, title):
            if tags:
                tags[0] += f" {label}"
            else:
                tags.append(label)
            break
    for label, pattern in (
        ("x265", r"[hx][. _-]?265|hevc"), ("10bit", r"10[. _-]?bit"),
        ("Dolby Vision", r"dolby[. _-]?vision|dv|dovi"), ("HDR", r"hdr(?:10\+?)?"), ("Atmos", r"atmos"),
    ):
        if _matches_pattern(pattern, title):
            tags.append(label)
    return tags


def _tpb_catalog_target(query: str, quality: str) -> tuple[str, dict[str, str], str]:
    """根据片名或空词画质偏好选择 TPB 上游目录/搜索接口。"""
    if query:
        return "https://apibay.org/q.php", {"q": query, "cat": "200"}, ""
    q_norm = quality.casefold().strip()
    if q_norm in {"4k", "2160p"}:
        return "https://apibay.org/precompiled/data_top100_211.json", {}, "top211"
    if q_norm == "4k remux":
        return "https://apibay.org/q.php", {"q": "2160p remux", "cat": "200"}, "q_4k_remux"
    if q_norm == "4k web-dl":
        return "https://apibay.org/q.php", {"q": "2160p web-dl", "cat": "200"}, "q_4k_webdl"
    if q_norm == "1080p bluray":
        return "https://apibay.org/q.php", {"q": "1080p bluray", "cat": "200"}, "q_1080p_bluray"
    if q_norm in {"剧集合集", "series", "collection"}:
        return "https://apibay.org/precompiled/data_top100_208.json", {}, "top208"
    return "https://apibay.org/precompiled/data_top100_207.json", {}, ""


class _MovieCatalog(BaseModel):
    """保存尚未筛选或分页的同片名结果。"""

    items: list[MediaItem]
    message: str | None = None


class TpbProvider(BaseProvider):
    """通过 apibay JSON 接口查询电影种子。"""

    name = "tpb"
    display_name = "The Pirate Bay"
    supported_categories = [MediaCategory.MOVIE]
    preferred_engine = EngineType.ARIA2

    def __init__(self, cache: ApiResponseCache[BaseModel] | None = None) -> None:
        """与接口共享缓存容量、显式刷新和清理操作。"""
        self._cache = cache if cache is not None else ApiResponseCache[BaseModel]()

    async def _fetch_catalog(self, query: str, settings: AppSettings, *, quality: str = "") -> tuple[_MovieCatalog, int]:
        """取回候选集，使不同排序和页码复用同一份上游响应；空关键词下按画质路由 4K/剧集榜单。"""
        message = None
        url, params, _ = _tpb_catalog_target(query, quality)
        try:
            async with build_http_client(settings) as client:
                response = await client.get(url, params=params or None)
                response.raise_for_status()
            data = response.json()
            if not isinstance(data, list):
                raise ValueError("响应缺少电影结果列表")
            items = [item for row in data if isinstance(row, dict) and (item := self._parse_item(row))]
        except (httpx.HTTPError, ValueError):
            items = self._snapshot(query)
            message = "无法读取 The Pirate Bay，已切换至离线快照。请检查网络或代理设置"

        return _MovieCatalog(items=items, message=message), 30 if message or not items else 300

    async def search(
        self, query: str, filters: dict[str, Any], page: int, settings: AppSettings
    ) -> tuple[list[MediaItem], ProviderHealth]:
        """先在完整候选集上筛选排序，再截取当前页并补充海报。"""
        query = query.strip()
        quality = str(filters.get("quality") or "")
        _, _, variant = _tpb_catalog_target(query, quality)
        key = api_cache_key(settings, query, variant) if variant else api_cache_key(settings, query)
        catalog = None if filters.get("refresh") else self._cache.get("movie-catalog", key)
        if not isinstance(catalog, _MovieCatalog):
            catalog = await asyncio.shield(self._cache.refresh(
                "movie-catalog", key, lambda: self._fetch_catalog(query, settings, quality=quality),
            ))
        assert isinstance(catalog, _MovieCatalog)
        quality = filters.get("quality") or ""
        minimum = _nonnegative_int(filters.get("min_seeders")) or 0
        items = [
            item for item in catalog.items
            if _quality_matches(item, quality) and (item.seeders or 0) >= minimum
        ]
        if match := filters.get("movie_match"):
            items = [item for item in items if match(item)]
            if filters.get("sort") in (None, "相关度"):
                items.sort(key=match, reverse=True)
        sort = str(filters.get("sort") or "").strip().casefold()
        if sort in ("latest", "date", "published_at", "最新发布", "最新发布时间"):
            items.sort(key=lambda item: item.published_at.timestamp() if item.published_at else float("-inf"), reverse=True)
        elif sort in ("size", "size_asc", "体积升序", "文件体积升序"):
            items.sort(key=lambda item: item.size_bytes if item.size_bytes is not None else float("inf"))
        elif sort in ("seeders", "seeders_desc", "做种数优先"):
            items.sort(key=lambda item: item.seeders if item.seeders is not None else -1, reverse=True)
        start = (page - 1) * _PAGE_SIZE
        items = [item.model_copy(deep=True) for item in items[start:start + _PAGE_SIZE]]
        await _fill_movie_covers(items, settings, self._cache)
        return items, ProviderHealth(ok=catalog.message is None, count=len(items), message=catalog.message)

    def _parse_item(self, row: dict[str, Any]) -> MediaItem | None:
        """读取种子信息并跳过接口的无结果占位条目。"""
        title = str(row.get("name") or "").strip()
        magnet = _magnet(str(row.get("info_hash") or "").strip(), title, _TRACKERS)
        if not title or magnet is None or str(row.get("id")) == "0":
            return None
        size = _nonnegative_int(row.get("size"))
        added = _nonnegative_int(row.get("added"))
        try:
            published_at = datetime.fromtimestamp(added, timezone.utc) if added else None
        except (ValueError, OverflowError, OSError):
            published_at = None
        item_id = f"{self.name}-{row.get('id') or row['info_hash']}"
        imdb = str(row.get("imdb") or "").strip()
        return MediaItem(
            id=item_id, provider=self.name, **_placeholder(item_id, title),
            metadata=MediaMetadata(imdb_id=imdb) if re.fullmatch(r"tt\d+", imdb) else MediaMetadata(),
            category=MediaCategory.MOVIE, title=title, seeders=_nonnegative_int(row.get("seeders")),
            size_bytes=size, size_text=format_bytes(size) if size is not None else "",
            quality_tags=_quality_tags(title), published_at=published_at, preferred_engine=self.preferred_engine,
            download_payload=MediaDownloadPayload(magnet=magnet),
        )

    def _snapshot(self, query: str) -> list[MediaItem]:
        """返回热门电影快照，可按不区分大小写的片名子串筛选。"""
        query = "dune: part two" if _is_dune_part_two(query) else query.casefold()
        return [
            MediaItem(
                id=f"{self.name}-offline-{key}", provider=self.name, category=MediaCategory.MOVIE,
                title=title, seeders=seeders, size_bytes=round(size * 1024**3), size_text=f"{size:g} GiB",
                **_placeholder(f"{self.name}-offline-{key}", title),
                quality_tags=_quality_tags(title), preferred_engine=self.preferred_engine,
                metadata=MediaMetadata(is_fallback=True),
            )
            for key, title, size, seeders in _SNAPSHOT
            if query in title.casefold()
        ]
