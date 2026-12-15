"""迅雷公开字幕 API（Thunder Oracle，国内直连高速中文字幕直链）。"""

from __future__ import annotations

import httpx

from app.core.models import AppSettings, ProviderHealth, SubtitleItem
from app.providers.base import SubtitleProvider, build_http_client
from app.providers.movie.subhd import (
    _filter_subtitles,
    _match_score,
    _subtitle_format,
    _subtitle_language,
    make_subtitle_item,
)
from app.providers.runtime import build_health

_ENDPOINT = "https://api-shoulei-ssl.xunlei.com/oracle/subtitle"


def _map_xunlei_language(languages: object, title: str) -> str:
    """将迅雷接口返回的语言数组与简短标题映射为统一语言标签。"""
    joined = " ".join(str(x) for x in languages) if isinstance(languages, list) else str(languages or "")
    label = _subtitle_language(joined)
    if label != "未知语言":
        return label
    guess = _subtitle_language(title)
    return guess if guess != "未知语言" else "简体中文"


class XunleiSubtitleProvider(SubtitleProvider):
    """通过迅雷公开字幕接口按片名搜索中文字幕直链。"""

    name = "xunlei_sub"
    display_name = "迅雷公开字幕"

    async def search(
        self, query: str, imdb_id: str | None, lang: str | None, settings: AppSettings
    ) -> tuple[list[SubtitleItem], ProviderHealth]:
        """按片名检索迅雷公开字幕，全部条目均为 CDN 直链。"""
        keyword = query.strip()
        if not keyword:
            return [], build_health(ok=True, count=0, status="healthy")

        try:
            async with build_http_client(settings, timeout=6.0) as client:
                response = await client.get(_ENDPOINT, params={"name": keyword})
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError):
            return [], build_health(
                ok=False, status="offline", message="无法读取迅雷公开字幕接口，请检查网络设置",
            )

        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            return [], build_health(ok=True, count=0, status="healthy")

        items: list[SubtitleItem] = []
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            dl_url = str(row.get("url") or "").strip()
            title = str(row.get("name") or row.get("simple_name") or "").strip()
            cid = str(row.get("cid") or row.get("gcid") or dl_url).strip()
            if not dl_url.startswith(("https://", "http://")) or not title or cid in seen:
                continue
            seen.add(cid)
            ext = str(row.get("ext") or "").strip().upper()
            fmt = ext if ext in ("SRT", "ASS", "SSA", "VTT", "SUB") else _subtitle_format(title)
            if fmt == "未知":
                fmt = "SRT"
            lang_label = _map_xunlei_language(row.get("languages"), f"{title} {row.get('simple_name') or ''}")
            base_score = _match_score(keyword, title, None)
            score = max(80, min(99, base_score or 86))
            items.append(make_subtitle_item(
                id=f"xunlei-{cid[:16]}",
                provider=self.name,
                title=title,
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
