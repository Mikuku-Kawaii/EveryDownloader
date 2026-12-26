"""YTS、EZTV、Torrents-CSV、Knaben（电影/剧集/动画）和 Blender 开放电影目录。"""

import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from app.config import sanitize_filename
from app.core.models import EngineType, MediaCategory, MediaDownloadPayload, MediaItem, format_bytes
from app.providers.anime.nyaa import (
    NyaaProvider,
    _anime_item,
    _filter_anime,
    _magnet,
    _nonnegative_int,
    _published_at,
    _quality_matches,
    _rss_items,
)
from app.providers.audio import http_url, item_id
from app.providers.movie.tpb import _TRACKERS, _quality_tags
from app.providers.public_catalog import CatalogProvider, page_items
from app.providers.torrent_feeds import bt_hash

_YTS_ENDPOINTS = (
    "https://movies-api.accel.li/api/v2/list_movies.json",
    "https://yts.rs/api/v2/list_movies.json",
)


def _release(source, title, info, size, seeders, **fields):
    """为可识别的电影或剧集版本生成种子载荷。"""
    magnet = _magnet(info, title, _TRACKERS)
    if not title or not magnet:
        return None
    size = _nonnegative_int(size)
    return MediaItem(
        id=item_id(source, info.lower()),
        provider=source,
        category=MediaCategory.MOVIE,
        title=title,
        cover_word=title[:12],
        size_bytes=size,
        size_text=format_bytes(size) if size else "",
        seeders=_nonnegative_int(seeders),
        quality_tags=_quality_tags(title),
        preferred_engine=EngineType.ARIA2,
        download_payload={
            "magnet": fields.pop("magnet", None) or magnet,
            "torrent_url": fields.pop("torrent_url", None),
        },
        **fields,
    )


_ALWAYS_NOISE_RE = re.compile(
    r"(?<![a-z0-9])(?:cosplay|photobook|porn|hentai|jav|erotica|naturist|naturiste|nudist)(?![a-z0-9])",
    re.I,
)
_SOFT_NOISE_RE = re.compile(
    r"(?<![a-z0-9])(?:xxx|epub|mobi|azw3|pdf|audiobooks?|ebooks?|books|novels|book\s*\d+(?:\s*[-~]\s*\d+)?|repack|fitgirl|dodi|crack|keygen|apk|dmg)(?![a-z0-9])",
    re.I,
)
_VIDEO_HINT_RE = re.compile(
    r"(?<![a-z0-9])(?:2160p|1080[pi]|720p|480p|4k|uhd|blu[ -]?ray|bdrip|web-dl|webrip|remux|hdtv|x264|x265|hevc|av1|mkv|mp4)(?![a-z0-9])",
    re.I,
)


def is_movie_noise(title: str, *, has_imdb: bool = False) -> bool:
    """过滤非影视资源噪音；若结果已携带明确 IMDb 编号或合法正片特征（如 xXx 1080p BluRay）则予以保留。"""
    if has_imdb:
        return False
    if _ALWAYS_NOISE_RE.search(title):
        return True
    return bool(_SOFT_NOISE_RE.search(title) and not _VIDEO_HINT_RE.search(title))


def movie_quality_search_term(quality: str) -> str:
    """将界面画质选项转换为影视站点通用的检索词。"""
    q_norm = quality.casefold().strip()
    if not q_norm or q_norm == "all" or q_norm.startswith("全部"):
        return ""
    mapping = {
        "4k": "2160p",
        "2160p": "2160p",
        "4k remux": "2160p remux",
        "4k web-dl": "2160p web-dl",
        "1080p bluray": "1080p bluray",
        "1080p": "1080p",
        "720p": "720p",
        "剧集合集": "complete season",
    }
    return mapping.get(q_norm, quality.strip())


def _is_specialized_torrent_quality(quality: str) -> bool:
    """判断是否为仅商业光盘/流媒体/剧集种子源适用的专项筛选条件。"""
    return quality.casefold().strip() in {"4k remux", "4k web-dl", "1080p bluray", "剧集合集"}


