"""Bangumi.tv 每日放送日历、v0 条目搜索与 Mikan 联动。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel

from app.core.cache import ApiResponseCache, api_cache_key
from app.core.models import (
    AppSettings,
    BangumiCard,
    BangumiDetailResponse,
    BangumiListResponse,
    BangumiSubgroup,
)
from app.providers.base import build_http_client

_CALENDAR_URL = "https://api.bgm.tv/calendar"
_SEARCH_URL = "https://api.bgm.tv/v0/search/subjects"
_SUBJECT_URL = "https://api.bgm.tv/v0/subjects"
_LOCAL_ZONE = timezone(timedelta(hours=8))
_WEEKDAY_MAP = {
    1: ("mon", "星期一"),
    2: ("tue", "星期二"),
    3: ("wed", "星期三"),
    4: ("thu", "星期四"),
    5: ("fri", "星期五"),
    6: ("sat", "星期六"),
    7: ("sun", "星期日"),
}
_THEMES = ("slate", "sage", "plum", "stone", "sand")


def _https_url(value: Any) -> str | None:
    """将 Bangumi 封面地址规范为 HTTPS。"""
    if not isinstance(value, str):
        return None
    url = value.strip()
    if url.startswith("http://"):
        return "https://" + url[7:]
    return url if url.startswith("https://") else None


def _pick_cover(images: Any) -> str | None:
    """按清晰度优先提取 Bangumi 封面图片。"""
    if not isinstance(images, dict):
        return None
    for key in ("large", "common", "medium", "small", "grid"):
        if cover := _https_url(images.get(key)):
            return cover
    return None


def _weekday_from_date(date_str: str) -> tuple[str, str]:
    """根据开播日期推算放送星期，缺失时回退周一。"""
    try:
        dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
        return _WEEKDAY_MAP[dt.isoweekday()]
    except (ValueError, KeyError):
        return _WEEKDAY_MAP[1]


class _SubjectList(BaseModel):
    """用于缓存 Bangumi v0 搜索条目。"""

    items: list[dict[str, Any]]


class BangumiProvider:
    """Bangumi.tv 番剧日历与多语言条目标题映射服务。"""

    name = "bangumi"
    display_name = "Bangumi.tv"

    def __init__(self, cache: ApiResponseCache[BaseModel] | None = None) -> None:
        """复用全局接口缓存减少重复日历请求。"""
        self._cache = cache if cache is not None else ApiResponseCache[BaseModel]()

    async def get_calendar(self, day: str = "all", settings: AppSettings | None = None) -> BangumiListResponse:
        """读取 Bangumi.tv 每日放送日历，带超时保护与失败降级。"""
        cfg = settings or AppSettings()
        key = api_cache_key(cfg, "calendar")
        cached = self._cache.get("bangumi-tv-calendar", key)
        if isinstance(cached, BangumiListResponse):
            return cached.for_day(day)

        today_id = datetime.now(_LOCAL_ZONE).isoweekday()
        try:
            async with asyncio.timeout(8.0), build_http_client(cfg, timeout=8.0) as client:
                response = await client.get(_CALENDAR_URL)
                response.raise_for_status()
                rows = response.json()
            if not isinstance(rows, list):
                raise ValueError("Bangumi 日历返回格式无效")
        except (httpx.HTTPError, ValueError, TimeoutError) as exc:
            return BangumiListResponse(
                source="bangumi",
                items=[],
                total=0,
                is_fallback=True,
                message=f"无法读取 Bangumi.tv 放送日历：{exc}",
            )

        cards: list[BangumiCard] = []
        for group in rows:
            if not isinstance(group, dict):
                continue
            weekday_obj = group.get("weekday") or {}
            wid = weekday_obj.get("id")
            if wid not in _WEEKDAY_MAP:
                continue
            day_code, day_label = _WEEKDAY_MAP[wid]
            for item in group.get("items") or []:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                subject_id = str(item["id"])
                title = str(item.get("name_cn") or item.get("name") or "").strip()
                if not title:
                    continue
                score = (item.get("rating") or {}).get("score")
                air_date = str(item.get("air_date") or "").strip()
                update_text = f"评分 {float(score):.1f}" if isinstance(score, (int, float)) and score > 0 else air_date
                cards.append(
                    BangumiCard(
                        bangumi_id=subject_id,
                        title=title,
                        cover_url=_pick_cover(item.get("images")),
                        day_of_week=day_code,  # type: ignore[arg-type]
                        day_label=day_label,
                        update_text=update_text,
                        updated_today=(wid == today_id),
                        rss_url=f"https://mikanani.me/RSS/Search?searchstr={quote(title, safe='')}",
                        cover_theme=_THEMES[int(subject_id) % len(_THEMES)],
                    )
                )

        wall = BangumiListResponse(source="bangumi", items=cards, total=len(cards), is_fallback=False)
        self._cache.set("bangumi-tv-calendar", key, wall, ttl_seconds=600)
        return wall.for_day(day)

    async def search_subjects(
        self, query: str, settings: AppSettings | None = None, *, limit: int = 20
    ) -> list[dict[str, Any]]:
        """通过 Bangumi.tv v0 搜索接口查询动画条目元数据。"""
        keyword = query.strip()
        if not keyword:
            return []
        cfg = settings or AppSettings()
        key = api_cache_key(cfg, "v0-search", keyword, limit)
        cached = self._cache.get("bangumi-tv-search", key)
        if isinstance(cached, _SubjectList):
            return cached.items

        payload = {"keyword": keyword, "filter": {"type": [2]}, "sort": "match"}
        async with asyncio.timeout(8.0), build_http_client(cfg, timeout=8.0) as client:
            response = await client.post(_SEARCH_URL, params={"limit": limit, "offset": 0}, json=payload)
            response.raise_for_status()
            data = response.json()
        rows = data.get("data") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise ValueError("Bangumi v0 搜索响应无效")

        subjects: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            name = str(row.get("name") or "").strip()
            name_cn = str(row.get("name_cn") or "").strip()
            title = name_cn or name
            if not title:
                continue
            rating = row.get("rating") if isinstance(row.get("rating"), dict) else {}
            subjects.append(
                {
                    "id": str(row["id"]),
                    "title": title,
                    "original_title": name or title,
                    "name_cn": name_cn or None,
                    "date": str(row.get("date") or ""),
                    "score": rating.get("score"),
                    "cover_url": _pick_cover(row.get("images")),
                    "summary": str(row.get("summary") or "").strip(),
                    "tags": [t.get("name") for t in row.get("tags") or [] if isinstance(t, dict) and t.get("name")][:6],
                }
            )
        self._cache.set("bangumi-tv-search", key, _SubjectList(items=subjects), ttl_seconds=600)
        return subjects

    async def list_bangumi(
        self, day: str = "all", query: str = "", settings: AppSettings | None = None
    ) -> BangumiListResponse:
        """统一入口：空关键词读取放送日历，有关键词调用 v0 条目搜索。"""
        keyword = query.strip()
        if not keyword:
            return await self.get_calendar(day, settings)
        cfg = settings or AppSettings()
        try:
            subjects = await self.search_subjects(keyword, cfg)
        except (httpx.HTTPError, ValueError, TimeoutError) as exc:
            return BangumiListResponse(
                source="bangumi",
                items=[],
                total=0,
                is_fallback=True,
                message=f"无法搜索 Bangumi.tv 条目：{exc}",
            )
        cards: list[BangumiCard] = []
        for sub in subjects:
            day_code, day_label = _weekday_from_date(sub.get("date") or "")
            score = sub.get("score")
            update_text = f"评分 {float(score):.1f}" if isinstance(score, (int, float)) and score > 0 else sub.get("date", "")
            cards.append(
                BangumiCard(
                    bangumi_id=sub["id"],
                    title=sub["title"],
                    cover_url=sub.get("cover_url"),
                    day_of_week=day_code,  # type: ignore[arg-type]
                    day_label=day_label,
                    update_text=update_text,
                    updated_today=False,
                    rss_url=f"https://mikanani.me/RSS/Search?searchstr={quote(sub['title'], safe='')}",
                    cover_theme=_THEMES[int(sub["id"]) % len(_THEMES)],
                )
            )
        return BangumiListResponse(source="bangumi", items=cards, total=len(cards), is_fallback=False).for_day(day)

    async def get_bangumi_detail(
        self,
        subject_id: str,
        settings: AppSettings | None = None,
        *,
        mikan_provider: Any = None,
    ) -> BangumiDetailResponse:
        """读取 Bangumi.tv 条目详情并联动 Mikan 搜索种子与字幕组订阅。"""
        cfg = settings or AppSettings()
        title = f"番剧 {subject_id}"
        cover_url: str | None = None
        day_code, day_label = "all", ""
        message: str | None = None
        is_fallback = False

        try:
            async with asyncio.timeout(8.0), build_http_client(cfg, timeout=8.0) as client:
                resp = await client.get(f"{_SUBJECT_URL}/{quote(subject_id, safe='')}")
                resp.raise_for_status()
                doc = resp.json()
            if isinstance(doc, dict):
                title = str(doc.get("name_cn") or doc.get("name") or title).strip()
                cover_url = _pick_cover(doc.get("images"))
                if date := str(doc.get("date") or "").strip():
                    day_code, day_label = _weekday_from_date(date)
        except (httpx.HTTPError, ValueError, TimeoutError) as exc:
            is_fallback = True
            message = f"Bangumi.tv 条目详情读取失败：{exc}"

        rss_url = f"https://mikanani.me/RSS/Search?searchstr={quote(title, safe='')}"
        torrents = []
        subgroups: list[BangumiSubgroup] = []
        if mikan_provider is not None and not is_fallback:
            try:
                found, health = await mikan_provider.search(title, {}, 1, cfg)
                if health.ok:
                    torrents = found
                    seen_groups: dict[str, BangumiSubgroup] = {}
                    for item in found:
                        sg = item.metadata.subgroup or "其他字幕组"
                        if sg not in seen_groups:
                            seen_groups[sg] = BangumiSubgroup(
                                id=str(len(seen_groups) + 1),
                                name=sg,
                                rss_url=f"https://mikanani.me/RSS/Search?searchstr={quote(f'{title} {sg}', safe='')}",
                                count=0,
                            )
                        seen_groups[sg].count += 1
                    subgroups = list(seen_groups.values())
            except Exception:
                pass

        return BangumiDetailResponse(
            bangumi_id=subject_id,
            source="bangumi",
            title=title,
            cover_url=cover_url,
            day_of_week=day_code,
            day_label=day_label,
            rss_url=rss_url,
            subgroups=subgroups,
            torrents=torrents,
            is_fallback=is_fallback,
            message=message,
        )
