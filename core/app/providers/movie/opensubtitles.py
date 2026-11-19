"""OpenSubtitles 的公开检索与可选 API 搜索。"""

import os
import re
from urllib.parse import quote

import httpx
from bs4 import BeautifulSoup

from app import __version__
from app.core.models import AppSettings, ProviderHealth, SubtitleItem
from app.providers.base import SubtitleProvider, build_http_client
from app.providers.movie.subhd import (
    _filter_subtitles, _imdb_number, _match_score, _parse_subtitle_rows, _requires_verification,
    _subtitle_format, _subtitle_language, _verify_result,
)

_SITE = "https://www.opensubtitles.org"
_API = "https://api.opensubtitles.com/api/v1/subtitles"
_SUBTITLE_PATH = re.compile(r"^/en/subtitles/(\d+)(?:/|$)")


class OpenSubtitlesProvider(SubtitleProvider):
    """按 IMDb 编号或片名匹配 OpenSubtitles 字幕。"""

    name = "opensubtitles"
    display_name = "OpenSubtitles"

    async def search(
        self, query: str, imdb_id: str | None, lang: str | None, settings: AppSettings
    ) -> tuple[list[SubtitleItem], ProviderHealth]:
        """优先按 IMDb 编号检索，保留字幕源的实际可用状态。"""
        imdb = _imdb_number(imdb_id)
        try:
            async with build_http_client(settings) as client:
                api_key = os.environ.get("OPENSUBTITLES_API_KEY", "").strip()
                if api_key:
                    response = await client.get(
                        _API, params={"imdb_id": imdb} if imdb else {"query": query},
                        headers={"Api-Key": api_key, "Accept": "application/json", "User-Agent": f"EveryDownloader v{__version__}"},
                        follow_redirects=False,
                    )
                    response.raise_for_status()
                    items = self._parse_api(response.json(), query, imdb)
                else:
                    result = await self._search_public(client, query, imdb)
                    if isinstance(result, tuple):
                        return result
                    items = result
        except (httpx.HTTPError, ValueError):
            return [], ProviderHealth(ok=False, message="无法读取 OpenSubtitles，请检查网络或代理设置")
        items = _filter_subtitles(items, lang)
        return items, ProviderHealth(ok=True, count=len(items))

    async def _search_public(
        self, client: httpx.AsyncClient, query: str, imdb: str
    ) -> list[SubtitleItem] | tuple[list[SubtitleItem], ProviderHealth]:
        """读取公开页面，只解析站点直接公开的结果。"""
        if imdb:
            url = f"{_SITE}/en/search/sublanguageid-all/imdbid-{imdb}"
        else:
            url = f"{_SITE}/en/search2/sublanguageid-all/moviename-{quote(query.strip(), safe='')}"
        response = await client.get(url)
        soup = BeautifulSoup(response.text, "html.parser")
        if _requires_verification(response, soup):
            return _verify_result(self.name, self.display_name)
        response.raise_for_status()
        return _parse_subtitle_rows(soup, str(response.url), self.name, _SUBTITLE_PATH, query, imdb, imdb)

    def _parse_api(self, payload: object, query: str, imdb: str) -> list[SubtitleItem]:
        """读取官方 API 发布的文件名、语言及影片信息。"""
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ValueError("响应缺少字幕结果列表")
        items = []
        for row in payload["data"]:
            if not isinstance(row, dict) or not isinstance(row.get("attributes"), dict) or not row.get("id"):
                continue
            attributes = row["attributes"]
            feature = attributes.get("feature_details")
            feature = feature if isinstance(feature, dict) else {}
            item_imdb = _imdb_number(feature.get("imdb_id"))
            if imdb and item_imdb and imdb != item_imdb:
                continue
            files = attributes.get("files")
            filename = next(
                (str(file["file_name"]) for file in files if isinstance(file, dict) and file.get("file_name")), "",
            ) if isinstance(files, list) else ""
            title = str(attributes.get("release") or filename or feature.get("title") or "").strip()
            if not title:
                continue
            items.append(SubtitleItem(
                id=f"{self.name}-{row['id']}", provider=self.name, title=title,
                language=_subtitle_language(str(attributes.get("language") or "")),
                format=_subtitle_format(f"{filename} {title}"),
                match_score=_match_score(query, str(feature.get("title") or title), imdb, item_imdb or imdb),
            ))
        return items

    search_subtitles = search