def _matches(item, filters):
    """保留满足画质、最低做种人数且非明显噪音的版本。"""
    has_imdb = bool(item and getattr(item.metadata, "imdb_id", None))
    return (
        item
        and not is_movie_noise(item.title, has_imdb=has_imdb)
        and (item.seeders or 0) >= (filters.get("min_seeders") or 0)
        and _quality_matches(item, filters.get("quality") or "")
    )


async def knaben_search(
    reader,
    categories: list[int],
    query: str,
    page: int,
    *,
    size: int = 24,
) -> list[dict]:
    """统一查询 Knaben API，强制开启成人内容与不安全过滤。"""
    body: dict = {
        "categories": categories,
        "order_by": "seeders",
        "order_direction": "desc",
        "from": (page - 1) * size,
        "size": size,
        "hide_unsafe": True,
        "hide_xxx": True,
    }
    if query:
        body.update(search_type="100%", search_field="title", query=query)
    r = await reader.post("https://api.knaben.org/v1", body)
    hits = r.json().get("hits")
    if not isinstance(hits, list):
        raise ValueError("Knaben 目录响应无效")
    return hits


class NyaaLiveProvider(CatalogProvider):
    name = "nyaa_live"
    display_name = "Nyaa 真人影视"
    supported_categories = [MediaCategory.MOVIE]
    preferred_engine = EngineType.ARIA2

    async def fetch(self, reader, query, filters, page):
        """读取真人影视分类的实际种子、画质及做种信息。"""
        response = await reader.get("https://nyaa.si/", {"page": "rss", "c": "4_0", "q": query})
        items = []
        for row in _rss_items(response.content):
            item = NyaaProvider.parse_release(row, self.name)
            if _matches(item, filters):
                item.category = MediaCategory.MOVIE
                item.subtitle = self.display_name
                items.append(item)
        return page_items(items, page)


class NasaProvider(CatalogProvider):
    name = "nasa"
    display_name = "NASA 影像库"
    supported_categories = [MediaCategory.MOVIE]
    preferred_engine = EngineType.HTTP_TREE

    async def fetch(self, reader, query, filters, page):
        """检索航天纪录影像，从资源清单读取完整影片。"""
        if filters.get("min_seeders") or _is_specialized_torrent_quality(filters.get("quality") or ""):
            return []
        params = {"media_type": "video", "page_size": 8, "page": page}
        if query:
            params["q"] = query
        response = await reader.get("https://images-api.nasa.gov/search", params)
        rows = response.json().get("collection", {}).get("items")
        if not isinstance(rows, list):
            raise ValueError("NASA 影像目录响应无效")
        return [item for item in await reader.gather(self._video(reader, row) for row in rows) if _matches(item, filters)]

    async def _video(self, reader, row):
        """仅从官方清单选取原片或完整转码版本。"""
        data = next(iter(row.get("data") or []), {})
        identity, title = data.get("nasa_id"), data.get("title")
        manifest = row.get("href") or ""
        if not identity or not title or urlsplit(manifest).hostname != "images-assets.nasa.gov":
            return None
        links = (await reader.get(manifest)).json()
        if not isinstance(links, list):
            raise ValueError("NASA 视频文件清单无效")
        videos = [link for link in links if isinstance(link, str) and urlsplit(link).hostname == "images-assets.nasa.gov"]
        video = next((link for suffix in ("~orig.mp4", "~large.mp4", "~medium.mp4", "~small.mp4")
                      for link in videos if urlsplit(link).path.lower().endswith(suffix)), None)
        if not video:
            return None
        cover = next((x.get("href") for x in row.get("links") or [] if x.get("render") == "image"), None)
        return MediaItem(
            id=item_id(self.name, identity), provider=self.name, category=MediaCategory.MOVIE,
            title=title, subtitle=self.display_name, cover_url=cover, quality_tags=_quality_tags(title),
            published_at=_published_at(data.get("date_created") or ""), preferred_engine=self.preferred_engine,
            download_payload={"url": video, "filename": sanitize_filename(title) + ".mp4"},
        )


