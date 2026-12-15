"""OpenSubtitles v3 公开 JSON API（Stremio 端点，免密钥直下）。"""

from __future__ import annotations

import re

import httpx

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

_BASE = "https://opensubtitles-v3.strem.io/subtitles"
_LANG_CODES = {
    "eng": "英语",
    "en": "英语",
    "zho": "简体中文",
    "chi": "中文",
    "chs": "简体中文",
    "zh-cn": "简体中文",
    "zht": "繁体中文",
    "cht": "繁体中文",
    "zh-tw": "繁体中文",
    "jpn": "日语",
    "ja": "日语",
    "kor": "韩语",
    "ko": "韩语",
}


class OpenSubtitlesV3Provider(SubtitleProvider):
    """通过 OpenSubtitles v3 公开 JSON 接口按 IMDb ID 获取直链字幕。"""

    name = "opensubtitles_v3"
    display_name = "OpenSubtitles v3"

    async def search(
        self, query: str, imdb_id: str | None, lang: str | None, settings: AppSettings
    ) -> tuple[list[SubtitleItem], ProviderHealth]:
        """按电影 IMDb 编号或美剧分集编号（tt12345:1:1）获取 UTF-8 直链字幕。"""
        raw_id = (imdb_id or "").strip()
        series_match = re.fullmatch(r"(tt\d+):(\d+):(\d+)", raw_id, re.I)
        if series_match:
            media_type = "series"
            video_id = f"{series_match[1].lower()}:{series_match[2]}:{series_match[3]}"
        else:
            num = _imdb_number(raw_id)
            if not num:
                return [], build_health(ok=True, count=0, status="healthy")
            media_type = "movie"
            video_id = f"tt{num}"

        url = f"{_BASE}/{media_type}/{video_id}.json"
        try:
            async with build_http_client(settings, timeout=6.0) as client:
                response = await client.get(url)
                if response.status_code == 404:
                    return [], build_health(ok=True, count=0, status="healthy")
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError):
            return [], build_health(
                ok=False, status="offline", message="无法读取 OpenSubtitles v3，请检查网络或代理设置",
            )

        rows = payload.get("subtitles") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            return [], build_health(ok=True, count=0, status="healthy")

        items: list[SubtitleItem] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            sub_id = str(row.get("id") or "").strip()
            dl_url = str(row.get("url") or "").strip()
            if not sub_id or not dl_url.startswith(("https://", "http://")) or sub_id in seen:
                continue
            seen.add(sub_id)
            filename = str(row.get("subtitleFileName") or row.get("movieReleaseName") or f"subtitle-{sub_id}.srt").strip()
            raw_lang = str(row.get("lang") or "").strip().casefold()
            lang_label = _LANG_CODES.get(raw_lang) or _subtitle_language(raw_lang)
            if lang_label == "未知语言" and raw_lang:
                lang_label = raw_lang.upper()
            fmt = _subtitle_format(filename)
            if fmt == "未知":
                fmt = "SRT"
            score = 96 if "中" in lang_label else (90 if lang_label == "英语" else 84)
            items.append(make_subtitle_item(
                id=f"osv3-{sub_id}",
                provider=self.name,
                title=filename,
                language=lang_label,
                format=fmt,
                match_score=score,
                download_url=dl_url,
                direct_download=True,
                external_url=None,
            ))

        items = _filter_subtitles(items, lang)[:30]
        return items, build_health(ok=True, count=len(items), status="healthy")

    search_subtitles = search
