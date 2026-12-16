"""Mikan 动画 RSS 搜索、番剧封面墙和字幕组发行列表。"""

import asyncio
import re
from typing import Any, NamedTuple
from urllib.parse import parse_qs, urljoin, urlsplit
from xml.etree.ElementTree import Element, ParseError

import httpx
from bs4 import BeautifulSoup, Tag
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from app.core.models import (
    AppSettings, BangumiCard, BangumiDetailResponse, BangumiListResponse, BangumiSubgroup,
    EngineType, MediaCategory, MediaDownloadPayload, MediaItem, ProviderHealth, format_bytes,
)
from app.providers.anime.nyaa import (
    _anime_item, _anime_snapshot, _filter_anime, _http_url, _nonnegative_int, _published_at,
    _rss_items, _rss_size, _text,
)
from app.providers.base import BaseProvider, build_http_client

_SITE = "https://mikanani.me"
_SITES = ("https://mikanani.me", "https://mikanime.tv")
_PREFERRED_SITE: dict[tuple[bool, str], str] = {}
_HEDGE_DELAY_SEC = 2.5
_SNAPSHOT = (
    ("dandadan", "[ANi] 胆大党 / Dandadan - 08 [1080P][Baha][WEB-DL][AAC AVC][CHT]", "486 MiB", 912, "fri"),
    ("dungeon-meshi", "[桜都字幕组] 迷宫饭 / Dungeon Meshi [01-24][1080p][简体内嵌]", "11.8 GiB", 318, "thu"),
)