class YtsProvider(CatalogProvider):
    name = "yts"
    display_name = "YTS"
    supported_categories = [MediaCategory.MOVIE]
    preferred_engine = EngineType.ARIA2

    async def fetch(self, reader, query, filters, page):
        """切换官方新端点 movies-api.accel.li + yts.rs 备镜，支持按画质下推与片名/IMDb 查询。"""
        quality = str(filters.get("quality") or "").strip()
        q_norm = quality.casefold()
        if q_norm in {"4k remux", "剧集合集"}:
            return []
        params: dict[str, Any] = {
            "limit": 20,
            "page": page,
            "sort_by": "seeds" if filters.get("sort") in ("做种数优先", "seeders") else "date_added",
        }
        if "4k" in q_norm or "2160p" in q_norm:
            params["quality"] = "2160p"
        elif "1080p" in q_norm:
            params["quality"] = "1080p"
        elif "720p" in q_norm:
            params["quality"] = "720p"
        if query:
            params["query_term"] = query
        try:
            r = await reader.get(_YTS_ENDPOINTS[0], params)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code < 500:
                raise
            r = await reader.get(_YTS_ENDPOINTS[1], params)
        except httpx.RequestError:
            r = await reader.get(_YTS_ENDPOINTS[1], params)

        data = r.json()
        if data.get("status") != "ok" or not isinstance(data.get("data"), dict):
            raise ValueError("YTS 电影目录响应无效")
        type_labels = {"web": "WEB-DL", "bluray": "BluRay"}
        items = []
        for movie in data["data"].get("movies") or []:
            name = movie.get("title_long") or movie.get("title")
            if not name:
                continue
            for row in movie.get("torrents") or []:
                raw_type = str(row.get("type") or "").strip()
                norm_type = type_labels.get(raw_type.casefold(), raw_type)
                title = " ".join(filter(None, (name, row.get("quality"), norm_type, row.get("video_codec"))))
                it = _release(
                    self.name,
                    title,
                    str(row.get("hash") or ""),
                    row.get("size_bytes"),
                    row.get("seeds"),
                    torrent_url=http_url(str(r.url), row.get("url")),
                    subtitle=self.display_name,
                    metadata={"imdb_id": movie.get("imdb_code"), "release_year": movie.get("year"),
                              "rating": movie.get("rating") or None, "rating_count": movie.get("rating_count")},
                    published_at=_published_at(row.get("date_uploaded") or ""),
                    cover_url=http_url(str(r.url), movie.get("medium_cover_image")),
                )
                if _matches(it, filters):
                    items.append(it)
        return items


class KnabenProvider(CatalogProvider):
    name = "knaben"
    display_name = "Knaben"
    supported_categories = [MediaCategory.MOVIE]
    preferred_engine = EngineType.ARIA2

    async def fetch(self, reader, query, filters, page):
        """按片名及画质词补搜电影类种子（cat=3000000），并保留聚合站给出的原始发布来源。"""
        quality = str(filters.get("quality") or "")
        if quality.casefold().strip() == "剧集合集":
            return []
        quality_term = movie_quality_search_term(quality)
        effective_query = query or quality_term
        size = 50 if quality_term else 40
        hits = await knaben_search(reader, [3000000], effective_query, page, size=size)
        items = []
        for row in hits:
            if not str(row.get("category")).lower().startswith("movies"):
                continue
            magnet = row.get("magnetUrl") or ""
            magnet_hash = bt_hash(magnet)
            info = magnet_hash or str(row.get("hash") or "")
            it = _release(
                self.name,
                row.get("title") or "",
                info,
                row.get("bytes"),
                row.get("seeders"),
                magnet=magnet if magnet_hash else None,
                subtitle=row.get("cachedOrigin") or self.display_name,
                published_at=_published_at(row.get("date") or ""),
            )
            if _matches(it, filters):
                items.append(it)
        return items


