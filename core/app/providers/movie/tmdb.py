"""TMDB、Cinemeta 与 TVMaze 电影/剧集元数据查询与离线示例。"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any
from unicodedata import normalize
from urllib.parse import quote

import httpx

from app.core.models import AppSettings, MovieMeta
from app.providers.base import MovieMetaProvider, build_http_client

_API = "https://api.themoviedb.org/3"
_POSTER = "https://image.tmdb.org/t/p/w500"
_IMDB_SUGGESTION = "https://v3.sg.media-imdb.com/suggestion/x"
_CINEMETA = "https://v3-cinemeta.strem.io"
_TVMAZE = "https://api.tvmaze.com"
_DUNE_IMDB = "tt15239678"
_HTML_TAG = re.compile(r"<[^>]+>")
_WIKIDATA_FILM_DESC = re.compile(
    r"\b(?:film|movie|motion picture|animated feature|television series|tv series|miniseries|anime)\b",
    re.I,
)
_ZHWIKI_MEDIA_DESC = re.compile(
    r"(?:电影|影片|动画片|纪录片|电视剧|剧集|连续剧|动漫|漫威|film|movie|television|series)",
    re.I,
)
_ENGLISH_DISAMBIG_RE = re.compile(
    r"\s*\((?:(?:\d{4}\s+)?(?:film|movie|TV series|miniseries|video game|anime)|film series)\)\s*$",
    re.I,
)
_SEQUEL_ARABIC_RE = re.compile(r"^(.+?)\s*(?:第\s*)?([1-9]|1[0-9])\s*(?:部|季)?$")
_SEQUEL_CJK_RE = re.compile(r"^(.+?)\s*(?:第\s*)?([一二三四五六七八九十])[部季]?$")
_SEQUEL_ROMAN_RE = re.compile(r"^(.+?)\s+(I|II|III|IV|V|VI|VII|VIII)$", re.I)
_CJK_NUM_MAP = {"一": "1", "二": "2", "三": "3", "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9", "十": "10"}
_ROMAN_NUM_MAP = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8"}

# 常见中文影视系列与热门续集直通词典，防止海外站译名差异或未上映新片返回 0 结果
_FRANCHISE_ALIASES: dict[str, str] = {
    "蜘蛛侠": "Spider-Man",
    "超凡蜘蛛侠": "The Amazing Spider-Man",
    "蜘蛛侠纵横宇宙": "Spider-Man: Across the Spider-Verse",
    "蜘蛛侠平行宇宙": "Spider-Man: Into the Spider-Verse",
    "复仇者联盟": "Avengers",
    "复仇者": "Avengers",
    "阿凡达": "Avatar",
    "沙丘": "Dune",
    "蝙蝠侠": "Batman",
    "黑暗骑士": "The Dark Knight",
    "钢铁侠": "Iron Man",
    "美国队长": "Captain America",
    "雷神": "Thor",
    "银河护卫队": "Guardians of the Galaxy",
    "奇异博士": "Doctor Strange",
    "黑豹": "Black Panther",
    "毒液": "Venom",
    "死侍": "Deadpool",
    "金刚狼": "Wolverine",
    "x战警": "X-Men",
    "超人": "Superman",
    "正义联盟": "Justice League",
    "海王": "Aquaman",
    "神奇女侠": "Wonder Woman",
    "哈利波特": "Harry Potter",
    "神奇动物": "Fantastic Beasts",
    "指环王": "Lord of the Rings",
    "魔戒": "Lord of the Rings",
    "霍比特人": "The Hobbit",
    "星球大战": "Star Wars",
    "变形金刚": "Transformers",
    "速度与激情": "Fast & Furious",
    "碟中谍": "Mission Impossible",
    "007": "James Bond",
    "黑客帝国": "The Matrix",
    "疾速追杀": "John Wick",
    "侏罗纪世界": "Jurassic World",
    "侏罗纪公园": "Jurassic Park",
    "加勒比海盗": "Pirates of the Caribbean",
    "终结者": "Terminator",
    "异形": "Alien",
    "铁血战士": "Predator",
    "生化危机": "Resident Evil",
    "寂静岭": "Silent Hill",
    "流浪地球": "The Wandering Earth",
    "哪吒": "Ne Zha",
    "哪吒之魔童闹海": "Ne Zha 2",
    "哪吒之魔童降世": "Ne Zha",
    "封神": "Creation of the Gods",
    "疯狂动物城": "Zootopia",
    "冰雪奇缘": "Frozen",
    "功夫熊猫": "Kung Fu Panda",
    "头脑特工队": "Inside Out",
    "玩具总动员": "Toy Story",
    "神偷奶爸": "Despicable Me",
    "小黄人": "Minions",
    "怪兽电力公司": "Monsters, Inc.",
    "驯龙高手": "How to Train Your Dragon",
    "星际穿越": "Interstellar",
    "盗梦空间": "Inception",
    "奥本海默": "Oppenheimer",
    "信条": "Tenet",
    "记忆碎片": "Memento",
    "肖申克的救赎": "The Shawshank Redemption",
    "教父": "The Godfather",
    "阿甘正传": "Forrest Gump",
    "泰坦尼克号": "Titanic",
    "楚门的世界": "The Truman Show",
    "寄生虫": "Parasite",
    "千与千寻": "Spirited Away",
    "你的名字": "Your Name",
    "天气之子": "Weathering with You",
    "铃芽之旅": "Suzume",
    "哈尔的移动城堡": "Howl's Moving Castle",
    "龙猫": "My Neighbor Totoro",
    "幽灵公主": "Princess Mononoke",
    "你想活出怎样的人生": "The Boy and the Heron",
    "灌篮高手": "The First Slam Dunk",
    "名侦探柯南": "Detective Conan",
    "海贼王": "One Piece",
    "火影忍者": "Naruto",
    "进击的巨人": "Attack on Titan",
    "鬼灭之刃": "Demon Slayer",
    "咒术回战": "Jujutsu Kaisen",
    "葬送的芙莉莲": "Frieren",
    "药屋少女的呢喃": "The Apothecary Diaries",
    "电锯人": "Chainsaw Man",
    "权力的游戏": "Game of Thrones",
    "龙之家族": "House of the Dragon",
    "绝命毒师": "Breaking Bad",
    "风骚律师": "Better Call Saul",
    "怪奇物语": "Stranger Things",
    "最后生还者": "The Last of Us",
    "黑镜": "Black Mirror",
    "神探夏洛克": "Sherlock",
    "生活大爆炸": "The Big Bang Theory",
    "老友记": "Friends",
    "行尸走肉": "The Walking Dead",
    "黑袍纠察队": "The Boys",
    "双城之战": "Arcane",
    "辐射": "Fallout",
    "鱿鱼游戏": "Squid Game",
}

_SEQUEL_EXACT_ALIASES: dict[str, tuple[str, int | None]] = {
    "蜘蛛侠4": ("Spider-Man: Brand New Day", 2026),
    "蜘蛛侠崭新之日": ("Spider-Man: Brand New Day", 2026),
    "沙丘2": ("Dune: Part Two", 2024),
    "沙丘第二部": ("Dune: Part Two", 2024),
    "沙丘3": ("Dune: Part Three", None),
    "阿凡达2": ("Avatar: The Way of Water", 2022),
    "阿凡达3": ("Avatar: Fire and Ash", 2025),
    "复仇者联盟5": ("Avengers: Doomsday", 2026),
    "复仇者联盟6": ("Avengers: Secret Wars", None),
    "哪吒2": ("Ne Zha 2", 2025),
    "疯狂动物城2": ("Zootopia 2", 2025),
    "死侍3": ("Deadpool & Wolverine", 2024),
    "头脑特工队2": ("Inside Out 2", 2024),
    "美国队长4": ("Captain America: Brave New World", 2025),
}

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


def movie_query_parts(query: str) -> tuple[str, int | None]:
    """统一全角字符与空白，识别显式括号年份并保留片名中的数字。"""
    text = " ".join(normalize("NFKC", query).split())
    dated = re.fullmatch(r"(.+?)\s*\(((?:18|19|20)\d{2})\)", text)
    return (dated[1].strip(), int(dated[2])) if dated else (text, None)


def needs_movie_alias(title: str) -> bool:
    """跨文字片名与 IMDb 编号需要映射到各目录能搜索的名称。"""
    return bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", title) or re.fullmatch(r"tt\d+", title, re.I))


def split_sequel_query(title: str) -> tuple[str, str] | None:
    """拆分片名与续集序号（支持阿拉伯数字、中文数字及罗马数字）。"""
    text = " ".join(normalize("NFKC", title).split())
    if not text:
        return None
    if match := _SEQUEL_ARABIC_RE.fullmatch(text):
        base, num = match[1].strip(" ：:·-"), match[2]
        if base and not _title_key(text) in _FRANCHISE_ALIASES:
            return base, num
    if match := _SEQUEL_CJK_RE.fullmatch(text):
        base, cjk = match[1].strip(" ：:·-"), match[2]
        if base and _title_key(base) in _FRANCHISE_ALIASES:
            return base, _CJK_NUM_MAP[cjk]
    if match := _SEQUEL_ROMAN_RE.fullmatch(text):
        base, roman = match[1].strip(" ：:·-"), match[2].lower()
        if base:
            return base, _ROMAN_NUM_MAP[roman]
    return None


def local_movie_alias(title: str) -> tuple[str, int | None] | None:
    """通过本地系列词典为常见中文片名和续集提供快速英文译名。"""
    key = _title_key(title)
    if not key:
        return None
    if key in _SEQUEL_EXACT_ALIASES:
        return _SEQUEL_EXACT_ALIASES[key]
    if key in _FRANCHISE_ALIASES:
        return _FRANCHISE_ALIASES[key], None
    if parts := split_sequel_query(title):
        base, num = parts
        base_key = _title_key(base)
        exact_key = f"{base_key}{num}"
        if exact_key in _SEQUEL_EXACT_ALIASES:
            return _SEQUEL_EXACT_ALIASES[exact_key]
        if base_key in _FRANCHISE_ALIASES:
            return f"{_FRANCHISE_ALIASES[base_key]} {num}", None
    return None


def movie_fallback_aliases(query: str, primary_alias: str = "") -> tuple[str, ...]:
    """为中文续集或未命中精确片名的检索生成由近及远的英文回退词。"""
    title, _ = movie_query_parts(query)
    if re.fullmatch(r"tt\d+", title, re.I):
        return ()
    candidates: list[str] = []
    if parts := split_sequel_query(title):
        base, num = parts
        base_key = _title_key(base)
        if base_key in _FRANCHISE_ALIASES:
            en_base = _FRANCHISE_ALIASES[base_key]
            candidates.append(f"{en_base} {num}")
            candidates.append(en_base)
    if primary_alias and (needs_movie_alias(title) or split_sequel_query(title)):
        if ":" in primary_alias:
            candidates.append(primary_alias.split(":", 1)[0].strip())
        if seq := split_sequel_query(primary_alias):
            candidates.append(seq[0])
    seen = {title.casefold(), primary_alias.casefold()}
    unique: list[str] = []
    for cand in candidates:
        cleaned = " ".join(cand.split()).strip()
        if cleaned and cleaned.casefold() not in seen:
            seen.add(cleaned.casefold())
            unique.append(cleaned)
    return tuple(unique)


def _parse_year(value: object) -> int | None:
    """从年份或日期前缀提取四位年份。"""
    match = re.match(r"((?:18|19|20)\d{2})", str(value or "").strip())
    return int(match[1]) if match else None


def _parse_rating(value: object) -> float | None:
    """解析浮点评分，无效时返回空值。"""
    try:
        score = float(str(value))
        return round(score, 1) if 0 < score <= 10 else None
    except (ValueError, TypeError):
        return None


def _clean_html(text: object) -> str:
    """去除 TVMaze 简介中的 HTML 标签并规范空白。"""
    if not isinstance(text, str):
        return ""
    return " ".join(_HTML_TAG.sub(" ", text).split()).strip()


async def _zhwiki_english_title(title: str, year: int | None, settings: AppSettings) -> str | None:
    """当 Wikidata 未匹配时，借助中文维基百科跨语种链接补全英文片名。"""
    try:
        async with build_http_client(settings, timeout=2.5) as client:
            response = await client.get(
                "https://zh.wikipedia.org/w/api.php",
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": title,
                    "gsrlimit": 5,
                    "prop": "langlinks|description",
                    "lllang": "en",
                    "format": "json",
                    "formatversion": 2,
                },
            )
            pages = (response.raise_for_status().json().get("query") or {}).get("pages") or []
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, TimeoutError):
        return None
    if not isinstance(pages, list):
        return None
    for page in sorted(pages, key=lambda row: row.get("index", 99) if isinstance(row, dict) else 99):
        if not isinstance(page, dict):
            continue
        desc = str(page.get("description") or "")
        page_title = str(page.get("title") or "")
        if not (_ZHWIKI_MEDIA_DESC.search(desc) or _ZHWIKI_MEDIA_DESC.search(page_title)):
            continue
        if year is not None and (desc_year := _parse_year(desc)) is not None and desc_year != year:
            continue
        links = page.get("langlinks") or []
        if not links or not isinstance(links[0], dict):
            continue
        en_title = str(links[0].get("title") or "").strip()
        en_title = _ENGLISH_DISAMBIG_RE.sub("", en_title).strip()
        if en_title and re.search(r"[A-Za-z]", en_title):
            return en_title
    return None


async def _localized_film(title: str, year: int | None, settings: AppSettings) -> MovieMeta | None:
    """串联 Wikidata、中文维基百科与本地系列词典识别中文片名及续集译名。"""
    language = "ja" if re.search(r"[\u3040-\u30ff]", title) else "ko" if re.search(r"[\uac00-\ud7af]", title) else "zh"
    rows: list[Any] = []
    try:
        async with build_http_client(settings, timeout=3.5) as client:
            response = await client.get("https://www.wikidata.org/w/api.php", params={
                "action": "wbsearchentities", "search": title, "language": language, "uselang": "en",
                "type": "item", "limit": 8, "format": "json",
            })
            rows = response.raise_for_status().json().get("search") or []
    except (httpx.HTTPError, ValueError, AttributeError, TypeError, TimeoutError):
        rows = []

    exact_key = _title_key(title)
    best_exact: MovieMeta | None = None
    best_fuzzy: MovieMeta | None = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        description, label = str(row.get("description") or ""), row.get("label")
        if not isinstance(label, str) or not label.strip() or not _WIKIDATA_FILM_DESC.search(description):
            continue
        year_match = re.search(r"\b((?:18|19|20)\d{2})\b", description)
        desc_year = int(year_match[1]) if year_match else None
        if year is not None and desc_year is not None and desc_year != year:
            continue
        matched_text = _title_key((row.get("match") or {}).get("text") or "")
        candidate = MovieMeta(
            title=f"{title} · {label} ({desc_year})" if desc_year else f"{title} · {label}",
            original_title=label,
            year=desc_year,
        )
        if matched_text == exact_key:
            best_exact = candidate
            break
        if best_fuzzy is None and re.search(r"[A-Za-z]", label):
            best_fuzzy = candidate

    if best_exact is not None:
        return best_exact
    if en_wiki := await _zhwiki_english_title(title, year, settings):
        return MovieMeta(title=f"{title} · {en_wiki}", original_title=en_wiki, year=year)
    if best_fuzzy is not None:
        return best_fuzzy
    if local := local_movie_alias(title):
        alias, alias_year = local
        picked_year = year or alias_year
        return MovieMeta(
            title=f"{title} · {alias} ({picked_year})" if picked_year else f"{title} · {alias}",
            original_title=alias,
            year=picked_year,
            is_fallback=True,
        )
    return None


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
    title, requested_year = movie_query_parts(query)
    year = requested_year or fallback.year
    if fallback.original_title and needs_movie_alias(title) and not re.fullmatch(r"tt\d+", title, re.I):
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
        if row.get("qid") in ("tvEpisode", "videoGame") or (year and row.get("y") and row["y"] != year):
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


async def _cinemeta_meta(
    search_title: str,
    imdb_id: str | None,
    requested_year: int | None,
    settings: AppSettings,
) -> MovieMeta | None:
    """从 Stremio Cinemeta 公开接口补齐电影或剧集的评分、简介、海报与分集线索。"""
    try:
        async with build_http_client(settings, timeout=4.0) as client:
            if not imdb_id:
                for media_type in ("movie", "series"):
                    resp = await client.get(
                        f"{_CINEMETA}/catalog/{media_type}/top/search={quote(search_title, safe='')}.json"
                    )
                    if resp.status_code != 200:
                        continue
                    metas = resp.json().get("metas") or []
                    key = _title_key(search_title)
                    for row in metas:
                        if not isinstance(row, dict):
                            continue
                        cid = row.get("imdb_id") or row.get("id")
                        cname = str(row.get("name") or "")
                        cyear = _parse_year(row.get("releaseInfo") or row.get("year"))
                        if not isinstance(cid, str) or not cid.startswith("tt") or not cname:
                            continue
                        if requested_year and cyear and cyear != requested_year:
                            continue
                        if _title_key(cname) == key or SequenceMatcher(None, key, _title_key(cname)).ratio() >= 0.72:
                            imdb_id = cid
                            break
                    if imdb_id:
                        break
            if not imdb_id:
                return None

            meta_obj: dict[str, Any] | None = None
            for media_type in ("movie", "series"):
                resp = await client.get(f"{_CINEMETA}/meta/{media_type}/{quote(imdb_id, safe='')}.json")
                if resp.status_code != 200:
                    continue
                payload = resp.json().get("meta")
                if isinstance(payload, dict) and payload.get("name") and (
                    payload.get("description") or payload.get("imdbRating") or payload.get("poster")
                ):
                    meta_obj = payload
                    break
            if meta_obj is None:
                return None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, AttributeError, TimeoutError):
        return None

    name = str(meta_obj.get("name") or "").strip()
    if not name:
        return None
    year = _parse_year(meta_obj.get("releaseInfo") or meta_obj.get("year"))
    poster = meta_obj.get("poster")
    poster_url = poster if isinstance(poster, str) and poster.startswith(("https://", "http://")) else None
    return MovieMeta(
        title=f"{name} ({year})" if year else name,
        original_title=name,
        year=year,
        imdb_id=imdb_id,
        tmdb_rating=_parse_rating(meta_obj.get("imdbRating")),
        poster_url=poster_url,
        overview=str(meta_obj.get("description") or "").strip(),
    )


async def _tvmaze_meta(
    search_title: str,
    requested_year: int | None,
    settings: AppSettings,
) -> MovieMeta | None:
    """从 TVMaze 公开剧集接口补全剧集评分、简介、IMDb 编号与海报。"""
    key = _title_key(search_title)
    if not key or re.fullmatch(r"tt\d+", search_title, re.I):
        return None
    try:
        async with build_http_client(settings, timeout=4.0) as client:
            resp = await client.get(f"{_TVMAZE}/search/shows", params={"q": search_title})
            rows = resp.raise_for_status().json()
        if not isinstance(rows, list):
            return None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, AttributeError, TimeoutError):
        return None

    for row in rows:
        show = row.get("show") if isinstance(row, dict) else None
        if not isinstance(show, dict):
            continue
        name = str(show.get("name") or "").strip()
        if not name:
            continue
        year = _parse_year(show.get("premiered"))
        if requested_year and year and year != requested_year:
            continue
        if _title_key(name) != key and SequenceMatcher(None, key, _title_key(name)).ratio() < 0.72:
            continue
        externals = show.get("externals") or {}
        imdb = externals.get("imdb") if isinstance(externals, dict) else None
        imdb_id = imdb if isinstance(imdb, str) and re.fullmatch(r"tt\d+", imdb) else None
        rating = _parse_rating((show.get("rating") or {}).get("average") if isinstance(show.get("rating"), dict) else None)
        image = show.get("image") or {}
        poster = (image.get("original") or image.get("medium")) if isinstance(image, dict) else None
        poster_url = poster if isinstance(poster, str) and poster.startswith(("https://", "http://")) else None
        return MovieMeta(
            title=f"{name} ({year})" if year else name,
            original_title=name,
            year=year,
            imdb_id=imdb_id,
            tmdb_rating=rating,
            poster_url=poster_url,
            overview=_clean_html(show.get("summary")),
        )
    return None


def _merge_meta(base: MovieMeta, extra: MovieMeta | None, fallback: MovieMeta) -> MovieMeta:
    """将 Cinemeta/TVMaze 补全字段合并到现有资料中，优先保留已确定的中文双语标题。"""
    if extra is None:
        return base
    updates: dict[str, Any] = {}
    if not base.imdb_id and extra.imdb_id:
        updates["imdb_id"] = extra.imdb_id
    if base.tmdb_rating is None and extra.tmdb_rating is not None:
        updates["tmdb_rating"] = extra.tmdb_rating
    if not base.overview and extra.overview:
        updates["overview"] = extra.overview
    if not base.poster_url and extra.poster_url:
        updates["poster_url"] = extra.poster_url
    if base.year is None and extra.year is not None:
        updates["year"] = extra.year
    if not base.original_title and extra.original_title:
        updates["original_title"] = extra.original_title
    if base.is_fallback and not extra.is_fallback:
        updates["is_fallback"] = False
        if extra.title:
            updates["title"] = extra.title
    if fallback.poster_code and not base.poster_code and (updates.get("imdb_id") or base.imdb_id) == fallback.imdb_id:
        updates["poster_code"] = fallback.poster_code
    return base.model_copy(update=updates) if updates else base


class TmdbProvider(MovieMetaProvider):
    """查询 TMDB 中文片名，并在无 Key 时串联 Wikidata + IMDb + Cinemeta + TVMaze。"""

    async def get_meta(self, query: str, settings: AppSettings) -> MovieMeta:
        """优先使用配置的 TMDB，随后查询免密钥的 IMDb、Cinemeta、TVMaze 和离线资料。"""
        query = query.strip()
        api_key = settings.tmdb_api_key.strip()
        if api_key and query and not re.fullmatch(r"tt\d+", movie_query_parts(query)[0], re.I):
            meta = await self._tmdb_meta(query, api_key, settings)
            if meta is not None:
                return meta
        title, year = movie_query_parts(query)
        fallback = _fallback_meta(query)
        if year and fallback.year and year != fallback.year:
            fallback = MovieMeta(title=query, is_fallback=True)
        if not query:
            return fallback

        if not fallback.original_title and needs_movie_alias(title) and not re.fullmatch(r"tt\d+", title, re.I):
            fallback = await _localized_film(title, year, settings) or fallback

        imdb_hit = await _imdb_meta(query, settings, fallback)
        current = imdb_hit or fallback
        search_term = (
            current.original_title
            or (fallback.original_title if needs_movie_alias(title) else "")
            or title
        )
        if current.tmdb_rating is None or not current.overview or not current.imdb_id:
            cinemeta = await _cinemeta_meta(search_term, current.imdb_id, year or current.year, settings)
            current = _merge_meta(current, cinemeta, fallback)
        if current.tmdb_rating is None or not current.overview or not current.imdb_id:
            tvmaze = await _tvmaze_meta(search_term, year or current.year, settings)
            current = _merge_meta(current, tvmaze, fallback)
        return current

    async def get_tv_episodes(self, query_or_imdb: str, settings: AppSettings) -> list[dict[str, Any]]:
        """通过 Cinemeta 或 TVMaze 获取剧集分集列表，供剧集详情展示。"""
        term = query_or_imdb.strip()
        if not term:
            return []
        try:
            async with build_http_client(settings, timeout=5.0) as client:
                if re.fullmatch(r"tt\d+", term, re.I):
                    resp = await client.get(f"{_CINEMETA}/meta/series/{term.lower()}.json")
                    if resp.status_code == 200:
                        videos = (resp.json().get("meta") or {}).get("videos") or []
                        if isinstance(videos, list) and videos:
                            return [
                                {
                                    "season": v.get("season"),
                                    "episode": v.get("episode") or v.get("number"),
                                    "title": v.get("title") or v.get("name") or "",
                                    "released": v.get("released"),
                                    "id": v.get("id"),
                                }
                                for v in videos
                                if isinstance(v, dict)
                            ]
                show_resp = await client.get(f"{_TVMAZE}/singlesearch/shows", params={"q": term, "embed": "episodes"})
                if show_resp.status_code == 200:
                    show = show_resp.json()
                    episodes = ((show.get("_embedded") or {}).get("episodes") or []) if isinstance(show, dict) else []
                    return [
                        {
                            "season": ep.get("season"),
                            "episode": ep.get("number"),
                            "title": ep.get("name") or "",
                            "released": ep.get("airdate"),
                            "id": str(ep.get("id") or ""),
                        }
                        for ep in episodes
                        if isinstance(ep, dict)
                    ]
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, AttributeError, TimeoutError):
            pass
        return []

    async def _tmdb_meta(self, query: str, api_key: str, settings: AppSettings) -> MovieMeta | None:
        """读取 TMDB 中文片名、海报和外部编号。"""
        try:
            async with build_http_client(settings) as client:
                title, wanted_year = movie_query_parts(query)
                response = await client.get(
                    f"{_API}/search/movie",
                    params={
                        "api_key": api_key,
                        "query": title,
                        "language": "zh-CN",
                        **({"primary_release_year": wanted_year} if wanted_year else {}),
                    },
                )
                response.raise_for_status()
                movies = response.json()["results"]
                candidates = [
                    row for row in movies
                    if isinstance(row, dict) and isinstance(row.get("id"), int)
                    and isinstance(row.get("title"), str) and row["title"].strip()
                    and (not wanted_year or str(row.get("release_date") or "")[:4] == str(wanted_year))
                ]
                if not candidates:
                    return None
                key = _title_key(title)
                movie = max(
                    candidates,
                    key=lambda row: (
                        key in (_title_key(row["title"]), _title_key(str(row.get("original_title") or ""))),
                        float(row.get("popularity") or 0),
                    ),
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