class MikanProvider(BaseProvider):
    """查询 Mikan 关键词或经典 RSS。"""

    name = "mikan"
    display_name = "Mikan"
    supported_categories = [MediaCategory.ANIME]
    preferred_engine = EngineType.ARIA2

    def __init__(self) -> None:
        """保留最近一次首页分区，供无分区信息的搜索卡片和详情页使用。"""
        self._wall_cards: dict[str, BangumiCard] = {}

    async def search(
        self, query: str, filters: dict[str, Any], page: int, settings: AppSettings
    ) -> tuple[list[MediaItem], ProviderHealth]:
        """请求 Mikan RSS，无法读取时提供离线快照。"""
        query = query.strip()
        try:
            response = await _fetch_mikan(
                "/RSS/Search" if query else "/RSS/Classic",
                settings,
                params={"searchstr": query} if query else None,
                timeout=12.0,
            )
            items = [item for node in _rss_items(response.content) if (item := self._parse_item(node))]
        except (httpx.HTTPError, ParseError, DefusedXmlException, ValueError):
            items = _anime_snapshot(self.name, _SNAPSHOT, query, filters, page)
            return items, ProviderHealth(ok=False, count=len(items), message="无法读取 Mikan RSS，已切换至离线快照。请检查网络或代理设置")
        items = _filter_anime(items, filters, page)
        return items, ProviderHealth(ok=True, count=len(items))

    def _parse_item(self, node: Element) -> MediaItem | None:
        """提取 Mikan 种子附件和嵌套的发布时间、体积。"""
        title = _text(node, "title")
        enclosure = node.find("{*}enclosure")
        torrent = node.find("{*}torrent")
        link = _text(node, "link")
        download = enclosure.get("url", "") if enclosure is not None else ""
        if not download and urlsplit(link).path.endswith(".torrent"):
            download = link
        torrent_url = _http_url(urljoin(_SITE, download)) if download else None
        if not title or not torrent_url:
            return None
        size = _nonnegative_int(enclosure.get("length")) if enclosure is not None else None
        published = _text(node, "pubDate")
        if torrent is not None:
            if not size:
                size = _nonnegative_int(_text(torrent, "contentLength")) or size
            published = published or _text(torrent, "pubDate")
        identifier = urlsplit(torrent_url).path.rsplit("/", 1)[-1].removesuffix(".torrent")
        return _anime_item(
            self.name, identifier, title, size_bytes=size, size_text=format_bytes(size) if size is not None else "",
            published_at=_published_at(published), day=_text(node, "dayOfWeek") or _text(node, "day"),
            subtitle_text=_text(node, "description"), payload=MediaDownloadPayload(torrent_url=torrent_url),
        )

    async def list_bangumi(
        self, day: str = "all", query: str = "", settings: AppSettings | None = None, *, season: str = "",
    ) -> BangumiListResponse:
        """读取首页或站内搜索的番剧卡片，按放送星期筛选。"""
        query = query.strip()
        message = None
        seasons = []
        try:
            effective_settings = settings or AppSettings()
            if query:
                page, active_site, active_settings = await _read_page_with_fallback(
                    "/Home/Search", effective_settings, params={"searchstr": query}, timeout=12.0,
                )
                async with build_http_client(active_settings, timeout=12.0) as client:
                    cards, message = await _search_cards(client, page, self._wall_cards, site=active_site)
            else:
                path = "/Home/BangumiCoverFlowByDayOfWeek" if season else "/"
                params = {"year": season[:4], "seasonStr": _SEASONS[int(season[-1]) - 1]} if season else None
                page, site, _ = await _read_page_with_fallback(path, effective_settings, params=params)
                cards = await asyncio.to_thread(_home_cards, page, site)
                if not season:
                    seasons = _season_index(page)
                    self._wall_cards = {card.bangumi_id: card for card in cards}
        except (httpx.HTTPError, ValueError) as exc:
            message = f"{_reason(exc)}，暂时无法取得该季度目录。" if season else f"{_reason(exc)}，已显示离线番剧快照。请检查网络或代理设置。"
            cards = [] if season else [
                show.card(bangumi_id) for bangumi_id, show in _SHOWS.items()
                if query.casefold() in show.title.casefold()
            ]
        items = list({card.bangumi_id: card for card in cards}.values())
        return BangumiListResponse(items=items, total=len(items), is_fallback=bool(message), message=message,
                                   season=season or next(iter(seasons), None), seasons=seasons).for_day(day)

    async def get_bangumi_detail(
        self, bangumi_id: str, settings: AppSettings | None = None,
    ) -> BangumiDetailResponse:
        """优先读取分组种子表，详情不可用时依次读取 RSS 与本地快照。"""
        if not re.fullmatch(r"[0-9]+", bangumi_id):
            raise ValueError("Mikan 番剧编号必须为数字")
        detail = BangumiDetailResponse(
            bangumi_id=bangumi_id, title=f"番剧 {bangumi_id}", rss_url=_feed(bangumi_id),
        )
        show = _SHOWS.get(bangumi_id)
        card = self._wall_cards.get(bangumi_id) or (show.card(bangumi_id) if show else None)
        if card:
            detail.title, detail.cover_url = card.title, card.cover_url
            detail.day_of_week, detail.day_label = card.day_of_week, card.day_label
        try:
            effective_settings = settings or AppSettings()
            try:
                page, site, _ = await _read_page_with_fallback(
                    f"/Home/Bangumi/{bangumi_id}", effective_settings, timeout=15.0,
                )
                return await asyncio.to_thread(_parse_detail, page, detail, site)
            except (httpx.HTTPError, ValueError) as exc:
                detail.is_fallback = True
                detail.message = _reason(exc)
            response = await _fetch_mikan(
                "/RSS/Bangumi", effective_settings, params={"bangumiId": bangumi_id}, timeout=12.0,
            )
            channel = ElementTree.fromstring(response.content).find("{*}channel")
            if channel is None:
                raise _PageError("Mikan 返回的内容缺少 RSS 频道")
            title = _text(channel, "title").removeprefix("Mikan Project - ").strip()
            detail.title = title or detail.title
            nodes = channel.findall("{*}item")
            detail.torrents = [item for node in nodes if (item := self._parse_item(node))]
            if nodes and not detail.torrents:
                raise _PageError("RSS 条目缺少种子附件")
            detail.message += "，已读取番剧 RSS。RSS 未提供每条种子的字幕组编号。"
            return detail
        except (httpx.HTTPError, ParseError, DefusedXmlException, ValueError) as exc:
            detail.is_fallback = True
            reason = detail.message or _reason(exc)
            if show:
                show.add_releases(detail)
                detail.message = f"{reason}，且 RSS 不可用。已显示该番剧的离线种子快照。"
            else:
                detail.message = f"{reason}，且 RSS 不可用。本地尚无该番剧快照，请检查网络或代理设置。"
            return detail


