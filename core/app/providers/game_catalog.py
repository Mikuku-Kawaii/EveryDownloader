"""游戏目录与跨站归并。仅请求站方开放的接口或公开列表。"""

import re
import unicodedata

import httpx

from app.core.games import Game, GameLink

ROOT = "https://api.nextmoe.dev/v2"
TOUCH = "https://developer.touchgal.com/api/v1"
VN = "https://api.vndb.org/kana/vn"
FIELDS = "titles,refs,ratings,playtimes,tags,covers,companies,intros"
PLATFORMS = {
    "win": "Windows", "windows": "Windows", "pc": "Windows", "and": "Android", "android": "Android",
    "ios": "iOS", "lin": "Linux", "linux": "Linux", "mac": "macOS", "macos": "macOS",
    "web": "网页", "swi": "Switch", "sw2": "Switch 2", "psp": "PSP", "psv": "PS Vita",
    "ps3": "PS3", "ps4": "PS4", "ps5": "PS5", "nds": "NDS", "gba": "GBA", "vnd": "DVD 播放器",
    "mob": "手机", "xb3": "Xbox 360", "xxs": "Xbox Series X/S",
}
LANGS = {"zh": "中文", "zh-hans": "简体中文", "zh-hant": "繁体中文", "ja": "日文", "en": "英文", "ko": "韩文",
         "de": "德文", "fr": "法文", "es": "西班牙文", "it": "意大利文", "ru": "俄文", "pt": "葡萄牙文",
         "ar": "阿拉伯文", "cs": "捷克文", "pl": "波兰文", "vi": "越南文", "th": "泰文"}
RATINGS = {"bangumi": "Bangumi", "vndb": "VNDB", "nextmoe": "NextMoe"}
NAMES = {
    "nextmoe": "NextMoe", "vndb": "VNDB", "bangumi": "Bangumi", "steam": "Steam",
    "cngal": "CnGal", "novelgame": "NovelGame", "kungal": "鲲 Galgame", "touchgal": "TouchGal",
    "letmoe": "LetMoe", "moyu": "Moyu", "huang": "煌星次元站", "itch": "itch.io", "key": "Key",
}
SITES = {
    "touchgal": "https://www.touchgal.pro/search", "huang": "https://galgames.vip/",
    "kungal": "https://www.kungal.com/galgame", "moyu": "https://www.moyu.moe/",
    "cngal": "https://www.cngal.org/free", "letmoe": "https://www.letmoe.com/",
    "novelgame": "https://novelgame.jp/", "itch": "https://itch.io/games/free/genre-visual-novel/lang-zh",
    "key": "https://key.visualarts.gr.jp/", "steam": "https://store.steampowered.com/",
    "vndb": "https://vndb.org/v", "bangumi": "https://bgm.tv/game", "nextmoe": "https://www.nextmoe.com/",
}
ENTRY = {"steam": "https://store.steampowered.com/app/", "bangumi": "https://bgm.tv/subject/",
         "vndb": "https://vndb.org/", "touchgal": "https://www.touchgal.pro/"}


def strings(items, table=None) -> list[str]:
    """保持来源顺序，按常用中文显示名去重。"""
    return list(dict.fromkeys((table or {}).get(str(x).lower(), str(x)) for x in items if x))


