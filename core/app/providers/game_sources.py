"""各游戏来源的实际可用能力与按需取链。"""

import asyncio
from datetime import date, timedelta
from itertools import zip_longest
import re
import time
from urllib.parse import unquote, urljoin, urlsplit

import httpx
from lxml import html

from app.core.game_library import GameLibrary
from app.providers.game_links import PUBLIC_SITES, match_public_pages
from app.core.games import Game, GameLink, GamePage, web_address
from app.providers.game_catalog import (
    ENTRY, FIELDS, LANGS, NAMES, PLATFORMS, ROOT, SITES, TOUCH, artwork, catalog_game, data,
    error_text, grouped, link_for, merge, normalized, strings, vn_games,
)

PAGES = {
    "cngal": (r"/entries/index/(\d+)", "本体"), "kungal": (r"/galgame/(\d+)", "本体"),
    "novelgame": (r"/games/show/(\d+)", "本体"), "letmoe": (r"/game/(\d+)", "本体"),
    "moyu": (r"/galgame/(\d+)", "补丁"),
}
KEY_DEMO = "https://va-trialdist.azureedge.net/trial-anemoi-ver1.1.zip"
PATCH_KIND = {"manual": "汉化补丁", "machine": "机翻补丁", "machine_polishing": "机翻补丁",
              "ai": "机翻补丁", "save": "存档", "fix": "更新补丁", "mod": "补丁", "other": "补丁"}
LET_KIND = {"game": "本体", "collection": "本体", "translation": "汉化补丁", "patch": "更新补丁",
            "save": "存档", "mod": "补丁", "append": "补丁"}
ERRORS = (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, AttributeError)


def trials() -> list[Game]:
    """仅为已验证的官方试玩归档提供直接下载。"""
    return [
        Game(key="key-anemoi", title="anemoi", original="アネモイ", company="Key", tags=["ADV", "试玩版"],
             platforms=["Windows"], languages=["日文"], free=True, refs={"key": "anemoi"},
             links=[GameLink(source="key", label="anemoi 体验版 ZIP", kind="试玩版", action="direct",
                             url=KEY_DEMO, platform="Windows", language="日文", size="2.36 GB"),
                    GameLink(source="key", label="官方试玩页", kind="试玩版",
                             url="https://key.visualarts.gr.jp/anemoi/download.html")]),
        Game(key="key-summer", title="Summer Pockets", original="夏日口袋", company="Key", tags=["ADV", "试玩版"],
             platforms=["Windows"], languages=["日文"], free=True, refs={"key": "summer"},
             links=[GameLink(source="key", label="官方试玩页", kind="试玩版",
                             url="https://key.visualarts.gr.jp/summer/download.html")]),
    ]


def visible_list(source: str, markup: str) -> list[Game]:
    """读取公开卡片上的标题、封面和详情地址，不抓取跳转页内的下载口令。"""
    pattern, kind = PAGES[source]
    games: dict[str, Game] = {}
    root = html.fromstring(markup or "<html></html>")
    for anchor in root.xpath("//a[@href]"):
        path = anchor.get("href", "").split("?")[0]
        found = re.fullmatch(pattern, path)
        if not found:
            continue
        ident = found[1]
        image = anchor.find(".//img")
        name = (image.get("alt") or "") if image is not None else ""
        if source == "letmoe":
            name = anchor.xpath("string(.//p[1])")
        if not name and source not in ("kungal", "letmoe", "moyu"):
            name = anchor.text_content()
        name = " ".join(name.split())
        if not name or ident in games or len(name) > 500:
            continue
        cover = image.get("src", "") if image is not None else ""
        if not cover and source == "novelgame":
            cover = root.xpath("string(//a[@href=$path]//img/@src)", path=path)
        summary = anchor.text_content()
        if "暂无资源" in summary or "暂无补丁" in summary:
            continue
        tags = []
        if source == "moyu":
            if "机翻" in summary or "AI" in summary:
                kind = "机翻补丁"
            elif any(v in summary for v in ("汉化", "翻译", "人工")):
                kind = "汉化补丁"
            elif "存档" in summary:
                kind = "存档"
            else:
                kind = "补丁"
            tags = [kind]
        owner = anchor.xpath("string(.//*[@title][1]/@title)") if source == "kungal" else ""
        release = ""
        count = None
        if source == "letmoe":
            hints = anchor.xpath(".//@title")
            owner = anchor.xpath("string(.//p[@title]/@title)")
            count = next((int(m[1]) for h in hints if (m := re.fullmatch(r"([1-9]\d*)\s*个资源", h))), None)
            # 同一个列表也包含只有资料、尚未上传任何文件的作品。
            if not count:
                continue
            stamp = re.search(r"\d{4}-\d{2}-\d{2}$", summary.strip())
            release = stamp[0] if stamp else ""
        refs = {source: ident}
        if source in PUBLIC_SITES:
            refs["nextmoe"] = ident
        games[ident] = Game(
            key=("nextmoe" if source in PUBLIC_SITES else source) + "-" + ident, title=name,
            cover=artwork(urljoin(SITES[source], cover)) if cover and not cover.startswith("data:") else "",
            refs=refs, company=owner[:100], date=release, free=source in ("cngal", "novelgame"), tags=tags,
            adult=bool(anchor.xpath('.//*[normalize-space(text())="R18" or normalize-space(text())="R-18"]')),
            languages={"cngal": ["中文"], "novelgame": ["日文"]}.get(source, []),
            links=[GameLink(source=source, label=name, kind=kind, url=urljoin(SITES[source], path), count=count)],
        )
    if not games:
        raise ValueError("公开目录暂无可用条目")
    return list(games.values())[:100]


