"""SubHD 字幕搜索及字幕网页的共享解析规则。"""

import re
from difflib import SequenceMatcher
from urllib.parse import quote, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup, Tag

from app.core.models import AppSettings, ProviderHealth, SubtitleItem
from app.providers.base import SubtitleProvider, build_http_client
from app.providers.movie.tmdb import _title_key

_SITE = "https://subhd.tv"
_SUBTITLE_PATH = re.compile(r"^/a/([\w-]+)/?$")
_FORMAT = re.compile(r"(?<![a-z0-9])(ASS|SSA|SRT|SUP|VTT|SUB)(?![a-z0-9])", re.I)
_FILE_SUFFIX = re.compile(r"\.(?:ass|ssa|srt|sup|vtt|sub|zip|rar|7z)$", re.I)
_SUBTITLE_FIELDS = frozenset(SubtitleItem.model_fields)


def make_subtitle_item(
    *,
    id: str,
    provider: str,
    title: str,
    language: str,
    format: str,
    match_score: int,
    download_url: str | None = None,
    direct_download: bool = True,
    external_url: str | None = None,
    requires_manual_verify: bool = False,
) -> SubtitleItem:
    """构造兼容基线与扩展契约的 SubtitleItem。"""
    payload: dict[str, object] = {
        "id": id,
        "provider": provider,
        "title": title,
        "language": language,
        "format": format,
        "match_score": match_score,
        "download_url": download_url,
        "requires_manual_verify": requires_manual_verify,
    }
    if "direct_download" in _SUBTITLE_FIELDS:
        payload["direct_download"] = direct_download
    if "external_url" in _SUBTITLE_FIELDS:
        payload["external_url"] = external_url
    return SubtitleItem(**payload)  # type: ignore[arg-type]


_VERIFY = re.compile(
    r"验证码|驗證碼|人机[校验验证]{2}|人機[校驗驗證]{2}|真人验证|安全验证|"
    r"captcha|verify (?:that )?you are (?:a )?human|just a moment|checking your browser|attention required.*cloudflare",
    re.I,
)


def _requires_verification(response: httpx.Response, soup: BeautifulSoup) -> bool:
    """识别验证页并保留站点的正常访问限制。"""
    if response.headers.get("cf-mitigated") == "challenge":
        return True
    if soup.select_one("#challenge-form, #captcha, .g-recaptcha, .h-captcha, .cf-turnstile, input[name*='captcha']"):
        return True
    if any(_VERIFY.search(tag.get_text(" ", strip=True)) for tag in soup.select("title, h1, h2")):
        return True
    text = soup.get_text(" ", strip=True)
    return (len(text) <= 350 or response.is_error) and _VERIFY.search(text) is not None


def _imdb_number(value: object) -> str:
    """把 IMDb 编号和 API 的数字形式统一用于比较。"""
    match = re.fullmatch(r"(?:tt)?(\d+)", str(value or "").strip(), re.I)
    return match[1].lstrip("0") if match else ""


def _match_score(query: str, title: str, imdb_id: str | None, item_imdb: str = "") -> int:
    """优先比较 IMDb 编号，再按片名和发行名的相似度评分。"""
    imdb = _imdb_number(imdb_id)
    candidate = _imdb_number(item_imdb)
    if imdb and candidate:
        return 100 if imdb == candidate else 0
    needle, release = _title_key(query), _title_key(title)
    if not needle or not release:
        return 0
    if needle == release:
        return 98
    if needle in release:
        return 92
    return round(85 * SequenceMatcher(None, needle, release, autojunk=False).ratio())