def normalized(name: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", name)).casefold()


def artwork(url: str | None) -> str:
    return (url or "").replace("http://", "https://", 1)


def link_for(source: str, ident: str) -> GameLink:
    return GameLink(source=source, label=NAMES[source], url=ENTRY[source] + ident,
                    kind="资料" if source in ("vndb", "bangumi") else "商店" if source == "steam" else "作品页")


def merge(target: Game, more: Game) -> None:
    """同作品保留不同版本、补丁和多个原站入口。"""
    for source, ident in more.refs.items():
        target.refs.setdefault(source, ident)
    target.ratings.update(more.ratings)
    for field in ("platforms", "languages", "tags", "related"):
        setattr(target, field, strings([*getattr(target, field), *getattr(more, field)]))
    for field in ("company", "cover", "banner", "intro", "original", "date", "minutes"):
        if not getattr(target, field):
            setattr(target, field, getattr(more, field))
    target.free |= more.free
    target.adult |= more.adult
    for link in more.links:
        existing = next((item for item in target.links if item.source == link.source and
                         (item.url, item.action, item.resource_id, item.kind) ==
                         (link.url, link.action, link.resource_id, link.kind)), None)
        if existing is None:
            target.links.append(link)
        elif link.count:
            existing.count = link.count


def grouped(games: list[Game]) -> list[Game]:
    """优先按跨站编号合并，只有名称唯一且编号、年份无冲突时才按名称补齐。"""
    result: list[Game] = []
    ids: dict[tuple[str, str], Game] = {}
    names: dict[str, list[Game]] = {}
    for game in games:
        matched = {ids[k].key: ids[k] for k in game.refs.items() if k in ids}
        if len(matched) > 1:
            continue
        match = next(iter(matched.values()), None)
        if match and any(match.refs[k] != game.refs[k] for k in game.refs.keys() & match.refs.keys()):
            # 共享商店的不同版本不能覆盖主目录中的独立作品。
            if match.key == game.key:
                continue
            match = None
        if match is None:
            candidates = {x.key: x for title in [game.title, game.original] if title
                          for x in names.get(normalized(title), [])}
            if len(candidates) == 1:
                other = next(iter(candidates.values()))
                if (not (game.refs.keys() & other.refs.keys())
                        and not (game.date and other.date and game.date[:4] != other.date[:4])):
                    match = other
        if match:
            merge(match, game)
        else:
            match = game
            result.append(game)
        for key in game.refs.items():
            ids.setdefault(key, match)
        for name in (game.title, game.original):
            if name:
                names.setdefault(normalized(name), []).append(match)
    return result


def catalog_game(row: dict) -> Game:
    """取出非剧透标签和独立的评分，保留各来源不同分制的含义。"""
    ident = str(row["id"])
    localized = row.get("localized") or {}
    title = next((localized[k]["value"] for k in ("zh-Hans", "zh", "zh-Hant")
                  if (localized.get(k) or {}).get("value")), row["display_name"])
    refs = {"nextmoe": ident}
    claim = row.get("claim") or {}
    claimed_id = str(claim.get("site_work_id") or "")
    if claim.get("site") == "kungal" and claim.get("state") == "live" and re.fullmatch(r"[0-9]+", claimed_id):
        refs["kungal"] = claimed_id
    for ref in row.get("refs") or []:
        source, val = ref.get("source"), str(ref.get("external_id"))
        if source in ("vndb", "bangumi") and re.fullmatch(r"v[0-9]+" if source == "vndb" else r"[0-9]+", val):
            refs.setdefault(source, val)
    # 一部作品的 Steam 编号可能还包括原声带、DLC。仅接受明确标为本作的页面。
    for page in row.get("links") or []:
        url = page.get("url") or ""
        if not page.get("is_identity") or not url.startswith("https://"):
            continue
        site = page.get("source")
        if site == "steam" and (match := re.fullmatch(r"https://store\.steampowered\.com/app/([0-9]+)(?:/[^?#]*)?", url)):
            refs["steam"] = match[1]
    pages = [link_for(k, v) for k, v in refs.items() if k in ENTRY]
    companies = row.get("companies") or []
    studios = [x for x in companies if x.get("attribution_role") == "developer"] or companies
    intro = next((i["value"] for lang in ("zh-Hans", "zh", "zh-Hant", "ja", "en")
                  for i in row.get("intros") or [] if i.get("lang") == lang and i.get("value")), "")
    releases = row.get("releases") or []
    platforms = [s for rel in releases for s in rel.get("platforms") or [rel.get("platform")]]
    languages = [s for rel in releases for s in rel.get("languages") or [rel.get("lang")]]
    if any(rel.get("official") and str(rel.get("lang")).startswith("zh") for rel in releases):
        languages.append("官方中文")
    if any(rel.get("official") is False and str(rel.get("lang")).startswith("zh") for rel in releases):
        languages.append("汉化")
    return Game(
        key="nextmoe-" + ident, title=title, original=row["display_name"],
        cover=artwork((row.get("cover_sfw") or row.get("cover") or {}).get("url")),
        banner=artwork((row.get("banner") or {}).get("url")),
        intro=intro[:2500], date=row.get("release_date") or "",
        company=" / ".join(strings(c.get("display_name") for c in studios[:3])),
        platforms=strings(platforms, PLATFORMS), languages=strings([*languages, row.get("olang")], LANGS),
        tags=strings(["全年龄" if row.get("content_rating") == "all_ages" else "",
                      *(t.get("display_name") for t in row.get("tags") or []
                        if not t.get("is_sexual") and t.get("spoiler") in ("none", None))])[:80],
        ratings={RATINGS[r["source"]]: r["score"] for r in row.get("ratings") or []
                 if r.get("source") in RATINGS and r.get("score") is not None},
        minutes=next((t["minutes"] for t in row.get("playtimes") or [] if t.get("minutes")), None),
        adult=row.get("content_limit") == "nsfw" or row.get("content_rating") == "r18",
        free=any(r.get("freeware") for r in releases), refs=refs, links=pages,
        related=strings((rel.get("work") or {}).get("display_name") for rel in row.get("relations") or [])[:18],
    )


def error_text(source: str, exc: Exception) -> str:
    """不把可能含敏感参数的上游异常文本或响应体交给前端。"""
    status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else 0
    msg = {401: "请检查接口密钥", 403: "需要验证或额外权限，请在原站查看",
           404: "条目已失效或不可见", 429: "请求已达限额，请稍后再试"}.get(status)
    return NAMES.get(source, source) + " · " + (msg or ("连接超时" if isinstance(exc, httpx.TimeoutException)
                                                     else "暂时无法获取，请稍后重试"))


async def data(client: httpx.AsyncClient, url: str, token: str = "", **params) -> dict:
    """授权请求禁止重定向。域名和路径只由各个适配器构造。"""
    response = await client.get(url, params=params, headers={"Authorization": "Bearer " + token} if token else {},
                                follow_redirects=False)
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict):
        raise ValueError("来源响应格式错误")
    return result