async def external(client: httpx.AsyncClient, source: str, q: str, token: str, adult: bool) -> list[Game]:
    if source in PAGES:
        response = await client.get(SITES[source])
        response.raise_for_status()
        rows = visible_list(source, response.text)
    elif source == "key":
        rows = trials()
    elif source == "steam" and q:
        payload = await data(client, SITES["steam"] + "api/storesearch/", term=q, l="schinese", cc="cn")
        return [
            Game(key=f"steam-{item['id']}", title=item["name"], cover=artwork(item.get("tiny_image")),
                 refs={"steam": str(item["id"])}, links=[link_for("steam", str(item["id"]))],
                 platforms=strings([k for k, on in (item.get("platforms") or {}).items() if on], PLATFORMS))
            for item in payload.get("items", []) if item.get("type") == "app"
        ]
    elif source == "bangumi" and q:
        from urllib.parse import quote
        payload = await data(client, "https://api.bgm.tv/search/subject/" + quote(q, safe=""),
                             type=4, responseGroup="small", max_results=20)
        return [Game(key=f"bangumi-{x['id']}", title=x.get("name_cn") or x["name"], original=x["name"],
                     cover=artwork((x.get("images") or {}).get("large")), refs={"bangumi": str(x["id"])},
                     links=[link_for("bangumi", str(x["id"]))])
                for x in payload.get("list", []) if x.get("type") == 4 and (adult or not x.get("nsfw"))]
    elif source == "vndb" and q:
        return await vn_games(client, q, [])
    elif source == "touchgal" and token and q:
        payload = await data(client, TOUCH + "/games/search", token, keyword=q, allowNsfw=adult)
        return [Game(key="touchgal-" + x["uniqueId"], title=x["name"], refs={"touchgal": x["uniqueId"]},
                     links=[link_for("touchgal", x["uniqueId"])]) for x in payload["data"]["items"]]
    else:
        return []
    return [x for x in rows if normalized(q) in normalized(x.title + x.original + x.company)]


def _moyu_page(url: str) -> bool:
    return bool(re.match(r"^https://(?:www\.)?moyu\.moe/(?:galgame|patch|resource)/[0-9]+(?:[/?#]|$)", url))


def patch_rows(patch: dict) -> list[GameLink]:
    result = []
    for row in patch.get("resources") or []:
        kind = PATCH_KIND.get(row.get("type"))
        if kind and (url := web_address(row.get("web_url") or patch.get("web_url") or "")) and _moyu_page(url):
            result.append(GameLink(source="moyu", label=row.get("title") or row.get("name") or kind,
                                   kind=kind, url=url, resource_id=str(row.get("id") or patch.get("id") or ""),
                                   language=labels(row.get("language"), LANGS),
                                   platform=labels(row.get("platform"), PLATFORMS)))
    return result


def labels(value, names: dict) -> str:
    return " · ".join(strings(value if isinstance(value, list) else [value], names))


