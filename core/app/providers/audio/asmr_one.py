"""Kikoeru 作品搜索、文件树与 YouTube ASMR 快捷入口。"""

import re
from collections import defaultdict
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

import httpx

from app.config import sanitize_filename
from app.core.models import (
    AppSettings, AsmrFileItem, AsmrNodeKind, AsmrTrackGroup, AsmrWorkDetail,
    AudioSubtype, EngineType, MediaCategory, MediaItem, MediaMetadata, ProviderHealth, format_bytes,
)
from app.providers.base import AsmrProvider, BaseProvider, build_http_client
from . import duration_text, failure_message, http_url, item_id

MIRRORS = ("https://api.asmr-200.com/api", "https://api.asmr.one/api")
_COVER_THEMES = ("plum", "slate", "sage", "stone", "sand")
SAMPLE_WORK = {"id": 1184290, "title": "雨夜咖啡馆（离线示例）", "circle": {"name": "白露音声社"},
               "vas": [{"name": "花泽"}], "duration": 8070, "has_subtitle": True}
LABELS = {
    AsmrNodeKind.WAV: "WAV 原盘", AsmrNodeKind.FLAC: "FLAC 无损音频",
    AsmrNodeKind.MP3: "MP3 音频", AsmrNodeKind.LRC: "同步字幕",
    AsmrNodeKind.IMG: "封面与插图", AsmrNodeKind.OTHER: "其他文件",
}


def work_code(value: str) -> tuple[str, str]:
    """保留 RJ 编号的显示位数，另取无前导零的 API 参数。"""
    match = re.fullmatch(r"(?:RJ)?([0-9]{1,12})", value.strip(), re.I)
    if not match:
        raise ValueError("作品编号格式无效")
    digits = match[1]
    number = str(int(digits))
    width = 8 if len(number) > 6 else 6
    return "RJ" + digits.zfill(width), number


def work_item(work: dict, base: str = MIRRORS[0]) -> MediaItem:
    """将 Kikoeru 作品与演职信息映射为音声卡片。"""
    code, number = work_code(str(work.get("source_id") or work["id"]))
    cover = None
    for field in ("mainCoverUrl", "samCoverUrl", "thumbnailCoverUrl"):
        raw = work.get(field)
        if not isinstance(raw, str):
            continue
        try:
            cover = http_url(base + "/", raw.strip())
        except ValueError:
            continue
        if cover:
            break
    work_id = str(work.get("id", ""))
    if not cover and re.fullmatch(r"[0-9]{1,12}", work_id) and int(work_id) > 0:
        cover = f"{base}/cover/{int(work_id)}.jpg?type=main"
    if cover and cover[:7].lower() == "http://":
        cover = "https://" + cover[7:]
    theme_seed = item_id("asmr_one", work_id or number)
    circle = work.get("circle") or {}
    circle_name = circle.get("name") if isinstance(circle, dict) else circle
    meta = MediaMetadata(
        rj_code=code, circle=circle_name or work.get("name"),
        cv_list=[actor["name"] for actor in work.get("vas") or [] if actor.get("name")],
        duration_text=duration_text(work.get("duration")), has_lrc=bool(work.get("has_subtitle")),
    )
    return MediaItem(
        id=f"asmr_one-{code}", provider="asmr_one", category=MediaCategory.AUDIO, subtype=AudioSubtype.ASMR,
        title=work["title"], subtitle=meta.circle or "", preferred_engine=EngineType.HTTP_TREE,
        metadata=meta, cover_url=cover,
        cover_theme=_COVER_THEMES[int(theme_seed[-8:], 16) % len(_COVER_THEMES)], cover_word=code,
        quality_tags=["LRC"] if meta.has_lrc else [],
        download_payload={"work_id": code},
    )


def track_groups(nodes: list, base: str) -> list[AsmrTrackGroup]:
    """逐层保留目录，将安全相对路径和可下载文件按后缀分组。"""
    files = defaultdict(list)
    used = set()

    def walk(children, parent):
        """将目录项作为单个 Windows 名称清理，保留树内相对位置。"""
        for node in children:
            if not isinstance(node, dict):
                continue
            name = sanitize_filename(str(node.get("title") or node.get("name") or ""))
            path = parent / name
            if isinstance(node.get("children"), list):
                walk(node["children"], path)
                continue
            url = http_url(base + "/", node.get("mediaDownloadUrl") or node.get("mediaStreamUrl") or node.get("url"))
            if not url:
                continue
            suffix = path.suffix[1:].lower()
            if suffix in {"jpg", "jpeg", "png", "gif", "webp", "bmp", "avif"}:
                kind = AsmrNodeKind.IMG
            elif suffix in {"lrc", "vtt", "srt", "ass"}:
                kind = AsmrNodeKind.LRC
            elif suffix in {"wav", "flac", "mp3"}:
                kind = AsmrNodeKind(suffix)
            else:
                kind = AsmrNodeKind.OTHER
            target = path
            number = 1
            while str(target).casefold() in used:
                number += 1
                target = path.with_name(f"{path.stem} ({number}){path.suffix}")
            used.add(str(target).casefold())
            files[kind].append(AsmrFileItem(path=str(target), url=url, size_bytes=node.get("size"), kind=kind))

    walk(nodes, PurePosixPath())
    groups = []
    for kind, label in LABELS.items():
        group = files[kind]
        if not group:
            continue
        size = sum(f.size_bytes for f in group) if all(f.size_bytes is not None for f in group) else None
        groups.append(AsmrTrackGroup(
            id=f"grp-{kind.value}", kind=kind, label=f"{label}（{len(group)} 个文件）", file_count=len(group),
            size_bytes=size, size_text=format_bytes(size) if size is not None else "",
            default_selected=kind in (AsmrNodeKind.FLAC, AsmrNodeKind.LRC, AsmrNodeKind.IMG), files=group,
        ))
    return groups


