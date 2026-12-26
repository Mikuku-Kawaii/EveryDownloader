"""Kikoeru 作品搜索、文件树与 YouTube ASMR 视频搜索。"""

import re
from collections import defaultdict
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

import httpx

from app.config import sanitize_filename
from app.core.models import (
    AppSettings, AsmrFileItem, AsmrNodeKind, AsmrTag, AsmrTrackGroup, AsmrWorkDetail,
    AudioSubtype, EngineType, MediaCategory, MediaItem, MediaMetadata, ProviderHealth, format_bytes,
)
from app.providers.base import AsmrProvider, BaseProvider, build_http_client
from app.providers.anime.nyaa import _published_at
from app.providers.runtime import build_health
from app.providers.streaming.sniffer import YOUTUBE_VIDEO_ID, has_asmr_hint, ytdlp_info
from . import SourceUnavailable, duration_text, failure_message, http_url, item_id

MIRRORS = (
    "https://api.asmr-200.com/api",
    "https://api.asmr.one/api",
    "https://api.asmr-300.com/api",
    "https://api.asmr-100.com/api",
)
_COVER_THEMES = ("plum", "slate", "sage", "stone", "sand")
SAMPLE_WORK = {
    "id": 1184290,
    "title": "雨夜咖啡馆（离线示例）",
    "circle": {"name": "白露音声社"},
    "vas": [{"name": "花泽"}],
    "duration": 8070,
    "has_subtitle": True,
}
LABELS = {
    AsmrNodeKind.WAV: "WAV 原盘",
    AsmrNodeKind.FLAC: "FLAC 无损音频",
    AsmrNodeKind.MP3: "MP3 音频",
    AsmrNodeKind.LRC: "同步字幕",
    AsmrNodeKind.IMG: "封面与插图",
    AsmrNodeKind.OTHER: "其他文件",
}
_ASMR_DETAIL_FIELDS = frozenset(AsmrWorkDetail.model_fields)


def _build_asmr_detail(
    *,
    work_id: str,
    title: str,
    circle: str | None,
    cv_list: list[str],
    duration_text: str | None,
    has_lrc: bool,
    cover_url: str | None,
    groups: list[AsmrTrackGroup],
    is_fallback: bool = False,
    message: str | None = None,
) -> AsmrWorkDetail:
    """构造兼容基线与扩展契约的 AsmrWorkDetail。"""
    payload: dict[str, Any] = {
        "work_id": work_id,
        "title": title,
        "circle": circle,
        "cv_list": cv_list,
        "duration_text": duration_text,
        "has_lrc": has_lrc,
        "cover_url": cover_url,
        "groups": groups,
    }
    if "is_fallback" in _ASMR_DETAIL_FIELDS:
        payload["is_fallback"] = is_fallback
    if "message" in _ASMR_DETAIL_FIELDS:
        payload["message"] = message
    return AsmrWorkDetail(**payload)


def work_code(value: str) -> tuple[str, str]:
    """保留 RJ 编号的显示位数，另取无前导零的 API 参数。"""
    match = re.fullmatch(r"(?:RJ)?([0-9]{1,12})", value.strip(), re.I)
    if not match:
        raise ValueError("作品编号格式无效")
    digits = match[1]
    number = str(int(digits))
    if int(number) <= 0:
        raise ValueError("作品编号必须为正整数")
    width = 8 if len(number) > 6 else 6
    return "RJ" + digits.zfill(width), number


