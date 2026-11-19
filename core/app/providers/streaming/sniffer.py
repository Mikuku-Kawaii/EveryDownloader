"""从剪贴板识别媒体资源，并读取平台原始元数据和轨道。"""

import asyncio
import json
import re
import shutil
from datetime import datetime, timezone
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import httpx

from app.core.models import (
    AppSettings, EngineType, SniffResponse, StreamEpisode, StreamParseRequest,
    StreamParseResult, StreamQualityOption, format_bytes,
)
from app.engines.manager import process_scope
from app.providers.audio import duration_text
from app.providers.base import StreamSniffer as StreamSnifferProtocol, build_http_client

BV = re.compile(r"(?<![a-z0-9])BV([a-z0-9]{10})(?![a-z0-9])", re.I)
RJ = re.compile(r"(?<![a-z0-9])RJ[0-9]+(?![a-z0-9])", re.I)
URL = re.compile(r"""(?:https?://|magnet:\?)[^\s<>"'，。！？【】]+""", re.I)
DOMAINS = {
    "bilibili.com": "bilibili", "b23.tv": "bilibili", "asmr.one": "asmr_one",
    "asmr-200.com": "asmr_one", "youtube.com": "youtube", "youtu.be": "youtube",
    "bandcamp.com": "bandcamp", "twitch.tv": "twitch", "x.com": "x", "twitter.com": "x",
}
PLATFORMS = {"bilibili": "Bilibili", "youtube": "YouTube", "bandcamp": "Bandcamp",
             "twitch": "Twitch", "x": "X", "stream": "流媒体"}