_DAY_CODES = {
    "0": "sun", "1": "mon", "2": "tue", "3": "wed", "4": "thu",
    "5": "fri", "6": "sat", "7": "movie", "8": "ova",
}
_LABELS = {
    "mon": "星期一", "tue": "星期二", "wed": "星期三", "thu": "星期四", "fri": "星期五",
    "sat": "星期六", "sun": "星期日", "movie": "剧场版", "ova": "OVA",
}


class _PageError(ValueError):
    """可以直接向用户说明的页面读取错误。"""


def _reason(exc: Exception) -> str:
    """将网络与页面错误转换为中文提示。"""
    if isinstance(exc, _PageError):
        return str(exc)
    if isinstance(exc, httpx.TimeoutException):
        return "访问 Mikan 超时"
    if isinstance(exc, httpx.ConnectError):
        return "无法连接 Mikan（请检查本地代理或网络）"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"Mikan 返回 HTTP {exc.response.status_code}"
    return "无法读取 Mikan"


async def _fetch_mikan(
    path: str, settings: AppSettings, *, params: dict[str, Any] | None = None, timeout: float = 10.0,
) -> httpx.Response:
    """依次尝试主站与官方镜像；尊重用户显式代理配置，绝不静默改走直连。"""
    candidates: list[tuple[str, AppSettings]] = [(site, settings) for site in _SITES]

    last_exc: Exception | None = None
    for site, cfg in candidates:
        try:
            async with build_http_client(cfg, timeout=timeout) as client:
                response = await client.get(site + path, params=params)
                response.raise_for_status()
                return response
        except httpx.HTTPStatusError as exc:
            last_exc = exc
            if exc.response.status_code in (403, 429):
                continue
            raise
        except httpx.HTTPError as exc:
            last_exc = exc
            continue
    assert last_exc is not None
    raise last_exc


async def _read_page(client: httpx.AsyncClient, path: str, *, site: str = _SITE, **kwargs: Any) -> BeautifulSoup:
    """读取公开页面，遇到访问限制时交给调用方降级。"""
    response = await client.get(site + path, **kwargs)
    if response.headers.get("cf-mitigated") == "challenge":
        raise _PageError("Mikan 要求人机验证")
    if response.status_code in (403, 429):
        raise _PageError(f"Mikan 限制访问（HTTP {response.status_code}）")
    response.raise_for_status()
    return await asyncio.to_thread(_parse_page, response.text)


def _parse_page(text: str) -> BeautifulSoup:
    """解析公开 HTML 并识别验证页，避免阻塞其他接口请求。"""
    page = BeautifulSoup(text, "lxml")
    if page.select_one("#challenge-form, .cf-turnstile, #captcha") or (
        page.title and re.search(r"Just a moment|人机验证|验证码", page.title.get_text(), re.I)
    ):
        raise _PageError("Mikan 要求人机验证")
    return page


_SEASONS = "冬春夏秋"


def _season_index(page: BeautifulSoup) -> list[str]:
    """从站点的桌面和移动菜单读取实际可用季度，合并重复项。"""
    seasons = set()
    for node in page.select("[data-year][data-season]"):
        year, season = str(node["data-year"]), str(node["data-season"])
        if re.fullmatch(r"[0-9]{4}", year) and len(season) == 1 and season in _SEASONS:
            seasons.add(f"{year}-Q{_SEASONS.index(season) + 1}")
    return sorted(seasons, reverse=True)


def _home_cards(page: BeautifulSoup, site: str = _SITE) -> list[BangumiCard]:
    """按首页放送分区解析一整周的番剧卡片。"""
    sections = page.select(".sk-bangumi[data-dayofweek]")
    if not sections:
        raise _PageError("Mikan 首页缺少放送分区")
    cards = []
    for section in sections:
        if weekday := _day_code(section):
            for li in section.select("li"):
                if card := _card(li, weekday, site):
                    cards.append(card)
    return cards