class KnabenTvProvider(CatalogProvider):
    name = "knaben_tv"
    display_name = "Knaben TV"
    supported_categories = [MediaCategory.MOVIE]
    preferred_engine = EngineType.ARIA2

    async def fetch(self, reader, query, filters, page):
        """聚合检索美剧/英剧/纪录片剧集种子（cat=2000000），支持画质筛选词下推。"""
        quality = str(filters.get("quality") or "")
        quality_term = movie_quality_search_term(quality)
        effective_query = query or quality_term
        size = 50 if quality_term else 40
        hits = await knaben_search(reader, [2000000], effective_query, page, size=size)
        items = []
        for row in hits:
            category = str(row.get("category") or "").lower()
            if category and not (category.startswith("tv") or "series" in category):
                continue
            magnet = row.get("magnetUrl") or ""
            magnet_hash = bt_hash(magnet)
            info = magnet_hash or str(row.get("hash") or "")
            it = _release(
                self.name,
                row.get("title") or "",
                info,
                row.get("bytes"),
                row.get("seeders"),
                magnet=magnet if magnet_hash else None,
                subtitle=row.get("cachedOrigin") or self.display_name,
                published_at=_published_at(row.get("date") or ""),
            )
            if _matches(it, filters):
                items.append(it)
        return items


class KnabenAnimeProvider(CatalogProvider):
    name = "knaben_anime"
    display_name = "Knaben Anime"
    supported_categories = [MediaCategory.ANIME]
    preferred_engine = EngineType.ARIA2

    async def fetch(self, reader, query, filters, page):
        """检索 Knaben 动画分类种子，补全旧番合集做种排序。"""
        hits = await knaben_search(reader, [6000000], query, page)
        items = []
        for row in hits:
            title = str(row.get("title") or "").strip()
            magnet = row.get("magnetUrl") or ""
            info = bt_hash(magnet) or str(row.get("hash") or "")
            if not title or not info:
                continue
            final_magnet = magnet if bt_hash(magnet) else _magnet(info, title, _TRACKERS)
            if not final_magnet:
                continue
            size = _nonnegative_int(row.get("bytes"))
            item = _anime_item(
                self.name,
                info.lower(),
                title,
                size_bytes=size,
                size_text=format_bytes(size) if size else "",
                seeders=_nonnegative_int(row.get("seeders")),
                published_at=_published_at(row.get("date") or ""),
                subtitle_text=str(row.get("cachedOrigin") or ""),
                payload=MediaDownloadPayload(magnet=final_magnet),
            )
            item.metadata.info_hash = info.lower()
            items.append(item)
        return _filter_anime(items, filters, page)


class EztvProvider(CatalogProvider):
    name = "eztv"
    display_name = "EZTV"
    supported_categories = [MediaCategory.MOVIE]
    preferred_engine = EngineType.ARIA2

    async def fetch(self, reader, query, filters, page):
        """按 IMDb 编号或剧集关键词查询 EZTV 分集种子。"""
        params: dict[str, object] = {"limit": 50 if query else 25, "page": page}
        imdb_match = re.fullmatch(r"(?:tt)?(\d+)", query, re.I)
        if imdb_match:
            params["imdb_id"] = imdb_match[1].zfill(7)
        response = await reader.get("https://eztvx.to/api/get-torrents", params)
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("EZTV 剧集目录响应无效")
        rows = data.get("torrents") or []
        if not isinstance(rows, list):
            raise ValueError("EZTV 剧集目录响应无效")

        words = [w for w in re.findall(r"[^\W_]+", query.casefold()) if w] if query and not imdb_match else []
        items = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            title = str(row.get("title") or row.get("filename") or "").strip()
            if not title:
                continue
            if words and not all(w in title.casefold() for w in words):
                continue
            magnet = str(row.get("magnet_url") or "")
            info = bt_hash(magnet) or str(row.get("hash") or "").strip()
            if not info:
                continue
            raw_imdb = str(row.get("imdb_id") or "").strip()
            imdb_id = f"tt{raw_imdb.zfill(7)}" if raw_imdb.isdigit() else None
            unix_ts = _nonnegative_int(row.get("date_released_unix"))
            published = datetime.fromtimestamp(unix_ts, timezone.utc) if unix_ts else None
            season = str(row.get("season") or "").strip()
            ep = str(row.get("episode") or "").strip()
            ep_label = f"S{season.zfill(2)}E{ep.zfill(2)}" if season.isdigit() and ep.isdigit() and season != "0" else ""
            it = _release(
                self.name,
                title,
                info,
                row.get("size_bytes"),
                row.get("seeds"),
                magnet=magnet if bt_hash(magnet) else None,
                torrent_url=http_url("https://eztvx.to", row.get("torrent_url")),
                subtitle=" · ".join(filter(None, (self.display_name, ep_label))),
                metadata={"imdb_id": imdb_id} if imdb_id else {},
                published_at=published,
            )
            if _matches(it, filters):
                items.append(it)
        return items[:25]


