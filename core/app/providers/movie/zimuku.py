"""Zimuku 公开字幕搜索。"""

import re

import httpx
from bs4 import BeautifulSoup

from app.core.models import AppSettings, ProviderHealth, SubtitleItem
from app.providers.base import SubtitleProvider, build_http_client
from app.providers.movie.subhd import (
    _filter_subtitles, _match_score, _page_url, _parse_subtitle_rows, _requires_verification, _verify_result,
)

_SITE = "https://zimuku.org"
_SUBTITLE_PATH = re.compile(r"^/detail/([\w-]+)(?:\.html)?/?$")


class ZimukuProvider(SubtitleProvider):
    """读取 Zimuku 的字幕格式、语言和匹配度。"""

    name = "zimuku"
    display_name = "Zimuku"

    async def search(
        self, query: str, imdb_id: str | None, lang: str | None, settings: AppSettings
    ) -> tuple[list[SubtitleItem], ProviderHealth]:
        """读取片名搜索结果，站点不可用时报告失败状态。"""
        try:
            async with build_http_client(settings) as client:
                response = await client.get(f"{_SITE}/search", params={"q": query})
                soup = BeautifulSoup(response.text, "html.parser")
                if _requires_verification(response, soup):
                    return _verify_result(self.name, self.display_name)
                response.raise_for_status()
                base = str(response.url)
                items = _parse_subtitle_rows(soup, base, self.name, _SUBTITLE_PATH, query, imdb_id)
                if not items and (movie_url := self._movie_url(soup, base, query)):
                    response = await client.get(movie_url)
                    soup = BeautifulSoup(response.text, "html.parser")
                    if _requires_verification(response, soup):
                        return _verify_result(self.name, self.display_name)
                    response.raise_for_status()
                    items = _parse_subtitle_rows(
                        soup, str(response.url), self.name, _SUBTITLE_PATH, query, imdb_id,
                    )
        except (httpx.HTTPError, ValueError):
            return [], ProviderHealth(ok=False, message="无法读取 Zimuku，请检查网络或代理设置")
        items = _filter_subtitles(items, lang)
        return items, ProviderHealth(ok=True, count=len(items))

    search_subtitles = search

    def _movie_url(self, soup: BeautifulSoup, base: str, query: str) -> str | None:
        """当搜索返回影片分组时，选择片名最匹配的公开字幕列表。"""
        links = soup.select(".item .tt a[href^='/subs/']")
        best = max(links, key=lambda link: _match_score(query, link.get_text(" ", strip=True), None), default=None)
        return _page_url(base, str(best["href"])) if best is not None else None
