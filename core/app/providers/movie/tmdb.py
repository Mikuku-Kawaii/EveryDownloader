"""TMDB 电影元数据查询与离线示例。"""

import re
from difflib import SequenceMatcher
from unicodedata import normalize
from urllib.parse import quote

import httpx

from app.core.models import AppSettings, MovieMeta
from app.providers.base import MovieMetaProvider, build_http_client

_API = "https://api.themoviedb.org/3"
_POSTER = "https://image.tmdb.org/t/p/w500"
_IMDB_SUGGESTION = "https://v3.sg.media-imdb.com/suggestion/x"
_DUNE_IMDB = "tt15239678"
_OTHER_SNAPSHOTS = (
    (
        ("interstellar", "星际穿越", "星際穿越", "tt0816692"),
        "星际穿越", "Interstellar", 2014, "tt0816692", 8.5, "INTERSTELLAR",
        "一组探险家穿越虫洞，寻找适合人类居住的新家园。",
    ),
    (
        ("oppenheimer", "奥本海默", "奧本海默", "tt15398776"),
        "奥本海默", "Oppenheimer", 2023, "tt15398776", 8.0, "OPPENHEIMER",
        "物理学家奥本海默带领曼哈顿计划团队，并面对研究成果带来的后果。",
    ),
)


def _title_key(value: str) -> str:
    """忽略标点、空格和全角字符，比较跨站片名。"""
    return re.sub(r"[\W_]+", "", normalize("NFKC", value).casefold())


def _is_dune_part_two(query: str) -> bool:
    """识别原型电影的中英文检索别名。"""
    key = _title_key(query).removesuffix("2024")
    return key in ("duneparttwo", "dunepart2", "dune2", "沙丘2", "沙丘第二部", "沙丘ii", _DUNE_IMDB)


def _fallback_meta(query: str) -> MovieMeta:
    """返回已知电影的离线资料，其他片名保留搜索词。"""
    if _is_dune_part_two(query):
        return MovieMeta(
            title="沙丘 2 · Dune: Part Two (2024)", original_title="Dune: Part Two", year=2024, imdb_id=_DUNE_IMDB,
            tmdb_rating=8.5, poster_code="DUNE II",
            overview="保罗·厄崔迪与契妮和弗雷曼人并肩作战，追查家族覆灭的幕后元凶。",
            is_fallback=True,
        )
    key = _title_key(query)
    for aliases, title, original, year, imdb, rating, code, overview in _OTHER_SNAPSHOTS:
        if key.removesuffix(str(year)) in aliases:
            return MovieMeta(
                title=f"{title} · {original} ({year})", original_title=original, year=year, imdb_id=imdb,
                tmdb_rating=rating, poster_code=code, overview=overview, is_fallback=True,
            )
    return MovieMeta(title=query, is_fallback=True)


async def _imdb_meta(query: str, settings: AppSettings, fallback: MovieMeta) -> MovieMeta | None:
    """从 IMDb 建议结果中按片名、年份和已知编号匹配影片。"""
    normalized = normalize("NFKC", query)
    dated = re.fullmatch(r"(.+?)\s*\(([0-9]{4})\)", normalized)
    title = dated[1].strip() if dated else normalized
    year = int(dated[2]) if dated else fallback.year
    if fallback.original_title and re.search(r"[\u3400-\u9fff]", title):
        title = fallback.original_title
    key = _title_key(title)
    if not key:
        return None
    try:
        async with build_http_client(settings, timeout=5.0) as client:
            response = await client.get(f"{_IMDB_SUGGESTION}/{quote(title, safe='')}.json")
            rows = response.raise_for_status().json().get("d", [])
        if not isinstance(rows, list):
            return None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, AttributeError, TimeoutError):
        return None

    best = None
    best_rank = (False, False, False, 0.0)
    for row in rows:
        if not isinstance(row, dict):
            continue
        imdb_id, name = row.get("id"), row.get("l")
        if not isinstance(imdb_id, str) or not imdb_id.startswith("tt") or not isinstance(name, str):
            continue
        name_key = _title_key(name)
        id_match = key == imdb_id or imdb_id == fallback.imdb_id
        score = SequenceMatcher(None, key, name_key).ratio()
        if not id_match and score < 0.7:
            continue
        rank = (id_match, name_key == key, row.get("y") == year and year is not None, score)
        if rank > best_rank:
            best, best_rank = row, rank
    if best is None:
        return None

    name, imdb_id = best["l"], best["id"]
    year = best.get("y") if type(best.get("y")) is int else None
    image = best.get("i")
    poster = image.get("imageUrl") if isinstance(image, dict) else None
    poster = poster.replace("_V1_.jpg", "_V1_UX500_.jpg") if isinstance(poster, str) else None
    return MovieMeta(
        title=f"{name} ({year})" if year else name, original_title=name, year=year, imdb_id=imdb_id,
        poster_url=poster, poster_code=fallback.poster_code if imdb_id == fallback.imdb_id else "",
    )


class TmdbProvider(MovieMetaProvider):
    """查询 TMDB 中文片名与 IMDb 映射。"""

    async def get_meta(self, query: str, settings: AppSettings) -> MovieMeta:
        """优先使用配置的 TMDB，随后查询免密钥的 IMDb 和离线资料。"""
        query = query.strip()
        api_key = settings.tmdb_api_key.strip()
        if api_key and query:
            meta = await self._tmdb_meta(query, api_key, settings)
            if meta is not None:
                return meta
        fallback = _fallback_meta(query)
        return (await _imdb_meta(query, settings, fallback) or fallback) if query else fallback

    async def _tmdb_meta(self, query: str, api_key: str, settings: AppSettings) -> MovieMeta | None:
        """读取 TMDB 中文片名、海报和外部编号。"""
        try:
            async with build_http_client(settings) as client:
                response = await client.get(
                    f"{_API}/search/movie",
                    params={"api_key": api_key, "query": query, "language": "zh-CN"},
                )
                response.raise_for_status()
                movies = response.json()["results"]
                candidates = [
                    row for row in movies
                    if isinstance(row, dict) and isinstance(row.get("id"), int)
                    and isinstance(row.get("title"), str) and row["title"].strip()
                ]
                if not candidates:
                    return None
                key = _title_key(query)
                movie = max(
                    candidates,
                    key=lambda row: key in (_title_key(row["title"]), _title_key(str(row.get("original_title") or ""))),
                )
                response = await client.get(f"{_API}/movie/{movie['id']}/external_ids", params={"api_key": api_key})
                response.raise_for_status()
                imdb_id = response.json().get("imdb_id")

            local_title = movie["title"]
            original = movie.get("original_title") or local_title
            date = str(movie.get("release_date") or "")
            year = int(date[:4]) if re.match(r"\d{4}-", date) else None
            title = local_title if local_title == original else f"{local_title} · {original}"
            poster = movie.get("poster_path")
            return MovieMeta(
                title=f"{title} ({year})" if year else title, original_title=original, year=year,
                imdb_id=imdb_id, tmdb_rating=movie.get("vote_average"),
                poster_code="DUNE II" if imdb_id == _DUNE_IMDB else "",
                poster_url=f"{_POSTER}{poster}" if isinstance(poster, str) and poster.startswith("/") else None,
                overview=movie.get("overview") or "",
            )
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, KeyError, AttributeError, TimeoutError):
            return None

    get_movie_meta = get_meta