def game_page(value: str) -> Game | None:
    """只接收已知作品页，去掉跟踪参数，不把链接发送到其他搜索服务。"""
    match = re.fullmatch(r"(?:https?://)?(?:www\.)?(?:touchgal\.pro/([a-z0-9]{8})|"
                         r"galgames\.vip/posts/([a-z0-9_-]{1,64}))/?(?:[?#].*)?", value, re.I)
    if not match:
        return None
    source, ident = ("touchgal", match[1]) if match[1] else ("huang", match[2])
    url = (ENTRY["touchgal"] if match[1] else SITES["huang"] + "posts/") + ident
    label = NAMES[source] + " · " + ident
    return Game(key=source + "-" + ident, title=label, refs={source: ident},
                links=[GameLink(source=source, label="原站作品页", kind="作品页", url=url)])


async def touch_card(client: httpx.AsyncClient, token: str, ident: str, adult: bool) -> Game:
    """只在用户进入详情或粘贴完整条目地址后读取完整资料。"""
    item = (await data(client, f"{TOUCH}/games/{ident}", token, allowNsfw=adult))["data"]
    average = (item.get("rating") or {}).get("average")
    return Game(key="touchgal-" + ident, title=item["name"], original=next(iter(item.get("aliases") or []), ""),
                intro=item.get("introduction") or "", company=" / ".join(strings(
                    c.get("name") for c in item.get("companies") or [])),
                cover=artwork(item.get("bannerUrl")), date=item.get("releaseDate") or "",
                ratings={"TouchGal": average} if average is not None else {},
                tags=strings([*(item.get("type") or []), *(item.get("tags") or [])]),
                languages=strings(item.get("language") or [], LANGS),
                platforms=strings(item.get("platform") or [], PLATFORMS), refs={"touchgal": ident},
                links=[link_for("touchgal", ident)])


async def enrich_updates(client: httpx.AsyncClient, token: str, adult: bool, games: list[Game],
                         notices: list[str]) -> None:
    """整页一次查询补全跨站更新的封面、月份、评分和标签。"""
    ids = {game.refs["nextmoe"]: game for game in games if "nextmoe" in game.refs}
    if not ids:
        return
    try:
        rows = await data(client, ROOT + "/catalog/works", token,
                          ids=",".join(list(ids)[:100]), nsfw=adult, include=FIELDS)
        for row in rows["items"]:
            game = ids.get(str(row["id"]))
            if not game:
                continue
            meta = catalog_game(row)
            if normalized(game.title) not in (normalized(meta.title), normalized(meta.original)):
                continue
            meta.links = [link for link in meta.links if link.source not in PUBLIC_SITES]
            merge(game, meta)
            game.cover = meta.cover or game.cover
            game.company = meta.company or game.company
    except ERRORS as exc:
        notices.append(error_text("nextmoe", exc))


