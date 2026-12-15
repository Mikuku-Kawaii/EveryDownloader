"""Zimuku 公开字幕搜索（站点 WAF 拦截，默认标记 blocked 并引导至替代源）。"""

import re

import httpx
from bs4 import BeautifulSoup

from app.core.models import AppSettings, ProviderHealth, SubtitleItem
from app.providers.base import SubtitleProvider, build_http_client
from app.providers.movie.subhd import (
    _filter_subtitles,
    _match_score,
    _page_url,
    _parse_subtitle_rows,
    _requires_verification,
    _verify_result,
)
from app.providers.runtime import build_health

_SITE = "https://zimuku.org"
_SUBTITLE_PATH = re.compile(r"^/detail/([\w-]+)(?:\.html)?/?$")
_BLOCKED_MSG = "Zimuku 站点防火墙拦截（HTTP 404 WAF），已熔断降级。请改用 迅雷公开字幕、OpenSubtitles v3 或 YIFY Subtitles"


class ZimukuProvider(SubtitleProvider):
    """Zimuku 字幕源；因 WAF 全站拦截默认返回 blocked 状态并引导替代源。"""

    name = "zimuku"
    display_name = "Zimuku"

    async def search(
        self, query: str, imdb_id: str | None, lang: str | None, settings: AppSettings
    ) -> tuple[list[SubtitleItem], ProviderHealth]:
        """默认不向已被 WAF 拦截的 Zimuku 发请求，直接引导至可用替代源。"""
        return [], build_health(
            ok=False,
            count=0,
            status="blocked",
            error_code="ANTI_BOT_BLOCKED",
            message=_BLOCKED_MSG,
        )

    async def probe(self, settings: AppSettings) -> tuple[list[SubtitleItem], ProviderHealth]:
        """手动探测 Zimuku 当前 WAF 拦截状态。"""
        return await self._search_live("Dune", None, None, settings)

    async def _search_live(
        self, query: str, imdb_id: str | None, lang: str | None, settings: AppSettings
    ) -> tuple[list[SubtitleItem], ProviderHealth]:
        """保留单次探测解析逻辑，严禁绕过防火墙。"""
        try:
            async with build_http_client(settings, timeout=6.0) as client:
                response = await client.get(f"{_SITE}/search", params={"q": query})
                soup = BeautifulSoup(response.text, "html.parser")
                if response.status_code == 404 or _requires_verification(response, soup):
                    return [], build_health(
                        ok=False,
                        count=0,
                        status="blocked",
                        error_code="ANTI_BOT_BLOCKED",
                        message=_BLOCKED_MSG,
                    )
                response.raise_for_status()
                base = str(response.url)
                items = _parse_subtitle_rows(soup, base, self.name, _SUBTITLE_PATH, query, imdb_id)
                if not items and (movie_url := self._movie_url(soup, base, query)):
                    response = await client.get(movie_url)
                    soup = BeautifulSoup(response.text, "html.parser")
                    if response.status_code == 404 or _requires_verification(response, soup):
                        return _verify_result(self.name, self.display_name, _BLOCKED_MSG)
                    response.raise_for_status()
                    items = _parse_subtitle_rows(
                        soup, str(response.url), self.name, _SUBTITLE_PATH, query, imdb_id,
                    )
        except (httpx.HTTPError, ValueError):
            return [], build_health(ok=False, status="offline", message="无法读取 Zimuku，请检查网络或代理设置")
        items = _filter_subtitles(items, lang)
        return items, build_health(ok=True, count=len(items), status="healthy")

    search_subtitles = search

    def _movie_url(self, soup: BeautifulSoup, base: str, query: str) -> str | None:
        """当搜索返回影片分组时，选择片名最匹配的公开字幕列表。"""
        links = soup.select(".item .tt a[href^='/subs/']")
        best = max(links, key=lambda link: _match_score(query, link.get_text(" ", strip=True), None), default=None)
        return _page_url(base, str(best["href"])) if best is not None else None
