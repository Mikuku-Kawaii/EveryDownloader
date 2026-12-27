"""从公开作品页确认资源。只访问固定站点的作品地址，不读取页面脚本或分享口令。"""

import asyncio
import re
from time import monotonic
from urllib.parse import urlsplit

import httpx
from lxml import html

from app.core.games import Game, GameLink
from app.providers.game_catalog import NAMES, SITES, error_text, normalized

PUBLIC_SITES = ("letmoe", "kungal", "moyu")
_PATHS = {"letmoe": "/game/", "kungal": "/galgame/", "moyu": "/galgame/"}
_COUNTS = {
    "letmoe": ('.//button[@id="kun-tab-resources"]', r"资源\s*(\d+)"),
    "moyu": ('.//span[contains(.,"已发布")]', r"已发布\s*(\d+)\s*个游戏补丁"),
}
# 只缓存已核对过的公开元数据。不缓存受限页面、网页正文和临时地址。
_cache: dict[tuple[str, str, str, str], tuple[float, GameLink | None]] = {}


def public_page(source: str, ident: str) -> str:
    return "https://" + urlsplit(SITES[source]).netloc + _PATHS[source] + ident


def resource_summary(source: str, game: Game, url: str, markup: str) -> GameLink | None:
    """编号跨站不一定通用，须核对作品名和站点实际提供的资源标记。"""
    root = html.fromstring(markup or "<html></html>")
    if root.xpath('//form[@id="challenge-form"]') or root.xpath('//title[contains(., "Just a moment")]'):
        raise PermissionError
    canonical = root.xpath('string(//link[@rel="canonical"]/@href)') or root.xpath(
        'string(//meta[@property="og:url"]/@content)')
    if canonical and canonical.rstrip("/") != url:
        return None
    names = {normalized(name) for name in (game.title, game.original) if name}
    headline = root.xpath("string((//h1)[1])")
    if not headline or normalized(headline) not in names:
        return None
    if source == "kungal":
        # 简介中的「全部 N 个链接」是外部资料链接数。只认本体标签和可用的资源页签。
        types = root.xpath('//span[normalize-space(.)="游戏本体"]/parent::*')
        if not types or not root.xpath('//button[@id="kun-tab-resource" and not(@disabled) '
                                       'and not(@aria-disabled="true") and contains(.,"本体资源下载")]'):
            return None
        labels = {s.strip() for s in types[0].xpath('./span/text()')}
        platforms = {"Windows 电脑版": "Windows", "安卓手机版": "Android", "macOS": "macOS", "Linux": "Linux"}
        languages = ("简体中文", "繁体中文", "日语", "英语")
        return GameLink(source=source, label=NAMES[source], kind="本体", url=url,
                        platform=" · ".join(v for k, v in platforms.items() if k in labels),
                        language=" · ".join(lang for lang in languages if lang in labels))
    selector, pattern = _COUNTS[source]
    count = next((int(m[1]) for node in root.xpath(selector)
                  if (m := re.fullmatch(pattern, node.text_content().strip()))), 0)
    if not count:
        return None
    kind = "本体"
    if source == "moyu":
        labels = {x.strip() for x in root.xpath('//text()[contains(., "翻译补丁")]') if len(x) <= 24}
        kind = "汉化补丁" if "人工翻译补丁" in labels else "机翻补丁" if "AI 翻译补丁" in labels else "补丁"
    return GameLink(source=source, label=NAMES[source], kind=kind, count=count, url=url)


async def _public_link(client: httpx.AsyncClient, game: Game, source: str, ident: str) -> GameLink | None:
    key = (source, ident, game.title, game.original)
    cached = _cache.get(key)
    if cached and cached[0] > monotonic():
        return cached[1]
    url = public_page(source, ident)
    async with asyncio.timeout(5):
        response = await client.get(url, follow_redirects=False)
        if response.status_code in (404, 410):
            return None
        response.raise_for_status()
        result = resource_summary(source, game, url, response.text)
    if len(_cache) >= 160:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (monotonic() + 180, result)
    return result


async def match_public_pages(client: httpx.AsyncClient, game: Game, notices: list[str]) -> None:
    """按单部作品查公开页。已有授权资源优先，不重复显示同站入口。"""
    candidates = {}
    for source in PUBLIC_SITES:
        ident = game.refs.get(source) or game.refs.get("nextmoe", "")
        if not re.fullmatch("[0-9]{1,18}", ident):
            continue
        if any(link.source == source and (link.action == "resolve" or link.resource_id) for link in game.links):
            continue
        candidates[source] = ident
    results = await asyncio.gather(*(
        _public_link(client, game, source, ident) for source, ident in candidates.items()
    ), return_exceptions=True)
    for source, result in zip(candidates, results):
        game.links = [link for link in game.links if link.source != source]
        if isinstance(result, Exception):
            if isinstance(result, PermissionError):
                notices.append(NAMES[source] + " · 原站需要验证")
            elif isinstance(result, httpx.HTTPStatusError) and result.response.status_code in (403, 429):
                notices.append(error_text(source, result))
            elif isinstance(result, (TimeoutError, httpx.TimeoutException)):
                notices.append(NAMES[source] + " · 查询超时")
            continue
        if result:
            game.links.append(result)
            game.refs[source] = candidates[source]