async def catalog(client: httpx.AsyncClient, library: GameLibrary, *, q: str, section: str, source: str,
                  adult: bool, cursor: str, platform: str, sort: str, month: str = "") -> GamePage:
    """合并同一作品。用户切换到指定来源后仅显示该来源提供的条目。"""
    page = GamePage()
    patch_mode = section in ("translated", "patches")
    token = await library.secret("nextmoe")
    touch = await library.secret("touchgal")
    if entry := game_page(q):
        if "touchgal" in entry.refs and touch:
            try:
                entry = await touch_card(client, touch, entry.refs["touchgal"], adult)
            except ERRORS as exc:
                page.notices.append(error_text("touchgal", exc))
        page.items = [entry]
        return page
    if re.search(r"https?://", q, re.I):
        page.notices.append("作品链接格式未识别。网盘分享和压缩包请在游戏详情的「导入链接」中添加。")
        return page
    tasks = []
    filters = {"limit": 24, "include": FIELDS, "nsfw": adult}
    if not adult:
        filters["content_limit"] = "sfw"
    if cursor:
        filters["cursor"] = cursor
    if q:
        filters["q"] = q
    if platform in ("win", "and", "ios", "mac", "lin"):
        filters["platform"] = platform
    today = date.today()
    calendar = section == "new" and not q
    if section == "domestic":
        filters["olang"] = "zh,zh-Hans,zh-Hant"
    if not q and section in ("all", "domestic", "hot"):
        # 发现和分类以近期发售为主，按名称搜索时仍可覆盖全部年份。
        window = 180 if section == "all" else 365
        filters.update(released_before=today.isoformat(), released_after=(today - timedelta(days=window)).isoformat(),
                       limit=30, sort="rating_vndb" if section == "all" else "rating_bangumi")
        filters.setdefault("olang", "ja,zh,zh-Hans,zh-Hant")
    if sort in ("rating_bangumi", "rating_vndb", "rating_nextmoe"):
        filters["sort"] = sort
    if calendar:
        filters = {k: v for k, v in filters.items() if k not in ("sort", "platform")}
        filters.update(olang="ja,zh,zh-Hans,zh-Hant", status="released", month=month or today.strftime("%Y-%m"),
                       limit=100)
    elif section == "new":
        filters["released_before"] = today.isoformat()

    async def main_list() -> list[Game]:
        patches = {}
        if patch_mode and token and not q:
            params = {"limit": 24, "nsfw": adult, "include": "resources", "has_resources": True, "sort": "updated"}
            if section == "translated":
                params["type"] = "manual,ai,machine_polishing,machine"
            if cursor:
                params["cursor"] = cursor
            items = await data(client, ROOT + "/moyu/patches", token, **params)
            page.next_cursor = items.get("next_cursor") or ""
            patches = {str(p["catalog_work_id"]): p for p in items["items"] if p.get("catalog_work_id")}
            if not patches:
                return []
            answer = await data(client, ROOT + "/catalog/works", token, ids=",".join(patches), include=FIELDS, nsfw=adult)
        else:
            path = "calendar" if calendar else "works"
            answer = await data(client, ROOT + "/catalog/" + path, token, **filters)
            page.next_cursor = answer.get("next_cursor") or ""
        rows = [catalog_game(row) for row in answer["items"] if row.get("medium") in (None, "galgame", "game")]
        if patch_mode and token and q and rows:
            response = await data(client, ROOT + "/moyu/patches", token, nsfw=adult, include="resources",
                                  refs=",".join("catalog:" + row.refs["nextmoe"] for row in rows))
            patches = {str(p["catalog_work_id"]): p for p in response["items"] if p.get("catalog_work_id")}
        if patch_mode:
            rows = [x for x in rows if x.refs["nextmoe"] in patches]
            for game in rows:
                game.links.extend(patch_rows(patches[game.refs["nextmoe"]]))
            rows = [x for x in rows if any(link.source == "moyu" for link in x.links)]
        if calendar:
            rows = [x for x in rows if x.date.startswith(filters["month"]) and x.date <= today.isoformat()]
        if section == "new" or (not q and not sort and section in ("all", "domestic")):
            rows.sort(key=lambda x: x.date, reverse=True)
        return rows

    if source != "all":
        sources = [source]
    elif section == "updates":
        sources = list(PUBLIC_SITES)
    elif patch_mode:
        sources = ["nextmoe" if token else "moyu"]
    elif section == "free":
        sources = ["cngal", "novelgame", "key"]
    elif section == "demo":
        sources = ["key"]
    else:
        sources = ["nextmoe"]
        if q and not cursor and section == "all":
            sources += ["vndb", "bangumi", "steam", "key"]
            if touch:
                sources.append("touchgal")
        elif section == "domestic" and not cursor and q:
            sources.append("cngal")
    for key in sources:
        if key in ("huang", "itch"):
            page.notices.append(NAMES[key] + " · 请使用浏览器搜索，将可用的分享链接导入游戏库")
        if key == "touchgal" and not touch:
            page.notices.append("TouchGal · 配置开发者密钥后可站内搜索，也可直接前往原站")
        if key in ("vndb", "steam", "bangumi", "touchgal") and not q:
            page.notices.append("在顶部搜索框输入游戏名")
        if key in PAGES and q and source != "all":
            page.notices.append(NAMES[key] + " · 仅筛选公开目录，更多结果请在原站查询")
        if key == "letmoe" and not token and source != "all":
            page.notices.append("托管文件下载需要 NextMoe 密钥")
        tasks.append(main_list() if key == "nextmoe" else external(client, key, q, touch, adult))
    results = await asyncio.gather(*tasks, return_exceptions=True)
    games = []
    feeds = []
    for key, result in zip(sources, results):
        if isinstance(result, Exception):
            page.notices.append(error_text(key, result))
            if key == "nextmoe" and source == "all" and not q and not cursor:
                try:
                    games.extend(await external(client, "moyu" if patch_mode else "cngal", "", "", adult))
                except ERRORS:
                    page.notices.append("备用目录暂时不可用")
        elif key in PUBLIC_SITES:
            feeds.append(result)
        else:
            games.extend(result)
    if feeds:
        # 各站按站内更新顺序交替取条目，避免一个来源独占首屏。
        updates = grouped([item for group in zip_longest(*feeds) for item in group if item])
        if source == "all" and updates:
            await enrich_updates(client, token, adult, updates, page.notices)
        games.extend(updates)
    page.items = grouped([g for g in games if adult or not g.adult])
    if section == "translated":
        page.items = [x for x in page.items if any(l.kind in ("汉化补丁", "机翻补丁") for l in x.links)]
    lookup = {x.refs["vndb"]: x for x in page.items if "vndb" in x.refs and not x.platforms}
    if lookup:
        try:
            for item in await vn_games(client, "", list(lookup)):
                if target := lookup.get(item.refs["vndb"]):
                    merge(target, item)
        except ERRORS as exc:
            page.notices.append(error_text("vndb", exc))
    return page