def platform(url: str) -> str | None:
    """按主机名边界匹配平台，避免从查询参数或相似域名误判。"""
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or parts.username is not None or "\\" in parts.netloc:
            return None
        host = (parts.hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    return next((p for d, p in DOMAINS.items() if host == d or host.endswith("." + d)), None)


def recognized(url: str, provider: str, settings: AppSettings) -> SniffResponse:
    """生成与桌面端操作入口一致的识别回执。"""
    code = None
    if provider == "asmr_one":
        match = RJ.search(url)
        code = match[0].upper() if match else None
        kind, action, engine, badge = "asmr", "asmr", EngineType.HTTP_TREE, "asmr.one · 文件树"
    elif provider == "magnet":
        kind, action, engine = "magnet", "download", settings.bt_engine
        badge = "qBittorrent · Magnet" if engine == EngineType.QBIT else "aria2c · Magnet"
    elif provider == "bilibili":
        match = BV.search(urlsplit(url).path)
        code = "BV" + match[1] if match else None
        kind, action, engine, badge = "stream", "bili", EngineType.BBDOWN, "BBDown · B站专精"
    else:
        kind, action, engine, badge = "stream", "ytb", EngineType.YTDLP, f"yt-dlp · {PLATFORMS[provider]}"
    return SniffResponse(
        matched=True, kind=kind, provider=provider, engine=engine, engine_badge=badge,
        action=action, title=f"已识别 {code or badge}", normalized_url=url, code=code,
    )


async def bilibili_info(url: str, settings: AppSettings) -> dict:
    """从 B站公开 view API 读取 UP 主和分 P，并支持短链跳转。"""
    async with build_http_client(settings, timeout=4) as client:
        if urlsplit(url).hostname in ("b23.tv", "www.b23.tv"):
            redirect = await client.get(url, follow_redirects=False)
            url = urljoin(url, redirect.headers.get("location", ""))
            if platform(url) != "bilibili":
                raise ValueError("短链接未指向 B站视频")
        path = urlsplit(url).path
        match = BV.search(path)
        if match:
            params = {"bvid": "BV" + match[1]}
        elif aid := re.search(r"/av([0-9]+)(?:/|$)", path, re.I):
            params = {"aid": aid[1]}
        else:
            raise ValueError("链接缺少视频编号")
        headers = {"Cookie": settings.bilibili_cookie} if settings.bilibili_cookie else {}
        resp = await client.get("https://api.bilibili.com/x/web-interface/view",
                                params=params, headers=headers, follow_redirects=False)
        data = resp.raise_for_status().json()
    if data.get("code", 0) != 0 or not data.get("data"):
        raise ValueError("B站暂未提供视频元数据")
    video = data["data"]
    thumbnail = video.get("pic")
    if isinstance(thumbnail, str) and thumbnail.startswith("http://"):
        thumbnail = "https://" + thumbnail[7:]
    return {
        "title": video["title"], "uploader": (video.get("owner") or {}).get("name"),
        "thumbnail": thumbnail, "duration": video.get("duration"), "timestamp": video.get("pubdate"),
        "entries": [{"id": f"p{p['page']}", "title": p["part"], "duration": p.get("duration")}
                    for p in video.get("pages") or []],
    }


async def ytdlp_info(url: str, settings: AppSettings) -> dict:
    """通过参数列表读取 yt-dlp JSON，超时或取消时回收进程树和管道。"""
    executable = shutil.which("yt-dlp")
    if not executable:
        raise FileNotFoundError("未安装 yt-dlp")
    proxy = settings.proxy_url if settings.proxy_enabled else ""
    args = [
        executable, "--ignore-config", "--dump-single-json", "--no-warnings", "--skip-download",
        "--encoding", "utf-8", "--proxy", proxy, "--", url,
    ]
    async with asyncio.timeout(8), process_scope(args) as process:
        output, _ = await process.communicate()
    if process.returncode:
        raise ValueError("yt-dlp 未能读取此链接")
    data = json.loads(output)
    if not isinstance(data, dict) or not data.get("title"):
        raise ValueError("yt-dlp 返回了无效元数据")
    return data


def quality_options(formats: list) -> list[StreamQualityOption]:
    """展示探测到的音视频轨道；未取得轨道清单时提供四档解析预设。"""
    options = []
    for fmt in formats:
        if not fmt.get("format_id") or fmt.get("has_drm"):
            continue
        height = fmt.get("height")
        audio = fmt.get("vcodec") == "none" and fmt.get("acodec") not in ("none", None)
        if not audio and (not height or fmt.get("vcodec") == "none"):
            continue
        size = fmt.get("filesize") or fmt.get("filesize_approx")
        codecs = [c for c in (fmt.get("vcodec"), fmt.get("acodec")) if c and c != "none"]
        options.append(StreamQualityOption(
            id=str(fmt["format_id"]), label="仅音频" if audio else f"{height}p",
            tag=fmt.get("ext") or "", desc=" · ".join(codecs),
            est_size_bytes=size, est_size_text=format_bytes(size) if size else "", audio_only=audio,
        ))
    if options:
        return list(reversed(options))
    return [StreamQualityOption(id=key, label=label, desc="可用性以下载时返回的轨道为准", audio_only=key == "audio")
            for key, label in (("4k_hdr", "4K HDR"), ("1080p", "1080p"), ("720p", "720p"), ("audio", "仅音频"))]


class StreamSniffer(StreamSnifferProtocol):
    async def sniff(self, text: str, settings: AppSettings) -> SniffResponse:
        """提取分享文本中的媒体链接、磁力链接或独立编号。"""
        value = text.strip()
        for match in URL.finditer(value):
            url = match[0].rstrip(".,;!)]）")
            if url.lower().startswith("magnet:?"):
                if parse_qs(url.partition("?")[2]).get("xt"):
                    return recognized(url, "magnet", settings)
            elif provider := platform(url):
                return recognized(url, provider, settings)
        if "://" not in value and not value.lower().startswith("magnet:"):
            if platform("https://" + value) and not re.search(r"\s", value):
                url = "https://" + value
                return recognized(url, platform(url), settings)
            if match := BV.search(value):
                return recognized("https://www.bilibili.com/video/BV" + match[1], "bilibili", settings)
            if match := RJ.search(value):
                return recognized("https://asmr.one/work/" + match[0].upper(), "asmr_one", settings)
        return SniffResponse(matched=False, kind="search", action="search", normalized_url=value, title="搜索媒体")

    async def parse(self, request: StreamParseRequest, settings: AppSettings) -> StreamParseResult:
        """应用解析请求中的编码、音轨及代理偏好。"""
        return await self.parse_stream(request.url, request.prefer_codec, request.prefer_audio,
                                       request.proxy_policy, settings)

    async def parse_stream(
        self, url: str, prefer_codec: str | None, prefer_audio: str | None,
        proxy_policy: str | None, settings: AppSettings,
    ) -> StreamParseResult:
        """提取真实剧集与音视频轨道，缺少上游信息时保留可操作的预设。"""
        result = await self.sniff(url, settings)
        url = result.normalized_url or url.strip()
        provider = result.provider if result.kind == "stream" else "stream"
        label = PLATFORMS[provider]
        bili = provider == "bilibili"
        if proxy_policy in ("direct", "off", "强制直连"):
            settings = settings.model_copy(update={"proxy_enabled": False})
        elif proxy_policy in ("proxy", "force", "强制走本地代理"):
            settings = settings.model_copy(update={"proxy_enabled": True})
        data = {}
        hint = ""
        try:
            if bili:
                data = await bilibili_info(url, settings)
            elif result.kind == "stream":
                data = await ytdlp_info(url, settings)
            else:
                raise ValueError("链接缺少可识别的平台")
        except httpx.HTTPStatusError as exc:
            hint = f"平台返回 HTTP {exc.response.status_code}，当前显示解析预设。请检查 Cookie、代理或稍后重试。"
        except FileNotFoundError:
            hint = "未找到本机 yt-dlp，当前显示解析预设。请安装 yt-dlp 后重新解析。"
            if provider == "youtube":
                parts = urlsplit(url)
                if (parts.hostname or "").rstrip(".").endswith("youtu.be"):
                    video_id = parts.path.strip("/")
                else:
                    video_id = parse_qs(parts.query).get("v", [""])[0]
                if re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
                    data["thumbnail"] = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
        except (OSError, TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError):
            hint = "未取得在线元数据，当前显示解析预设。请检查网络、代理或本机引擎。"
        title = data.get("title") or f"{label} · {result.code or '待解析媒体'}"
        entries = [(i, entry) for i, entry in enumerate(data.get("entries") or [], 1) if isinstance(entry, dict)]
        # 保留分享链接指定的分 P；离线时只展示链接中已知的那一集。
        part = "1"
        if bili:
            requested_part = parse_qs(urlsplit(url).query).get("p", ["1"])[0]
            if re.fullmatch(r"[1-9][0-9]{0,5}", requested_part):
                part = requested_part
            if not entries:
                entries = [(1, {"id": f"p{part}", "title": title, "duration": data.get("duration")})]
        episodes = []
        for position, entry in entries:
            if bili:
                episode_id = entry["id"]
                position = int(episode_id[1:])
            else:
                index = entry.get("playlist_index")
                if type(index) is int and index > 0:
                    position = index
                episode_id = str(position)
            episodes.append(StreamEpisode(
                id=episode_id, index_label=f"P{position:02d}", title=entry.get("title") or title,
                duration_text=duration_text(entry.get("duration")),
            ))
        if episodes:
            selected = next((ep for ep in episodes if bili and ep.id == f"p{part}"), episodes[0])
            selected.default_selected = True
        else:
            episodes.append(StreamEpisode(
                id="p1", index_label="P01", title=title,
                duration_text=duration_text(data.get("duration")), default_selected=True,
            ))
        date = data.get("upload_date")
        if date and re.fullmatch(r"\d{8}", date):
            date = f"{date[:4]}-{date[4:6]}-{date[6:]}"
        elif data.get("timestamp"):
            date = datetime.fromtimestamp(data["timestamp"], timezone.utc).date().isoformat()
        asmr = bool(re.search(r"asmr|3dio|binaural|助眠|耳语|音声|掏耳|耳かき",
                              " ".join([unquote(url), title, *(e.title for e in episodes)]), re.I))
        formats = data.get("formats") or (entries[0][1].get("formats") if entries else []) or []
        return StreamParseResult(
            url=url, provider=provider, engine=EngineType.BBDOWN if bili else EngineType.YTDLP,
            engine_label="BBDown · B站" if bili else f"yt-dlp · {label}", platform_tag=label,
            title=title, author=data.get("uploader") or data.get("artist") or data.get("channel"),
            publish_date=date, duration_text=duration_text(data.get("duration")), cover_url=data.get("thumbnail"),
            archive_dir=f"Streaming/{label}/", cover_theme="slate", codec_badge=prefer_codec or "",
            audio_badge=prefer_audio or "", cookie_hint=hint, is_asmr_hint=asmr,
            episodes=episodes, quality_options=quality_options(formats),
        )