class TorrentsCsvProvider(CatalogProvider):
    name = "torrents_csv"
    display_name = "Torrents-CSV"
    supported_categories = [MediaCategory.MOVIE]
    preferred_engine = EngineType.ARIA2

    async def fetch(self, reader, query, filters, page):
        """检索开源全网 DHT 索引 Torrents-CSV，空词时按所选画质检索。"""
        quality_term = movie_quality_search_term(filters.get("quality") or "")
        term = query or quality_term or "1080p"
        response = await reader.get(
            "https://torrents-csv.com/service/search",
            {"q": term, "size": 50},
        )
        data = response.json()
        rows = data.get("torrents") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise ValueError("Torrents-CSV 响应格式无效")
        items = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            title = str(row.get("name") or "").strip()
            info = str(row.get("infohash") or "").strip()
            unix_ts = _nonnegative_int(row.get("created_unix"))
            published = datetime.fromtimestamp(unix_ts, timezone.utc) if unix_ts else None
            it = _release(
                self.name,
                title,
                info,
                row.get("size_bytes"),
                row.get("seeders"),
                subtitle=self.display_name,
                published_at=published,
            )
            if _matches(it, filters):
                items.append(it)
        return page_items(items, page, 25)


class BlenderProvider(CatalogProvider):
    name = "blender"
    display_name = "Blender Open Movies"
    supported_categories = [MediaCategory.MOVIE]
    preferred_engine = EngineType.HTTP_TREE
    base = "https://video.blender.org"
    channel = "blender_open_movies"

    async def fetch(self, reader, query, filters, page):
        """从官方频道取片，只使用作者开放下载的渐进式视频文件。"""
        if filters.get("min_seeders") or _is_specialized_torrent_quality(filters.get("quality") or ""):
            return []
        params = {"start": (page - 1) * 8, "count": 8}
        if query:
            route = "/api/v1/search/videos"
            params.update(search=query, isLocal="true")
        else:
            route = f"/api/v1/video-channels/{self.channel}/videos"
        rows = (await reader.get(self.base + route, params)).json()["data"]

        async def film(row):
            """读取电影可直接下载的版本，按请求画质选择分辨率。"""
            video = (await reader.get(f"{self.base}/api/v1/videos/{row['uuid']}")).json()
            if video.get("downloadEnabled") is not True:
                return None
            title = video["name"]
            files = list(video.get("files") or [])
            for playlist in video.get("streamingPlaylists") or []:
                files.extend(playlist.get("files") or [])
            for f in sorted(files, key=lambda f: (f.get("resolution") or {}).get("id") or 0, reverse=True):
                url = http_url(self.base, f.get("fileDownloadUrl") or f.get("fileUrl"))
                suffix_match = re.search(r"\.(mp4|webm)(?:[?#]|$)", url or "", re.I)
                if not suffix_match:
                    continue
                suffix = suffix_match[1]
                resolution = (f.get("resolution") or {}).get("label") or ""
                size = _nonnegative_int(f.get("size"))
                it = MediaItem(
                    id=item_id(self.name, row["uuid"]), provider=self.name, category=MediaCategory.MOVIE,
                    title=title, subtitle=self.display_name, cover_url=http_url(self.base, video.get("thumbnailPath")),
                    published_at=_published_at(video.get("publishedAt") or ""), size_bytes=size,
                    size_text=format_bytes(size) if size else "", quality_tags=_quality_tags(resolution) or [resolution],
                    preferred_engine=self.preferred_engine, download_payload={
                        "url": url, "filename": sanitize_filename(title) + "." + suffix, "size_bytes": size,
                    },
                )
                if _matches(it, filters):
                    return it
            return None

        return [
            item
            for item in await reader.gather(
                film(row) for row in rows if (row.get("channel") or {}).get("name") == self.channel and row.get("uuid")
            )
            if item
        ]