async def details(client: httpx.AsyncClient, library: GameLibrary, game: Game, adult: bool) -> dict:
    """详情按编号取资源，只显示元数据，不预取计次的下载地址。"""
    notices = []
    key = await library.secret("nextmoe")
    touch = await library.secret("touchgal")
    ident = game.refs.get("nextmoe", "")
    if not ident.isdigit():
        ref = next((f"{k}:{v}" for k, v in game.refs.items()
                    if k in ("bangumi", "vndb", "steam") and re.fullmatch(r"v?\d+", v)), "")
        if ref:
            try:
                result = await data(client, ROOT + "/catalog/works", key, refs=ref, nsfw=adult)
                if len(result["items"]) == 1:
                    ident = str(result["items"][0]["id"])
                    game.refs["nextmoe"] = ident
            except ERRORS as exc:
                notices.append(error_text("nextmoe", exc))
    # 列表与收藏仅提供关联编号，过期的文件和上次授权的取链入口都要重新核对。
    game.links = [link for link in game.links
                  if link.source not in (*PUBLIC_SITES, "touchgal") and link.kind != "原站"]
    if game.key.startswith("touchgal-") and re.fullmatch(r"[a-zA-Z0-9]{8}", game.refs.get("touchgal", "")):
        game.links.append(link_for("touchgal", game.refs["touchgal"]))
    # 清理旧收藏里根据第一个外部编号生成的商店链接，改用官方标记的对应页面。
    if game.key.startswith("nextmoe-"):
        game.links = [link for link in game.links if link.source != "steam"]
        game.refs.pop("steam", None)
    query = {}
    if ident.isascii() and ident.isdigit():
        query["nextmoe"] = data(client, ROOT + "/catalog/works/" + ident, key, nsfw=adult,
                                include=FIELDS + ",platforms,releases,relations,links")
        if key:
            query["letmoe"] = data(client, ROOT + f"/letmoe/works/{ident}/resources", key, nsfw=adult,
                                   type=",".join(LET_KIND), limit=100)
            query["moyu"] = data(client, ROOT + "/moyu/patches", key, refs="catalog:" + ident,
                                 include="resources", nsfw=adult)
    if touch and "huang" not in game.refs:
        query["touchgal"] = touch_details(client, touch, game, adult)
    if not key and ident.isascii() and ident.isdigit():
        # 公开站点和资料查询并行进行。只将候选记录交给公开页核对，不传密钥。
        query["public"] = match_public_pages(client, game, notices)
    results = await asyncio.gather(*query.values(), return_exceptions=True)
    for name, result in zip(query, results):
        if isinstance(result, Exception):
            notices.append(error_text(name, result))
            continue
        try:
            if name == "public":
                continue
            if name == "nextmoe":
                merge(game, catalog_game(result))
            elif name == "moyu":
                for patch in result["items"]:
                    for link in patch_rows(patch):
                        if link not in game.links:
                            game.links.append(link)
            elif name == "touchgal":
                if result:
                    result.links = [link for link in result.links if link.kind != "作品页"]
                    merge(game, result)
            else:
                for row in result["items"]:
                    if row.get("type") not in LET_KIND:
                        continue
                    link = GameLink(
                        source="letmoe", label=row.get("title") or row.get("version") or "游戏资源",
                        kind=LET_KIND[row["type"]], language=labels(row.get("language"), LANGS),
                        platform=labels(row.get("platform"), PLATFORMS), size=str(row.get("size") or ""),
                        action="resolve", url=row.get("web_url") or "", resource_id=str(row["id"]),
                    )
                    if link not in game.links:
                        game.links.append(link)
        except ERRORS as exc:
            notices.append(error_text(name, exc))
    if "public" not in query:
        await match_public_pages(client, game, notices)
    for trial in trials():
        if {normalized(game.title), normalized(game.original)} & {normalized(trial.title), normalized(trial.original)}:
            merge(game, trial)
    return {"game": game, "notices": notices}