async def _read_page_with_fallback(
    path: str, settings: AppSettings, *, params: dict[str, Any] | None = None, timeout: float = 10.0,
) -> tuple[BeautifulSoup, str, AppSettings]:
    """带首选镜像记忆与错峰竞速的页面读取；严格遵守用户代理设置，快站直接命中不重复请求备站。"""
    pref_key = (bool(settings.proxy_enabled), settings.active_proxy_url or "")
    preferred = _PREFERRED_SITE.get(pref_key)
    ordered_sites = (
        [preferred, *(s for s in _SITES if s != preferred)]
        if preferred in _SITES
        else list(_SITES)
    )

    async def probe_site(site: str) -> tuple[BeautifulSoup, str, AppSettings]:
        """向单个 Mikan 镜像请求页面并在独立上下文内关闭连接。"""
        async with build_http_client(settings, timeout=timeout) as client:
            page = await _read_page(client, path, site=site, params=params)
            return page, site, settings

    def is_retryable(exc: BaseException) -> bool:
        """仅对网络/超时或 5xx 临时错误回退备站；4xx 与人机校验错误直接向上传递。"""
        if isinstance(exc, _PageError):
            return False
        if isinstance(exc, httpx.HTTPStatusError):
            return exc.response.status_code in (500, 502, 503, 504)
        return isinstance(exc, httpx.HTTPError)

    if len(ordered_sites) == 1:
        res = await probe_site(ordered_sites[0])
        _PREFERRED_SITE[pref_key] = res[1]
        return res

    primary = asyncio.create_task(probe_site(ordered_sites[0]))
    try:
        done, _ = await asyncio.wait({primary}, timeout=_HEDGE_DELAY_SEC)
        if primary in done:
            try:
                res = primary.result()
                _PREFERRED_SITE[pref_key] = res[1]
                return res
            except Exception as exc:
                if not is_retryable(exc):
                    raise
                res = await probe_site(ordered_sites[1])
                _PREFERRED_SITE[pref_key] = res[1]
                return res

        secondary = asyncio.create_task(probe_site(ordered_sites[1]))
        pending = {primary, secondary}
        last_exc: Exception | None = None
        try:
            while pending:
                finished, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for task in finished:
                    try:
                        res = task.result()
                        _PREFERRED_SITE[pref_key] = res[1]
                        return res
                    except Exception as exc:
                        if not is_retryable(exc):
                            raise
                        last_exc = exc
            assert last_exc is not None
            raise last_exc
        finally:
            for rest in pending:
                rest.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
    except BaseException:
        if not primary.done():
            primary.cancel()
            await asyncio.gather(primary, return_exceptions=True)
        raise


def _feed(bangumi_id: str, subgroup_id: str = "") -> str:
    """拼出番剧或指定字幕组的精确订阅地址。"""
    base = f"{_SITE}/RSS/Bangumi?bangumiId={bangumi_id}"
    return f"{base}&subgroupid={subgroup_id}" if subgroup_id else base


def _asset(path: str, site: str = _SITE) -> str | None:
    """将站内资源路径或 CDN 地址补全为 HTTP 地址，并修正 mikanime.tv 海报路径大小写跳转 404。"""
    raw = path.strip()
    if not raw:
        return None
    resolved = _http_url(urljoin(site + "/", raw))
    if not resolved:
        return None
    parts = urlsplit(resolved)
    host = (parts.hostname or "").lower()
    if host in ("mikanime.tv", "mikanani.me") and parts.path.lower().startswith("/images/bangumi/"):
        fixed_path = "/images/Bangumi/" + parts.path[len("/images/bangumi/"):]
        return parts._replace(scheme="https", netloc="mikanani.me", path=fixed_path).geturl()
    return resolved


def _day_code(node: Tag) -> str:
    """读取卡片自身或所在分区的 Mikan 星期编码。"""
    owner = node if node.has_attr("data-dayofweek") else node.find_parent(attrs={"data-dayofweek": True})
    if owner is None:
        owner = node.select_one("[data-dayofweek]")
    return _DAY_CODES.get(str(owner["data-dayofweek"]), "") if owner else ""


def _schedule(page: BeautifulSoup) -> str:
    """从详情页的放送日期识别星期、剧场版或 OVA。"""
    for info in page.select(".bangumi-info"):
        value = info.get_text(strip=True)
        if "放送日期" in value:
            return next((day for day, label in _LABELS.items() if label in value), "")
    node = page.select_one("[data-dayofweek]")
    return _day_code(node) if node else ""


