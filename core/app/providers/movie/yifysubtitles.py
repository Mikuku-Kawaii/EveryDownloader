"""YIFY Subtitles 公开字幕搜索（免验证码、按 IMDb 编号精准匹配）。"""

import re
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from app.core.models import AppSettings, ProviderHealth, SubtitleItem
from app.providers.base import SubtitleProvider, build_http_client
from app.providers.movie.subhd import (
    _filter_subtitles,
    _imdb_number,
    _subtitle_format,
    _subtitle_language,
    make_subtitle_item,
)
from app.providers.runtime import build_health

_SITE = "https://yifysubtitles.ch"
_LANG_MAP = {
    "chinese": "简体中文",
    "chinese bg code": "简体中文",
    "chinese traditional": "繁体中文",
    "big 5 code": "繁体中文",
    "english": "英语",
    "japanese": "日语",
    "korean": "韩语",
}


class YifySubtitlesProvider(SubtitleProvider):
    """通过 YIFY Subtitles 公开页面按 IMDb ID 获取高质量多语字幕。"""

    name = "yifysubtitles"
    display_name = "YIFY Subtitles"

    async def search(
        self, query: str, imdb_id: str | None, lang: str | None, settings: AppSettings
    ) -> tuple[list[SubtitleItem], ProviderHealth]:
        """按 IMDb ID 检索字幕，支持中英文过滤和评分排序。"""
        imdb = _imdb_number(imdb_id)
        if not imdb:
            return [], build_health(ok=True, count=0, status="healthy")
        url = f"{_SITE}/movie-imdb/tt{imdb}"
        try:
            async with build_http_client(settings, timeout=10) as client:
                response = await client.get(url)
                if response.status_code == 404:
                    return [], build_health(ok=True, count=0, status="healthy")
                response.raise_for_status()
            soup = BeautifulSoup(response.text, "html.parser")
            items = self._parse_rows(soup)
        except (httpx.HTTPError, ValueError):
            return [], build_health(
                ok=False, status="offline", message="无法读取 YIFY Subtitles，请检查网络或代理设置",
            )
        items = _filter_subtitles(items, lang)
        items.sort(key=lambda it: it.match_score, reverse=True)
        top = items[:25]
        return top, build_health(ok=True, count=len(top), status="healthy")

    def _parse_rows(self, soup: BeautifulSoup) -> list[SubtitleItem]:
        """提取表格中的语言、发行版标题、评分与 ZIP 直链。"""
        items: list[SubtitleItem] = []
        seen: set[str] = set()
        for row in soup.select("table.other-subs tbody tr"):
            lang_node = row.select_one(".sub-lang")
            link = row.select_one("a[href*='/subtitles/']")
            if not lang_node or not link:
                continue
            href = str(link.get("href") or "").strip()
            slug = href.rstrip("/").rsplit("/", 1)[-1]
            if not slug or slug in seen:
                continue
            seen.add(slug)

            raw_lang = lang_node.get_text(" ", strip=True)
            mapped = _LANG_MAP.get(raw_lang.casefold())
            if not mapped:
                guessed = _subtitle_language(raw_lang)
                mapped = guessed if guessed != "未知语言" else (raw_lang or "未知语言")
            lang_label = mapped
            raw_title = link.get_text(" ", strip=True)
            title = re.sub(r"^subtitle\s+", "", raw_title, flags=re.I).strip() or slug

            rating_node = row.select_one(".rating-cell")
            rating = 0
            if rating_node:
                m = re.search(r"-?\d+", rating_node.get_text(strip=True))
                if m:
                    rating = int(m.group(0))
            # 将社区评分映射到 75~99 的匹配度区间，中英文字幕优先靠前
            lang_bonus = 8 if "中" in lang_label else (3 if lang_label == "英语" else 0)
            score = max(72, min(99, 78 + min(rating, 12) + lang_bonus))
            zip_url = urljoin(_SITE + "/", f"subtitle/{slug}.zip")

            items.append(make_subtitle_item(
                id=f"{self.name}-{slug}",
                provider=self.name,
                title=title,
                language=lang_label,
                format=_subtitle_format(title) if "ASS" in title.upper() else "SRT",
                match_score=score,
                download_url=zip_url,
                direct_download=True,
                external_url=urljoin(_SITE + "/", href.lstrip("/")),
            ))
        return items

    search_subtitles = search