async def touch_details(client: httpx.AsyncClient, token: str, game: Game, adult: bool) -> Game | None:
    ident = game.refs.get("touchgal", "")
    if not re.fullmatch("[a-zA-Z0-9]{8}", ident):
        matches = await external(client, "touchgal", game.title, token, adult)
        matches = [x for x in matches if normalized(x.title) in (normalized(game.title), normalized(game.original))]
        if len(matches) != 1:
            return None
        ident = matches[0].refs["touchgal"]
    if not re.fullmatch("[a-zA-Z0-9]{8}", ident):
        return None
    card = await touch_card(client, token, ident, adult)
    for path, kind in (("resources", "本体"), ("patches", "补丁")):
        payload = await data(client, f"{TOUCH}/games/{ident}/{path}", token, allowNsfw=adult)
        for item in payload["data"]["items"]:
            target = web_address(item.get("deepLink") or "")
            if target and (urlsplit(target).hostname not in ("www.touchgal.pro", "www.touchgal.ink")
                           or urlsplit(target).path != "/" + ident):
                target = ""
            card.links.append(GameLink(
                source="touchgal", label=item.get("name") or "资源链接", kind=kind,
                url=target or ENTRY["touchgal"] + ident, size=labels(item.get("sizes"), {}),
                language=labels(item.get("languages"), LANGS), platform=labels(item.get("platforms"), PLATFORMS),
            ))
    return card


async def resolve(client: httpx.AsyncClient, library: GameLibrary, rid: str, adult: bool) -> list[dict]:
    """取链只由用户点击触发。托管文件地址短暂保留在内存，任务只持久化编号。"""
    if not re.fullmatch(r"[0-9]{1,24}", rid):
        raise ValueError("资源编号无效")
    key = await library.secret("nextmoe")
    if not key:
        raise ValueError("请先配置 NextMoe 密钥")
    result = await data(client, ROOT + f"/letmoe/resources/{rid}/file", key, nsfw=adult)
    now = time.monotonic()
    library.mirrors = {k: v for k, v in library.mirrors.items() if v[0] > now}
    mirrors = []
    for item in result.get("mirrors") or []:
        hosted = item.get("kind") == "hosted"
        mid = str(item["id"])
        url = web_address(item.get("url") or "")
        if not url:
            continue
        if hosted:
            library.mirrors[(rid, mid, adult)] = (now + 180, url)
        mirrors.append({"id": mid, "hosted": hosted, "label": item.get("provider") or ("托管文件" if hosted else "网盘"),
                        "url": "" if hosted else url, "passcode": item.get("extract_code") or "",
                        "password": item.get("archive_password") or ""})
    return mirrors


async def hosted_file(client: httpx.AsyncClient, library: GameLibrary, payload: dict) -> dict:
    rid, mid, adult = str(payload["resource_id"]), str(payload.get("mirror_id", "")), bool(payload.get("adult"))
    key = (rid, mid, adult)
    if library.mirrors.get(key, (0, ""))[0] <= time.monotonic():
        await resolve(client, library, rid, adult)
    cached = library.mirrors.pop(key, None)
    if not cached:
        raise ValueError("原托管地址不可用，请重新选择资源")
    name = unquote(urlsplit(cached[1]).path.rsplit("/", 1)[-1])
    if not re.fullmatch(r"[^/\\:*?\"<>|]{1,160}\.(?:7z|zip|rar|\d{3,5})", name, re.I):
        name = f"LetMoe-{rid}.zip"
    return {"url": cached[1], "filename": name}