def _card_id(li: Tag) -> str:
    """读取卡片的数字编号，兼容搜索页包裹整个封面的详情链接。"""
    node = li.select_one("[data-bangumiid]")
    if node and re.fullmatch(r"[0-9]+", str(node["data-bangumiid"])):
        return str(node["data-bangumiid"])
    link = li.select_one('a[href*="/Home/Bangumi/"]')
    match = re.search(r"/Home/Bangumi/([0-9]+)(?:[/?#]|$)", str(link["href"])) if link else None
    return match[1] if match else ""


def _card(li: Tag, day: str, site: str = _SITE) -> BangumiCard | None:
    """提取番剧卡片的标题、封面、更新标签和订阅地址。"""
    identifier = _card_id(li)
    title = li.select_one(".an-text")
    if not identifier or not title:
        return None
    name = str(title.get("title") or title.get_text(" ", strip=True)).strip()
    if not name:
        return None
    cover = li.select_one("[data-src]") or li.select_one("img[data-original], img[src], [style*='background-image']")
    path = ""
    if cover:
        path = str(cover.get("data-src") or cover.get("data-original") or cover.get("src") or "")
        if not path and (match := re.search(r"""url\(\s*['"]?([^)'"]+)""", str(cover.get("style") or ""))):
            path = match[1].strip()
    date = li.select_one(".date-text")
    return BangumiCard(
        bangumi_id=identifier, title=name, day_of_week=day, day_label=_LABELS[day],
        cover_url=_asset(path, site),
        update_text=date.get_text(" ", strip=True) if date else "",
        updated_today=li.select_one(".num-node") is not None, rss_url=_feed(identifier),
    )


async def _search_cards(
    client: httpx.AsyncClient, page: BeautifulSoup, wall_cards: dict[str, BangumiCard], *, site: str = _SITE,
) -> tuple[list[BangumiCard], str | None]:
    """搜索卡片缺少放送信息时，限并发读取各番剧详情补齐星期。"""
    if not page.select_one(".an-ul, .no-subscribe-bangumi, .m-search-akarin, table.table-striped"):
        raise _PageError("无法识别 Mikan 搜索结果页")
    limit = asyncio.Semaphore(4)

    async def resolve(li: Tag) -> tuple[BangumiCard | None, str | None]:
        """读取一张卡片的实际放送分区，保留其他成功的搜索结果。"""
        identifier = _card_id(li)
        if not identifier or not li.select_one(".an-text"):
            return None, None
        weekday = _day_code(li)
        if not weekday and identifier in wall_cards:
            weekday = wall_cards[identifier].day_of_week
        if not weekday and identifier in _SHOWS:
            weekday = _SHOWS[identifier].day
        if not weekday:
            try:
                async with limit:
                    detail = await _read_page(client, f"/Home/Bangumi/{identifier}", site=site)
                weekday = _schedule(detail)
            except (httpx.HTTPError, ValueError) as exc:
                return None, f"{_reason(exc)}，已略过无法确认放送星期的番剧。"
        if not weekday:
            return None, "部分番剧未标注放送星期，已略过。"
        return _card(li, weekday, site), None

    rows = await asyncio.gather(*(resolve(li) for li in page.select(".an-ul > li")))
    return [card for card, _ in rows if card], next((msg for _, msg in rows if msg), None)


def _group_id(node: Tag) -> str:
    """从分区属性、导航锚点或订阅链接读取字幕组编号。"""
    for key in ("data-subtitlegroupid", "data-subgroupid", "data-anchor", "id", "href"):
        value = str(node.get(key, ""))
        match = re.fullmatch(r"#?(?:subgroup-)?([0-9]+)", value)
        if match:
            return match[1]
    if node.name == "a" and "/RSS/Bangumi?" in str(node.get("href", "")):
        query = parse_qs(urlsplit(node["href"]).query)
        for key, values in query.items():
            if key.lower() == "subgroupid" and re.fullmatch(r"[0-9]+", values[0]):
                return values[0]
    return ""


