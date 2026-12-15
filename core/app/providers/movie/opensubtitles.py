"""OpenSubtitles 官方 API v1 与网页端状态声明（无 Key 时默认标记 blocked 并引导至 v3）。"""

import os
import re
from urllib.parse import quote

import httpx
from bs4 import BeautifulSoup

from app import __version__
from app.core.models import AppSettings, ProviderHealth, SubtitleItem
from app.providers.base import SubtitleProvider, build_http_client
from app.providers.movie.subhd import (
    _filter_subtitles,
    _imdb_number,
    _match_score,
    _parse_subtitle_rows,
    _requires_verification,
    _subtitle_format,
    _subtitle_language,
    make_subtitle_item,
)
from app.providers.runtime import build_health

_SITE = "https://www.opensubtitles.org"
_API = "https://api.opensubtitles.com/api/v1/subtitles"
_SUBTITLE_PATH = re.compile(r"^/en/subtitles/(\d+)(?:/|$)")
_BLOCKED_MSG = (
    "OpenSubtitles 网页版启用 Anubis 人机验证（HTTP 401），未配置 API Key 时已熔断。"
    "请使用 OpenSubtitles v3 公开源或配置 OPENSUBTITLES_API_KEY"
)


class OpenSubtitlesProvider(SubtitleProvider):
    """保留 OpenSubtitles v1 API Key 模式；无 Key 时不再触发 401 网页爬取。"""

    name = "opensubtitles"
    display_name = "OpenSubtitles"

    async def search(
        self, query: str, imdb_id: str | None, lang: str | None, settings: AppSettings
    ) -> tuple[list[SubtitleItem], ProviderHealth]:
        """有官方 Key 时调用 REST v1 API，无 Key 时直接返回 blocked 引导至 v3。"""
        api_key = os.environ.get("OPENSUBTITLES_API_KEY", "").strip()
        if not api_key:
            return [], build_health(
                ok=False,
                count=0,
                status="blocked",
                error_code="ANTI_BOT_BLOCKED",
                message=_BLOCKED_MSG,
            )

        imdb = _imdb_number(imdb_id)
        try:
            async with build_http_client(settings, timeout=6.0) as client:
                response = await client.get(
                    _API,
                    params={"imdb_id": imdb} if imdb else {"query": query},
                    headers={
                        "Api-Key": api_key,
                        "Accept": "application/json",
                        "User-Agent": f"EveryDownloader v{__version__}",
                    },
                    follow_redirects=False,
                )
                response.raise_for_status()
                items = self._parse_api(response.json(), query, imdb)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403):
                return [], build_health(
                    ok=False,
                    status="auth_required",
                    error_code=f"HTTP_{exc.response.status_code}",
                    message="OpenSubtitles API Key 无效或权限不足，请检查配置",
                )
            return [], build_health(ok=False, status="offline", message="无法读取 OpenSubtitles API，请稍后重试")
        except (httpx.HTTPError, ValueError):
            return [], build_health(ok=False, status="offline", message="无法读取 OpenSubtitles，请检查网络或代理设置")
        items = _filter_subtitles(items, lang)
        return items, build_health(ok=True, count=len(items), status="healthy")

    async def probe(self, settings: AppSettings) -> tuple[list[SubtitleItem], ProviderHealth]:
        """探测官方 API Key 或网页端反爬状态。"""
        if os.environ.get("OPENSUBTITLES_API_KEY", "").strip():
            return await self.search("Dune: Part Two", "tt15239678", None, settings)
        try:
            async with build_http_client(settings, timeout=6.0) as client:
                response = await client.get(f"{_SITE}/en/search/sublanguageid-all/imdbid-15239678")
                soup = BeautifulSoup(response.text, "html.parser")
                if response.status_code in (401, 403) or _requires_verification(response, soup):
                    return [], build_health(
                        ok=False, status="blocked", error_code="ANTI_BOT_BLOCKED", message=_BLOCKED_MSG,
                    )
                response.raise_for_status()
                items = _parse_subtitle_rows(soup, str(response.url), self.name, _SUBTITLE_PATH, "Dune", "15239678", "15239678")
                return items, build_health(ok=True, count=len(items), status="healthy")
        except (httpx.HTTPError, ValueError):
            return [], build_health(ok=False, status="blocked", error_code="ANTI_BOT_BLOCKED", message=_BLOCKED_MSG)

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
            items.append(make_subtitle_item(
                id=f"{self.name}-{row['id']}",
                provider=self.name,
                title=title,
                language=_subtitle_language(str(attributes.get("language") or "")),
                format=_subtitle_format(f"{filename} {title}"),
                match_score=_match_score(query, str(feature.get("title") or title), imdb, item_imdb or imdb),
                direct_download=False,
                external_url=str(attributes.get("url") or "") or None,
            ))
        return items

    search_subtitles = search