def _work_facets(work: dict) -> dict[str, Any]:
    """只保留站点明确提供的标签、销量和评价，不把未评分当成低分。"""
    facets: dict[str, Any] = {"subtitle_known": isinstance(work.get("has_subtitle"), bool)}
    if isinstance(work.get("tags"), list):
        tags = {}
        for tag in work["tags"]:
            if not isinstance(tag, dict) or not isinstance(tag.get("name"), str):
                continue
            name = tag["name"].strip()
            if not name or len(name) > 100 or _UNSAFE_TERM.search(name):
                continue
            locales = tag.get("i18n")
            chinese = locales.get("zh-cn") if isinstance(locales, dict) else None
            label = chinese.get("name") if isinstance(chinese, dict) else None
            tags[name] = {"name": name, "label": label.strip() if isinstance(label, str) and label.strip() else name}
        facets["work_tags"] = list(tags.values())
    for key, field in (("rate_count", "rating_count"), ("dl_count", "sales")):
        value = work.get(key)
        if type(value) is int and value >= 0:
            facets[field] = value
    rating = work.get("rate_average_2dp")
    if type(rating) in (int, float) and 0 < rating <= 5 and facets.get("rating_count") != 0:
        facets["rating"] = rating
    if isinstance(work.get("release"), str):
        facets["release_date"] = work["release"]
    return facets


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
        **_work_facets(work),
    )
    return MediaItem(
        id=f"asmr_one-{code}", provider="asmr_one", category=MediaCategory.AUDIO, subtype=AudioSubtype.ASMR,
        title=work["title"], subtitle=meta.circle or "", preferred_engine=EngineType.HTTP_TREE,
        published_at=_published_at(str(work.get("create_date") or work.get("release") or "")),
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
    """依次访问主站和备用 API，限定单镜像超时并保留最终错误。"""
    for index, base in enumerate(MIRRORS):
        try:
            response = await client.get(base + path, params=params, timeout=6.0)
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

    def __init__(self, bin_dir: Path | None = None) -> None:
        """使用应用配置的 yt-dlp 引擎目录。"""
        self._bin_dir = bin_dir

    async def search(self, query: str, filters: dict[str, Any], page: int,
                     settings: AppSettings) -> tuple[list[MediaItem], ProviderHealth]:
        """搜索一页 ASMR 候选视频（ytsearch8 + 22s 超时），将每张卡片绑定到固定链接。"""
        if filters.get("subtype") != AudioSubtype.ASMR or filters.get("has_lrc_only") or page != 1:
            return [], build_health(ok=True, count=0, status="healthy")
        words = " ".join(query.split())
        if "asmr" not in words.casefold():
            words = f"ASMR {words}".strip()
        try:
            result = await ytdlp_info(
                f"ytsearch8:{words}",
                settings,
                self._bin_dir,
                flat_playlist=True,
                timeout=22.0,
            )
        except FileNotFoundError:
            return [], build_health(
                ok=False,
                status="auth_required",
                error_code="ENGINE_MISSING",
                message="搜索 YouTube 视频需要 yt-dlp，请在设置的核心引擎池中安装",
            )
        except SourceUnavailable as exc:
            return [], build_health(ok=False, status="offline", message=str(exc))
        except (OSError, TimeoutError, ValueError):
            return [], build_health(
                ok=False,
                status="offline",
                message="无法读取 YouTube 搜索结果，请检查网络、代理和 yt-dlp 版本",
            )

        items = []
        seen = set()
        for entry in result["entries"]:
            if not isinstance(entry, dict) or entry.get("_type") == "playlist" or entry.get("ie_key") not in (None, "Youtube"):
                continue
            video_id, title = entry.get("id"), entry.get("title")
            if not isinstance(video_id, str) or not YOUTUBE_VIDEO_ID.fullmatch(video_id) or video_id in seen:
                continue
            if not isinstance(title, str) or not title.strip() or not has_asmr_hint(entry):
                continue
            if entry.get("availability") == "private" or title.casefold() in {"[private video]", "[deleted video]"}:
                continue
            seen.add(video_id)
            channel = entry.get("channel") or entry.get("uploader")
            duration = duration_text(entry.get("duration"))
            items.append(MediaItem(
                id=item_id(self.name, video_id), provider=self.name, category=MediaCategory.AUDIO,
                subtype=AudioSubtype.ASMR, title=title.strip(),
                subtitle=" · ".join(part for part in (channel, duration) if part) or "YouTube",
                cover_url=f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                preferred_engine=self.preferred_engine, metadata=MediaMetadata(artist=channel, duration_text=duration),
                download_payload={"url": f"https://www.youtube.com/watch?v={video_id}"},
            ))
        return items, build_health(ok=True, count=len(items), status="healthy")


_UNSAFE_TERM = re.compile(r"[$\x00-\x1f\x7f-\x9f]")


def asmr_filter_terms(query: str, tags: list[str], age: str | None) -> tuple[str, ...]:
    """校验组合检索，去重排序后让不同选择顺序共用缓存键。"""
    names = tuple(sorted({tag.strip() for tag in tags}))
    if len(names) > 5 or age not in (None, "general", "adult"):
        raise ValueError("普通标签最多可选 5 个，请检查分级和标签")
    if len(query) > 200 or any(not name or len(name) > 100 for name in names):
        raise ValueError("关键词最多 200 字，标签名需为 1 至 100 字")
    if any(_UNSAFE_TERM.search(value) for value in (query, *tags)):
        raise ValueError("筛选条件不能包含 $ 或控制字符")
    return names


def _parse_tags(rows: list) -> list[AsmrTag]:
    """以检索原名去重，保留中文、日文和英文别名供本地搜索。"""
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        key, name, count = row.get("id"), row.get("name"), row.get("count")
        if type(key) not in (int, str) or not str(key).strip() or type(count) is not int or count < 0:
            continue
        if not isinstance(name, str) or _UNSAFE_TERM.search(name):
            continue
        name = name.strip()
        if not name or len(name) > 100 or name in result or name.casefold() in {"r18", "带字幕"}:
            continue
        translations = row.get("i18n")
        localized = {
            locale: entry["name"].strip()
            for locale, entry in (translations.items() if isinstance(translations, dict) else ())
            if isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"].strip()
        }
        label = localized.get("zh-cn", name)
        result[name] = AsmrTag(
            id=str(key), name=name, label=label, count=count,
            aliases=sorted(set(localized.values()) - {name, label}),
        )
    if rows and not result:
        raise SourceUnavailable("标签目录缺少名称或作品数，请稍后重试")
    return sorted(result.values(), key=lambda tag: (-tag.count, tag.name))


class AsmrOneProvider(BaseProvider, AsmrProvider):
    name = "asmr_one"
    display_name = "asmr.one"
    supported_categories = [MediaCategory.AUDIO]
    preferred_engine = EngineType.HTTP_TREE

    def __init__(self, bin_dir: Path | None = None) -> None:
        """让直接聚合调用与注册表使用同一个 YouTube 来源。"""
        self.youtube = YoutubeAsmrProvider(bin_dir)

    async def list_tags(self, settings: AppSettings) -> list[AsmrTag]:
        """读取公开标签列表，沿用作品检索的备用站点和代理。"""
        async with build_http_client(settings, timeout=5) as client:
            rows, _ = await api_json(client, "/tags/", list)
        return _parse_tags(rows)

    async def search(
        self, query: str, filters: dict[str, Any], page: int, settings: AppSettings
    ) -> tuple[list[MediaItem], ProviderHealth]:
        """按关键词或 RJ 编号检索音声，支持字幕过滤和三种排序。"""
        if filters.get("subtype") != AudioSubtype.ASMR:
            return [], build_health(ok=True, count=0, status="healthy")
        provider = filters.get("provider", self.name)
        videos = []
        youtube_status = ProviderHealth(ok=True)
        tags = filters.get("asmr_tags") or ()
        age = filters.get("asmr_age")
        if provider in {"all", "youtube"} and not (tags or age):
            videos, youtube_status = await self.youtube.search(query, filters, page, settings)
            if provider == "youtube":
                return videos, youtube_status
        sort = str(filters.get("sort") or "")
        order = "dl_count"
        if "最新" in sort or sort in ("latest", "new", "create_date"):
            order = "create_date"
        elif "好评" in sort or sort in ("评分", "rating", "rate_average_2dp"):
            order = "rate_average_2dp"
        params = {"page": page, "order": order, "sort": "desc", "subtitle": int(bool(filters.get("has_lrc_only")))}
        terms = [query.strip(), *(f"$tag:{name}$" for name in tags)]
        if age:
            terms.append(f"$age:{age}$")
        keyword = " ".join(filter(None, terms))
        path = "/search/" + quote(keyword, safe="") if keyword else "/works"
        try:
            async with build_http_client(settings, timeout=5.0) as client:
                data, base = await api_json(client, path, dict, params)
            items = [work_item(work, base) for work in data["works"]]
            if filters.get("has_lrc_only"):
                items = [item for item in items if item.metadata.has_lrc]
            message = None
        except (KeyError, TypeError, ValueError, httpx.HTTPError) as exc:
            sample = work_item(SAMPLE_WORK)
            labels = " ".join((sample.title, sample.metadata.rj_code or "", sample.metadata.circle or "", *sample.metadata.cv_list))
            items = [sample] if not (tags or age) and page == 1 and keyword.casefold() in labels.casefold() else []
            message = failure_message(exc)
        items.extend(videos)
        message = message or youtube_status.message
        return items, build_health(
            ok=message is None,
            count=len(items),
            status="healthy" if message is None else "offline",
            is_fallback=message is not None,
            message=message,
        )

    async def get_tracks(self, work_id: str, settings: AppSettings) -> AsmrWorkDetail:
        """读取作品详情和文件树；上游离线时绝不伪造假下载链接。"""
        code, number = work_code(work_id)
        try:
            async with build_http_client(settings, timeout=6.0) as client:
                work, work_base = await api_json(client, f"/work/{number}", dict)
                nodes, tracks_base = await api_json(client, f"/tracks/{number}", list)
            item = work_item({"id": number, **work}, work_base)
            groups = track_groups(nodes, tracks_base)
            return _build_asmr_detail(
                work_id=code,
                title=item.title,
                circle=item.metadata.circle,
                cv_list=item.metadata.cv_list,
                duration_text=item.metadata.duration_text,
                cover_url=item.cover_url,
                has_lrc=item.metadata.has_lrc or any(g.kind == AsmrNodeKind.LRC for g in groups),
                groups=groups,
                is_fallback=False,
                message=None,
            )
        except (KeyError, TypeError, ValueError, httpx.HTTPError) as exc:
            item = work_item(SAMPLE_WORK)
            return _build_asmr_detail(
                work_id=code,
                title=item.title if code == item.metadata.rj_code else f"作品 {code}（离线）",
                circle=item.metadata.circle if code == item.metadata.rj_code else None,
                cv_list=item.metadata.cv_list if code == item.metadata.rj_code else [],
                duration_text=item.metadata.duration_text if code == item.metadata.rj_code else None,
                cover_url=None,
                has_lrc=False,
                groups=[],
                is_fallback=True,
                message=f"{failure_message(exc)}，当前无法读取真实音轨文件树",
            )

    async def get_work_tracks(self, work_id: str, settings: AppSettings) -> AsmrWorkDetail:
        """按作品编号获取与路由一致的分组详情。"""
        return await self.get_tracks(work_id, settings)