async def api_json(client, path: str, expected: type, params=None):
    """依次访问主站和备用 API，保留最终的访问错误。"""
    for index, base in enumerate(MIRRORS):
        try:
            response = await client.get(base + path, params=params)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, expected) or (expected is dict and "error" in data):
                raise ValueError("Kikoeru 返回了无效数据")
            return data, base
        except (ValueError, httpx.HTTPError):
            if index + 1 == len(MIRRORS):
                raise


class YoutubeAsmrProvider(BaseProvider):
    name = "youtube"
    display_name = "YouTube ASMR"
    supported_categories = [MediaCategory.AUDIO]
    preferred_engine = EngineType.YTDLP

    async def search(self, query, filters, page, settings) -> tuple[list[MediaItem], ProviderHealth]:
        """提供 yt-dlp 可直接解析的关键词入口，字幕筛选时省略。"""
        if filters.get("subtype") != AudioSubtype.ASMR or filters.get("has_lrc_only") or page != 1:
            return [], ProviderHealth(ok=True)
        words = f"ASMR {query}".strip()
        item = MediaItem(
            id=item_id(self.name, words), provider=self.name, category=MediaCategory.AUDIO,
            subtype=AudioSubtype.ASMR, title=f"YouTube ASMR · {query or '助眠音声'}",
            subtitle="提取首个搜索结果的音频", preferred_engine=self.preferred_engine,
            download_payload={"url": f"ytsearch1:{words}"},
        )
        return [item], ProviderHealth(ok=True, count=1)


class AsmrOneProvider(BaseProvider, AsmrProvider):
    name = "asmr_one"
    display_name = "asmr.one"
    supported_categories = [MediaCategory.AUDIO]
    preferred_engine = EngineType.HTTP_TREE

    async def search(
        self, query: str, filters: dict[str, Any], page: int, settings: AppSettings
    ) -> tuple[list[MediaItem], ProviderHealth]:
        """按关键词或 RJ 编号检索音声，支持字幕过滤和三种排序。"""
        if filters.get("subtype") != AudioSubtype.ASMR:
            return [], ProviderHealth(ok=True)
        provider = filters.get("provider", self.name)
        shortcuts = []
        if provider in {"all", "youtube"}:
            shortcuts, status = await YoutubeAsmrProvider().search(query, filters, page, settings)
            if provider == "youtube":
                return shortcuts, status
        sort = str(filters.get("sort") or "")
        order = "dl_count"
        if "最新" in sort or sort in ("latest", "new", "create_date"):
            order = "create_date"
        elif "好评" in sort or sort in ("rating", "rate_average_2dp"):
            order = "rate_average_2dp"
        params = {"page": page, "order": order, "sort": "desc", "subtitle": int(bool(filters.get("has_lrc_only")))}
        keyword = query.strip()
        path = "/search/" + quote(keyword, safe="") if keyword else "/works"
        try:
            async with build_http_client(settings, timeout=4) as client:
                data, base = await api_json(client, path, dict, params)
            items = [work_item(work, base) for work in data["works"]]
            if filters.get("has_lrc_only"):
                items = [item for item in items if item.metadata.has_lrc]
            message = None
        except (KeyError, TypeError, ValueError, httpx.HTTPError) as exc:
            items = [work_item(SAMPLE_WORK)] if page == 1 else []
            message = failure_message(exc)
        items.extend(shortcuts)
        return items, ProviderHealth(ok=message is None, count=len(items), message=message)

    async def get_tracks(self, work_id: str, settings: AppSettings) -> AsmrWorkDetail:
        """读取作品详情和文件树，网络不可用时提供可选择的示例分组。"""
        code, number = work_code(work_id)
        try:
            async with build_http_client(settings, timeout=4) as client:
                work, work_base = await api_json(client, f"/work/{number}", dict)
                nodes, tracks_base = await api_json(client, f"/tracks/{number}", list)
            item = work_item({"id": number, **work}, work_base)
            groups = track_groups(nodes, tracks_base)
        except (KeyError, TypeError, ValueError, httpx.HTTPError):
            item = work_item(SAMPLE_WORK)
            nodes = []
            for folder, filename, size in (
                ("WAV", "01 雨声.wav", 68000000), ("FLAC", "01 雨声.flac", 31000000),
                ("MP3", "01 雨声.mp3", 4200000), ("字幕", "01 雨声.lrc", 2030),
                ("插图", "封面.jpg", 370000), ("附录", "说明.txt", 360),
            ):
                nodes.append({"title": folder, "children": [{
                    "title": filename, "size": size, "url": "https://example.invalid/" + quote(filename),
                }]})
            groups = track_groups(nodes, MIRRORS[0])
        return AsmrWorkDetail(
            work_id=code, title=item.title, circle=item.metadata.circle, cv_list=item.metadata.cv_list,
            duration_text=item.metadata.duration_text, cover_url=item.cover_url,
            has_lrc=item.metadata.has_lrc or any(g.kind == AsmrNodeKind.LRC for g in groups), groups=groups,
        )

    async def get_work_tracks(self, work_id: str, settings: AppSettings) -> AsmrWorkDetail:
        """按作品编号获取与路由一致的分组详情。"""
        return await self.get_tracks(work_id, settings)
