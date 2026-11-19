"""TMDB 电影元数据查询与离线示例。"""

import re
from unicodedata import normalize

import httpx

from app.core.models import AppSettings, MovieMeta
from app.providers.base import MovieMetaProvider, build_http_client

_API = "https://api.themoviedb.org/3"
_POSTER = "https://image.tmdb.org/t/p/w500"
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


class TmdbProvider(MovieMetaProvider):
    """查询 TMDB 中文片名与 IMDb 映射。"""

    async def get_meta(self, query: str, settings: AppSettings) -> MovieMeta:
        """读取电影搜索结果和外部编号，缺少配置或请求失败时返回离线资料。"""
        query = query.strip()
        api_key = settings.tmdb_api_key.strip()
        if not api_key or not query:
            return _fallback_meta(query)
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
                    return _fallback_meta(query)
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
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
            return _fallback_meta(query)

    get_movie_meta = get_meta