def _read_groups(page: BeautifulSoup, bangumi_id: str) -> dict[str, BangumiSubgroup]:
    """从左栏和分组标题读取字幕组；发布组主页编号与订阅编号可能不同。"""
    groups = {}
    for node in page.select(".leftbar-item, a.subgroup-name, .subgroup-text"):
        name = node.select_one('.subgroup-name, a[href*="/Home/PublishGroup/"]') or node.find("a") or node
        rss = node.select_one('a[href*="/RSS/Bangumi?"]')
        identifier = _group_id(rss) if rss else ""
        identifier = identifier or _group_id(node) or _group_id(name)
        label = name.get_text(" ", strip=True)
        if identifier and label and identifier not in groups:
            groups[identifier] = BangumiSubgroup(id=identifier, name=label, rss_url=_feed(bangumi_id, identifier))
    return groups


def _set_group(item: MediaItem, group: BangumiSubgroup) -> None:
    """用表格所属的字幕组覆盖从发行标题推测的组名。"""
    old_name = item.metadata.subgroup
    if old_name and item.quality_tags[:1] == [old_name]:
        item.quality_tags.pop(0)
    languages = item.subtitle.removeprefix(old_name or "").removeprefix(" · ")
    item.subtitle = " · ".join(filter(None, (group.name, languages)))
    item.quality_tags.insert(0, group.name)
    item.metadata.subgroup = group.name
    item.metadata.subgroup_id = group.id
    group.count += 1


def _release(row: Tag, day: str) -> MediaItem | None:
    """按标题所在列定位大小和时间，兼容带复选框和无复选框的种子表。"""
    title_link = row.select_one('.magnet-link-wrap, a[href*="/Home/Episode/"], .torrent-title')
    if not title_link:
        return None
    title = title_link.get_text(" ", strip=True)
    link = row.select_one('a[href*=".torrent"], a.torrent[href]')
    torrent = _asset(str(link["href"])) if link else None
    clipboard = row.select_one('[data-clipboard-text^="magnet:"]')
    magnet = str(clipboard["data-clipboard-text"]) if clipboard else None
    if not title or not (torrent or magnet):
        return None
    cell = title_link.find_parent("td")
    columns = cell.find_next_siblings("td") if cell else []
    size = columns[0].get_text(strip=True) if columns else ""
    date = columns[1].get_text(strip=True).replace("/", "-") if len(columns) >= 2 else ""
    if torrent:
        identifier = urlsplit(torrent).path.rsplit("/", 1)[-1].removesuffix(".torrent")
    else:
        identifier = parse_qs(urlsplit(magnet).query).get("xt", [""])[0].removeprefix("urn:btih:")
    if not identifier:
        return None
    return _anime_item(
        "mikan", identifier, title, size_text=size, size_bytes=_rss_size(size), day=day,
        published_at=_published_at(date), payload=MediaDownloadPayload(magnet=magnet, torrent_url=torrent),
    )


def _poster(page: BeautifulSoup, site: str = _SITE) -> str | None:
    """提取详情海报的背景图或图片地址。"""
    poster = page.select_one(".bangumi-poster")
    if poster:
        match = re.search(r"""url\(\s*['"]?([^'")]+)['"]?\s*\)""", str(poster.get("style", "")), re.I)
        if match:
            return _asset(match[1], site)
        img = poster if poster.name == "img" else poster.find("img")
        if img:
            return _asset(str(img.get("data-src") or img.get("data-original") or img.get("src") or ""), site)
    return None