def _subtitle_language(value: str) -> str:
    """将常见语言标签和站点语言代码转换为界面用语。"""
    lowered = value.strip().casefold()
    if lowered in ("zh", "chi", "zho", "chinese", "中文"):
        return "中文"
    if lowered in ("zh-cn", "zh_cn", "zh-hans", "zh-hans-cn", "chs", "简中"):
        return "简体中文"
    if lowered in ("zh-tw", "zh_tw", "zh-hant", "zh-hant-tw", "cht", "繁中", "zht"):
        return "繁体中文"
    if lowered == "zh_en":
        return "中英双语"
    simplified = re.search(r"简体|簡體|简中|簡中|简英|簡英|\b(?:chs|zh-cn|zh-hans)\b", lowered)
    traditional = re.search(r"繁体|繁體|繁中|繁英|\b(?:cht|zht|zh-tw|zh-hant)\b", lowered)
    english = re.search(r"英[语語文]|[中简簡繁]英|\b(?:en|eng|english)\b", lowered)
    chinese = simplified or traditional or re.search(r"中文|中字|中英|简繁|簡繁|\b(?:chi|zho|chinese)\b", lowered)
    if english and chinese:
        if (simplified and traditional) or re.search(r"[简簡]繁英", lowered):
            return "简繁英"
        if simplified:
            return "简英双语"
        if traditional:
            return "繁英双语"
        return "中英双语"
    if (simplified and traditional) or re.search(r"简繁|簡繁", lowered):
        return "简繁双语"
    if simplified:
        return "简体中文"
    if traditional:
        return "繁体中文"
    if chinese:
        return "中文"
    if english:
        return "英语"
    if re.search(r"日[语語文]|\b(?:ja|jpn|japanese)\b", lowered):
        return "日语"
    if re.search(r"[韩韓][语語文]|\b(?:ko|kor|korean)\b", lowered):
        return "韩语"
    return "未知语言"


def _subtitle_format(value: str) -> str:
    """读取字幕格式，未公布格式时保留未知状态。"""
    match = _FORMAT.search(value)
    return match[1].upper() if match else "未知"


def _filter_subtitles(items: list[SubtitleItem], lang: str | None) -> list[SubtitleItem]:
    """应用语言条件，再按用户偏好和匹配分排序。"""
    preference = (lang or "").strip().casefold()
    aliases = {
        "zh": {"中文", "简体中文", "繁体中文", "简繁双语", "中英双语", "简英双语", "繁英双语", "简繁英"},
        "zh_en": {"中英双语", "简英双语", "繁英双语", "简繁英"},
        "zh-cn": {"简体中文"}, "zh-tw": {"繁体中文"},
        "简英双语": {"简英双语", "简繁英"}, "繁英双语": {"繁英双语", "简繁英"},
        "仅简体中文": {"简体中文"},
    }
    if preference in ("简英双语优先", "简英双语優先"):
        return sorted(items, key=lambda item: (item.language in ("简英双语", "简繁英"), item.match_score), reverse=True)
    if preference not in ("", "all", "不限", "不限语言"):
        accepted = aliases.get(preference, {_subtitle_language(preference)})
        items = [item for item in items if item.language in accepted or item.language.casefold() == preference]
    return sorted(items, key=lambda item: item.match_score, reverse=True)


def _page_url(base_url: str, href: str) -> str | None:
    """解析一个与字幕源同源的公开页面地址。"""
    url = urljoin(base_url, href)
    target, base = urlsplit(url), urlsplit(base_url)
    return url if target.scheme == base.scheme and target.netloc == base.netloc else None


def _download_url(row: Tag, base_url: str) -> str | None:
    """提取页面公开的文件链接，保留需要由站点处理的下载流程。"""
    for link in row.select("a[href]"):
        href = str(link["href"])
        path = urlsplit(href).path
        if link.has_attr("download") or _FILE_SUFFIX.search(path):
            return _page_url(base_url, href)
    return None