async def vn_games(client: httpx.AsyncClient, term: str, ids: list[str]) -> list[Game]:
    filters = [["id", "=", i] for i in ids[:30]]
    query = (["or", *filters] if len(filters) > 1 else filters[0]) if filters else ["search", "=", term]
    resp = await client.post(VN, json={
        "filters": query, "fields": "title,titles.title,titles.lang,platforms,languages,id,length_minutes,"
        "rating,developers.name,released,olang,image.url,image.sexual", "results": 30,
    }, follow_redirects=False)
    resp.raise_for_status()
    games = []
    for item in resp.json()["results"]:
        val = item["id"]
        image = item.get("image") or {}
        games.append(Game(
            key="vndb-" + val, title=next((t["title"] for t in item["titles"] if t["lang"].startswith("zh")), item["title"]),
            original=item["title"], cover=artwork(image.get("url")) if not image.get("sexual") else "",
            date=item.get("released") or "", refs={"vndb": val}, links=[link_for("vndb", val)],
            company=" / ".join(strings(c["name"] for c in item["developers"])),
            ratings={"VNDB": item["rating"] / 10} if item.get("rating") else {},
            minutes=item.get("length_minutes"), languages=strings(item["languages"], LANGS),
            platforms=strings(item["platforms"], PLATFORMS),
        ))
    return games