def _parse_detail(page: BeautifulSoup, base: BangumiDetailResponse, site: str = _SITE) -> BangumiDetailResponse:
    """按文档内的分区锚点关联表格，保留左栏顺序和没有种子的组。"""
    title = page.select_one("p.bangumi-title")
    if title:
        for rss in title.select("a.mikan-rss, a[href*='/RSS/']"):
            rss.decompose()
    if not title or not title.get_text(strip=True):
        raise _PageError("Mikan 详情页缺少番剧标题")
    detail = base.model_copy(deep=True)
    detail.title = title.get_text(" ", strip=True)
    detail.cover_url = _poster(page, site) or detail.cover_url
    if detail.day_of_week == "all" and (day := _schedule(page)):
        detail.day_of_week, detail.day_label = day, _LABELS[day]
    groups = _read_groups(page, detail.bangumi_id)
    current = ""
    tables_seen = False
    rows_seen = False
    for node in page.select(".subgroup-text, [id], table.table-striped"):
        if node.name != "table":
            identifier = _group_id(node)
            if not identifier and "subgroup-text" in node.get("class", []):
                rss = node.select_one('a[href*="/RSS/Bangumi?"]')
                identifier = _group_id(rss) if rss else ""
            if identifier in groups:
                current = identifier
            continue
        if "table-striped" not in node.get("class", []):
            continue
        tables_seen = True
        # 有的页面将编号放在表格或其外层容器，有的使用前置的字幕组标题。
        identifier = _group_id(node)
        if not identifier:
            owner = node.find_parent(attrs={"data-subtitlegroupid": True}) or node.find_parent(
                attrs={"data-subgroupid": True}
            )
            identifier = _group_id(owner) if owner else current
        group = groups.get(identifier)
        if group is None and len(groups) == 1:
            group = next(iter(groups.values()))
        for row in node.select("tbody tr"):
            rows_seen = True
            if item := _release(row, detail.day_of_week):
                if group is None:
                    raise _PageError("无法确认 Mikan 种子列表所属的字幕组")
                _set_group(item, group)
                detail.torrents.append(item)
    if (groups and not tables_seen) or (rows_seen and not detail.torrents):
        raise _PageError("Mikan 详情页未能读取种子链接")
    detail.subgroups = list(groups.values())
    return detail


class _ReleaseSample(NamedTuple):
    group_id: str
    group_name: str
    title: str
    size: str
    published: str
    info_hash: str


class _ShowSample(NamedTuple):
    title: str
    day: str
    poster: str
    updated: str
    releases: tuple[_ReleaseSample, ...]

    def card(self, bangumi_id: str) -> BangumiCard:
        """把快照转换为封面卡片，历史更新不显示今日角标。"""
        return BangumiCard(
            bangumi_id=bangumi_id, title=self.title, day_of_week=self.day, day_label=_LABELS[self.day],
            cover_url=f"{_SITE}/images/Bangumi/{self.poster}.jpg", update_text=f"{self.updated} 更新",
            rss_url=_feed(bangumi_id),
        )

    def add_releases(self, detail: BangumiDetailResponse) -> None:
        """还原已记录的发行条目及其实际下载、订阅地址。"""
        groups = {}
        for sample in self.releases:
            group = groups.get(sample.group_id)
            if group is None:
                group = BangumiSubgroup(
                    id=sample.group_id, name=sample.group_name, rss_url=_feed(detail.bangumi_id, sample.group_id),
                )
                groups[group.id] = group
            date = sample.published[:10].replace("-", "")
            item = _anime_item(
                "mikan", sample.info_hash, sample.title, size_bytes=_rss_size(sample.size), size_text=sample.size,
                published_at=_published_at(sample.published), day=self.day, payload=MediaDownloadPayload(
                    magnet=f"magnet:?xt=urn:btih:{sample.info_hash}",
                    torrent_url=f"{_SITE}/Download/{date}/{sample.info_hash}.torrent",
                ),
            )
            _set_group(item, group)
            item.metadata.is_fallback = True
            detail.torrents.append(item)
        detail.subgroups = list(groups.values())