def _parse_subtitle_rows(
    soup: BeautifulSoup,
    base_url: str,
    provider: str,
    subtitle_path: re.Pattern[str],
    query: str,
    imdb_id: str | None,
    matched_imdb: str = "",
) -> list[SubtitleItem]:
    """读取公开结果页的字幕条目，按站内编号合并重复入口。"""
    links: dict[str, tuple[Tag, str]] = {}
    for link in soup.select("a[href]"):
        href = str(link["href"])
        match = subtitle_path.match(urlsplit(href).path)
        title = link.get_text(" ", strip=True) or str(link.get("title") or "").strip()
        if match and title and _page_url(base_url, href):
            previous = links.get(match[1])
            if previous is None or len(title) > len(previous[1]):
                links[match[1]] = (link, title)

    items = []
    for identifier, (link, title) in links.items():
        row = link
        for parent in link.parents:
            if parent.name in ("main", "section", "body", "html", "[document]"):
                break
            siblings = (
                subtitle_path.match(urlsplit(str(anchor["href"])).path)
                for anchor in parent.select("a[href]")
            )
            if any(match and match[1] != identifier for match in siblings):
                break
            row = parent
            if parent.name in ("tr", "li"):
                break

        badges = " ".join(
            str(tag.get(attr) or "")
            for tag in row.select("[alt], [title], [data-language], [data-format]")
            for attr in ("alt", "title", "data-language", "data-format")
        )
        flags = " ".join(str(flag["src"]).casefold() for flag in row.select(".lang img[src]"))
        flag_labels = " ".join(
            label for flag, label in (("china", "简体"), ("hongkong", "繁体")) if flag in flags
        )
        label = f"{row.get_text(' ', strip=True).replace(title, '', 1)} {badges} {flag_labels}"
        language = _subtitle_language(str(row.get("data-language") or link.get("data-language") or label))
        if language == "未知语言":
            language = _subtitle_language(title)
        fmt = _subtitle_format(str(row.get("data-format") or link.get("data-format") or title))
        if fmt == "未知":
            fmt = _subtitle_format(label)
        imdb_link = row.select_one("a[href*='imdb.com/title/tt'], a[href*='/imdbid-']")
        imdb = re.search(r"(?:tt|imdbid-)(\d+)", str(imdb_link["href"])) if imdb_link else None
        item_imdb = str(row.get("data-imdb-id") or link.get("data-imdb-id") or (imdb[1] if imdb else matched_imdb))
        score = _match_score(query, title, imdb_id, item_imdb)
        if _imdb_number(imdb_id) and _imdb_number(item_imdb) and score == 0:
            continue
        external_url = _page_url(base_url, str(link["href"]))
        dl_url = _download_url(row, base_url)
        items.append(make_subtitle_item(
            id=f"{provider}-{identifier}", provider=provider, title=title, language=language, format=fmt,
            match_score=score, download_url=dl_url,
            direct_download=False if provider == "subhd" else bool(dl_url),
            external_url=external_url,
        ))
    return items


def _verify_result(
    provider: str, display_name: str, message: str | None = None
) -> tuple[list[SubtitleItem], ProviderHealth]:
    """返回人工验证入口的状态条目，供聚合器决定是否降级。"""
    item = SubtitleItem(
        id=f"{provider}-manual-verify", provider=provider, title=f"{display_name} 需要人工验证",
        language="未知语言", format="未知", match_score=0, requires_manual_verify=True,
    )
    return [item], ProviderHealth(
        ok=False, count=0, message=message or f"{display_name} 要求人机验证，请在浏览器中完成验证后重试",
    )


class SubHdProvider(SubtitleProvider):
    """读取 SubHD 的公开搜索结果。"""

    name = "subhd"
    display_name = "SubHD"

    async def search(
        self, query: str, imdb_id: str | None, lang: str | None, settings: AppSettings
    ) -> tuple[list[SubtitleItem], ProviderHealth]:
        """搜索 SubHD 字幕，遇到验证页时停止该来源的请求。"""
        try:
            async with build_http_client(settings) as client:
                cookie = settings.subhd_cookie.strip()
                headers = {"Cookie": cookie} if cookie else {}
                response = await client.get(f"{_SITE}/search/{quote(query.strip(), safe='')}", headers=headers)
                soup = BeautifulSoup(response.text, "html.parser")
                if _requires_verification(response, soup):
                    return _verify_result(
                        self.name, self.display_name,
                        "SubHD 要求人机验证，请在浏览器中完成验证，更新 SubHD Cookie 或切换字幕源",
                    )
                response.raise_for_status()
            items = _parse_subtitle_rows(soup, str(response.url), self.name, _SUBTITLE_PATH, query, imdb_id)
        except (httpx.HTTPError, ValueError):
            return [], ProviderHealth(ok=False, message="无法读取 SubHD，请检查网络、Cookie 或代理设置")
        items = _filter_subtitles(items, lang)
        from app.providers.runtime import build_health
        has_direct = any(item.download_url for item in items)
        return items, build_health(
            ok=True,
            count=len(items),
            status="healthy" if has_direct else "degraded",
            message=None if has_direct or not items else "SubHD 仅提供网页外链，请前往原页下载",
        )

    search_subtitles = search