# 取自 Mikan 2026-11-21 的放送分区，每部保留可核对的真实发行样本。
_SHOWS = {
    "4063": _ShowSample("魔法少女育成计划 restart", "mon", "202610/eb8f3663", "2026/11/20", (
        _ReleaseSample("1236", "绿茶字幕组", "[绿茶字幕组] 魔法少女育成计划 restart [06][WebRip][1080p][简繁日内封]",
                       "304.3 MB", "2026-11-18 22:51", "6388f179bb6f0f08ec541ecde47a9b010e7e95a9"),
    )),
    "4031": _ShowSample("天是红河岸", "tue", "202607/936c616f", "2026/11/18", (
        _ReleaseSample("583", "ANi", "[ANi] 赤河恋影 - 20 [1080P][Baha][WEB-DL][AAC AVC][CHT][MP4]",
                       "423.1 MB", "2026-11-18 02:15", "59340ba432ba1309f6c8fd612f5f232fc2994825"),
    )),
    "4056": _ShowSample("转生就是剑 第二季", "wed", "202610/6c0b660f", "2026/11/18", (
        _ReleaseSample("583", "ANi", "[ANi] 转生就是剑 第二季 - 08 [1080P][Baha][WEB-DL][AAC AVC][CHT][MP4]",
                       "398.8 MB", "2026-11-18 23:31", "8b09be1a04e5dbd0646e78989b466b412984da60"),
    )),
    "3887": _ShowSample("飙马野郎 JOJO的奇妙冒险 第一赛段", "thu", "202603/712cede8", "2026/11/20", (
        _ReleaseSample("370", "LoliHouse", "[悠哈璃羽字幕社&LoliHouse] JOJO的奇妙冒险 飙马野郎 - 09 [WebRip 1080p HEVC-10bit AAC][简繁日内封字幕]",
                       "576.91 MB", "2026-11-20 23:33", "83db664a97bf50e5fa5c78f6fda8847be4bc080a"),
    )),
    "681": _ShowSample("哆啦A梦", "fri", "200504/1df90634", "2026/10/31", (
        _ReleaseSample("124", "夜莺工作室", "[夜莺家族&YYQ字幕组]New Doraemon 哆啦A梦新番[937][2026.10.10][AVC][1080P][GB_JP]",
                       "543.3MB", "2026-10-31 13:46", "cf326424aa2e4cc87df04ea517aa895d309cf1f3"),
    )),
    "3015": _ShowSample("宝可梦 地平线", "fri", "202304/1d84a9bf", "2026/11/20", (
        _ReleaseSample("615", "Kirara Fantasia", "[黒ネズミたち] 宝可梦 地平线 / Pokemon (2023) - 158 (ABEMA 1920x1080 AVC AAC MKV)",
                       "736.1 MB", "2026-11-20 18:31", "325101be8f6e2ce99d7f2045c18096c246734d90"),
    )),
    "3964": _ShowSample("轻松熊", "sat", "202604/257a9ec8", "2026/11/21", (
        _ReleaseSample("615", "Kirara Fantasia", "[黒ネズミたち] 拉拉熊 / Rilakkuma - 33 (ABEMA 1920x1080 AVC AAC MKV)",
                       "44.8 MB", "2026-11-21 11:11", "e88a1792424209e2e1e76a42e0a5d2f497495276"),
        _ReleaseSample("1256", "Nix-Raws", "[Nix-Raws] 拉拉熊 S01E33 [CR WEB-DL 1080p AVC AAC][简繁内封]",
                       "58.9 MB", "2026-11-21 10:03", "d1461eaa3320b97bed38066aabe7f682ca4a75d1"),
    )),
    "227": _ShowSample("名侦探柯南", "sun", "201310/91d95f43", "2026/11/17", (
        _ReleaseSample("161", "银色子弹字幕组", "[银色子弹字幕组][名侦探柯南][第1220集 女生聚会神秘事件5（前篇）][WEBRIP][简繁日多语MKV][PGS][1080P]",
                       "423.9MB", "2026-11-15 02:12", "d6fde5875e393c5a430d46a2cd526d7b46d1276e"),
    )),
    "4122": _ShowSample("机动战士高达 闪光的哈萨维 喀耳刻的魔女", "movie", "202610/7bd49331", "2026/09/22", (
        _ReleaseSample("370", "LoliHouse", "[LoliHouse] 机动战士高达 闪光的哈萨维 喀耳刻的魔女 [WebRip 1080p HEVC-10bit AAC][简繁日内封字幕]",
                       "2.4GB", "2026-09-22 17:35", "780b379c63514447b73d27f3ec05d1f7ebd56f0f"),
    )),
    "4121": _ShowSample("怪兽8号 鸣海的平日", "ova", "202610/4cbdea0e", "2026/09/27", (
        _ReleaseSample("370", "LoliHouse", "[LoliHouse] 怪兽8号 鸣海的平日 [01-04 合集][WebRip 1080p HEVC-10bit AAC][简繁内封字幕][Fin]",
                       "268.1MB", "2026-09-27 13:51", "409486487caa006f7afae7a3a432f7fb99b1f7a4"),
    )),
}
