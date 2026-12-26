"""从剪贴板识别媒体资源，并读取平台原始元数据和轨道。"""

import asyncio
import inspect
import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import httpx

from app.core.models import (
    AppSettings, EngineType, SniffResponse, StreamEpisode, StreamParseRequest,
    StreamParseResult, StreamQualityOption, format_bytes,
)
from app.engines.manager import _has_reparse_point, _which_with_clean_path, js_runtime_args, process_scope
from app.providers.audio.youtube_login import ytdlp_cookie_args
from app.providers.audio import SourceUnavailable, duration_text
from app.providers.base import StreamSniffer as StreamSnifferProtocol, build_http_client
from app.providers.cloud.link_parser import extract_links

BV = re.compile(r"(?<![a-z0-9])BV([a-z0-9]{10})(?![a-z0-9])", re.I)
RJ = re.compile(r"(?<![a-z0-9])RJ[0-9]+(?![a-z0-9])", re.I)
URL = re.compile(r"""(?:https?://|magnet:\?)[^\s<>"'，。！？【】]+""", re.I)
YOUTUBE_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_PEERTUBE_PATH = re.compile(r"^/(?:videos/watch/[0-9a-f-]{36}|w/[A-Za-z0-9]{10,32})(?:/|$)", re.I)
_ASMR_TERMS = re.compile(
    r"asmr|3dio|binaural|whisper(?:ing|ed|s)?\b|ear[ -]?(?:cleaning|massage)|"
    r"助眠|耳[语語]|低[语語]|音[声聲]|掏耳|采耳|採耳|耳かき|耳掻き|囁き|ささやき|バイノーラル", re.I,
)
DOMAINS = {
    "bilibili.com": "bilibili",
    "b23.tv": "bilibili",
    "asmr.one": "asmr_one",
    "asmr-200.com": "asmr_one",
    "music.youtube.com": "youtube_music",
    "youtube.com": "youtube",
    "youtu.be": "youtube",
    "vimeo.com": "vimeo",
    "dailymotion.com": "dailymotion",
    "dai.ly": "dailymotion",
    "bandcamp.com": "bandcamp",
    "twitch.tv": "twitch",
    "x.com": "x",
    "twitter.com": "x",
    "nicovideo.jp": "nicovideo",
    "nico.ms": "nicovideo",
    "soundcloud.com": "soundcloud",
    "on.soundcloud.com": "soundcloud",
    "peertube.tv": "peertube",
    "tilvids.com": "peertube",
    "framatube.org": "peertube",
    "diode.zone": "peertube",
    "video.blender.org": "peertube",
    "archive.org": "archive_video",
}
PLATFORMS = {
    "bilibili": "Bilibili",
    "youtube": "YouTube",
    "bandcamp": "Bandcamp",
    "twitch": "Twitch",
    "x": "X",
    "stream": "流媒体",
    "youtube_music": "YouTube Music",
    "vimeo": "Vimeo",
    "dailymotion": "Dailymotion",
    "nicovideo": "NicoNico",
    "soundcloud": "SoundCloud",
    "peertube": "PeerTube",
    "archive_video": "Internet Archive",
}


def platform(url: str) -> str | None:
    """按主机名边界匹配平台，并识别标准 PeerTube 视频路径。"""
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or parts.username is not None or "\\" in parts.netloc:
            return None
        host = (parts.hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    matched = next((p for d, p in DOMAINS.items() if host == d or host.endswith("." + d)), None)
    if matched is not None:
        return matched
    if host and "." in host and _PEERTUBE_PATH.match(parts.path):
        return "peertube"
    return None


def _is_torrent_link(url: str) -> bool:
    """判断 HTTP(S) 链接是否指向 .torrent 种子文件。"""
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            return False
        return parts.path.lower().endswith(".torrent")
    except ValueError:
        return False


def recognized(url: str, provider: str, settings: AppSettings) -> SniffResponse:
    """生成与桌面端操作入口一致的识别回执。"""
    code = None
    title_override: str | None = None
    if provider == "asmr_one":
        match = RJ.search(url)
        code = match[0].upper() if match else None
        kind, action, engine, badge = "asmr", "asmr", EngineType.HTTP_TREE, "asmr.one · 文件树"
    elif provider in ("magnet", "torrent"):
        kind, action, engine = ("torrent" if provider == "torrent" else "magnet"), "download", settings.bt_engine
        label_kind = "Torrent" if provider == "torrent" else "Magnet"
        badge = f"qBittorrent · {label_kind}" if engine == EngineType.QBIT else f"aria2c · {label_kind}"
        if provider == "magnet":
            dn = parse_qs(url.partition("?")[2]).get("dn", [""])[0].strip()
            if dn:
                title_override = unquote(dn)[:120]
        else:
            fname = unquote(urlsplit(url).path.rsplit("/", 1)[-1]).strip()
            if fname:
                title_override = fname[:120]
    elif provider == "bilibili":
        match = BV.search(urlsplit(url).path)
        code = "BV" + match[1] if match else None
        kind, action, engine, badge = "stream", "bili", EngineType.BBDOWN, "BBDown · B站专精"
    else:
        kind, action, engine, badge = "stream", "ytb", EngineType.YTDLP, f"yt-dlp · {PLATFORMS[provider]}"
        if provider == "youtube" and (code := _extract_youtube_id(url)) and urlsplit(url).path.startswith("/live/"):
            title_override = "已识别 YouTube 直播分享链接"
            url = f"https://www.youtube.com/watch?v={code}"
        elif provider == "nicovideo":
            if nico := re.search(r"/(?:watch/)?(sm\d+|so\d+|nm\d+)", urlsplit(url).path, re.I):
                code = nico[1].lower()
    return SniffResponse(
        matched=True, kind=kind, provider=provider, engine=engine, engine_badge=badge,
        action=action, title=title_override or f"已识别 {code or badge}", normalized_url=url, code=code,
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


def _resolve_tool(name: str, bin_dir: Path | None = None) -> Path | None:
    """按引擎目录优先查找指定工具，再回退系统 PATH。"""
    if bin_dir is not None:
        names = (f"{name}.exe", name) if os.name == "nt" else (name,)
        for filename in names:
            candidate = bin_dir / filename
            if candidate.is_file():
                return candidate
    found = _which_with_clean_path(shutil.which, name)
    if not found:
        return None
    candidate = Path(found)
    if candidate.exists():
        try:
            resolved = candidate.resolve()
        except OSError:
            return None
        if os.name == "nt" and _has_reparse_point(candidate):
            return None if _has_reparse_point(resolved) else resolved
    return candidate


def _resolve_ytdlp(bin_dir: Path | None = None) -> str | None:
    """优先查找应用核心引擎目录中的 yt-dlp，再回退系统 PATH。"""
    resolved = _resolve_tool("yt-dlp", bin_dir)
    return str(resolved) if resolved is not None else None


def _extract_youtube_id(url: str) -> str | None:
    """提取 watch、短链、Shorts、直播分享或嵌入链接的 YouTube 视频 ID。"""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    video_id = ""
    if host == "youtu.be" or host.endswith(".youtu.be"):
        video_id = parts.path.strip("/").split("/", 1)[0]
    elif host == "youtube.com" or host.endswith(".youtube.com"):
        if parts.path.startswith(("/shorts/", "/embed/", "/live/")):
            video_id = parts.path.split("/")[2]
        elif parts.path.rstrip("/") == "/watch":
            video_id = parse_qs(parts.query).get("v", [""])[0]
    return video_id if YOUTUBE_VIDEO_ID.fullmatch(video_id) else None


def has_asmr_hint(data: dict, *extra_titles: str) -> bool:
    """从作品标题、频道、标签和简介话题判断是否提示 ASMR 归档。"""
    fields = [data.get(key) for key in ("title", "channel", "uploader")]
    if isinstance(data.get("tags"), list):
        fields.extend(data["tags"])
    if isinstance(data.get("description"), str):
        fields.extend(re.findall(r"#[\w-]+", data["description"]))
    return any(isinstance(value, str) and _ASMR_TERMS.search(value) for value in (*fields, *extra_titles))


async def video_oembed_info(url: str, settings: AppSettings) -> dict:
    """通过视频/音频平台公开的 oEmbed 接口补全标题、作者与封面。"""
    provider = platform(url)
    endpoint = {
        "vimeo": "https://vimeo.com/api/oembed.json",
        "dailymotion": "https://www.dailymotion.com/services/oembed",
        "soundcloud": "https://soundcloud.com/oembed",
    }.get(provider, "https://www.youtube.com/oembed")
    video_id = _extract_youtube_id(url)
    page_url = "https://www.youtube.com/watch?v=" + video_id if provider == "youtube_music" and video_id else url
    async with build_http_client(settings, timeout=5) as client:
        resp = await client.get(
            endpoint, params={"url": page_url, "format": "json"},
        )
        if resp.status_code == 404:
            raise ValueError(f"该 {PLATFORMS.get(provider, 'YouTube')} 视频不可用、已被删除或设为私密")
        resp.raise_for_status()
        payload = resp.json()
    if not isinstance(payload, dict) or not payload.get("title"):
        raise ValueError("视频平台 oEmbed 返回了无效数据")
    thumb = payload.get("thumbnail_url")
    if not thumb and video_id:
        thumb = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    return {
        "title": str(payload["title"]),
        "uploader": payload.get("author_name"),
        "thumbnail": thumb,
    }


def _supports_separate_stderr() -> bool:
    """探测 process_scope 是否已支持 separate_stderr 关键字参数。"""
    try:
        return "separate_stderr" in inspect.signature(process_scope).parameters
    except (TypeError, ValueError):
        return False


def _parse_ytdlp_json(output: bytes) -> dict:
    """从 yt-dlp stdout 解析 JSON，兼容偶发混入警告前缀的情况。"""
    text = output.decode("utf-8", errors="replace").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        brace = text.find("{")
        if brace != -1:
            return json.loads(text[brace:])
        raise


async def ytdlp_info(
    url: str,
    settings: AppSettings,
    bin_dir: Path | None = None,
    *,
    flat_playlist: bool = False,
    timeout: float | None = None,
) -> dict:
    """通过 yt-dlp 读取元数据；支持独立 stderr 通道并始终抑制多余警告。"""
    executable = _resolve_ytdlp(bin_dir)
    if not executable:
        raise FileNotFoundError("未安装 yt-dlp")
    proxy = settings.active_proxy_url
    args = [
        executable, "--ignore-config", "--dump-single-json", "--skip-download",
        "--no-warnings", "--encoding", "utf-8", "--proxy", proxy,
        *js_runtime_args(lambda name: _resolve_tool(name, bin_dir)),
    ]
    if flat_playlist:
        args += ["--flat-playlist", "--socket-timeout", "8", "--extractor-retries", "0"]

    host = (urlsplit(url).hostname or "").casefold().rstrip(".") if "://" in url else ""
    is_yt = (
        url.startswith("ytsearch")
        or host in {"youtube.com", "youtu.be", "music.youtube.com"}
        or host.endswith((".youtube.com", ".youtu.be"))
    )
    budget = timeout if timeout is not None else (22.0 if flat_playlist else 15.0)
    scope_kwargs = {"separate_stderr": True} if _supports_separate_stderr() else {}
    with ytdlp_cookie_args(settings if is_yt else None) as cookie_args:
        cmd_args = [*args, *cookie_args, "--", url]
        async with asyncio.timeout(budget), process_scope(cmd_args, **scope_kwargs) as process:
            raw_result = await process.communicate()
    if isinstance(raw_result, tuple) and len(raw_result) == 2:
        output, stderr = raw_result
    else:
        output, stderr = raw_result, b""
    err_text = (stderr or b"").decode("utf-8", errors="replace")
    if re.search(r"only works when logged-in|cookies? (?:are|is) required", err_text, re.I):
        raise SourceUnavailable("该平台要求导入已登录的浏览器 Cookie 后方可解析")
    if re.search(r"captcha|not a bot|unusual traffic|HTTP Error 429", err_text, re.I):
        raise SourceUnavailable("站点要求访问验证或限制了请求，请在浏览器检查后重试")
    network_failure = re.search(r"unable to download|timed? out|connection refused|proxy error|unable to connect", err_text, re.I)
    if flat_playlist and process.returncode and network_failure and proxy:
        raise SourceUnavailable("当前代理无法访问 YouTube，请检查代理或切换到直连后刷新")
    if process.returncode:
        if flat_playlist:
            raise SourceUnavailable("无法取得 YouTube 搜索结果，请检查网络、代理和 yt-dlp 版本")
        if re.search(r"video is unavailable|private video|has been removed|not available", err_text, re.I):
            raise ValueError("该视频不可用、已被删除或设为私密")
        raise ValueError("yt-dlp 未能读取此链接")
    data = _parse_ytdlp_json(output)
    if flat_playlist:
        if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
            raise ValueError("yt-dlp 搜索结果格式无效")
        if not data["entries"] and network_failure:
            raise SourceUnavailable("无法连接 YouTube，请检查网络或代理")
    elif not isinstance(data, dict) or not data.get("title"):
        raise ValueError("yt-dlp 返回了无效元数据")
    return data


def _short_codec(codec: str | None) -> str:
    """将 avc1.640028 / vp09 / av01 / mp4a 等原始编解码器名简化为易读缩写。"""
    raw = (codec or "").lower()
    if not raw or raw == "none":
        return ""
    if raw.startswith(("av01", "av1")):
        return "AV1"
    if raw.startswith(("hev", "hvc", "hevc", "h265")):
        return "HEVC"
    if raw.startswith(("vp9", "vp09")):
        return "VP9"
    if raw.startswith(("avc", "h264")):
        return "H.264"
    if raw.startswith("opus"):
        return "Opus"
    if raw.startswith(("mp4a", "aac")):
        return "AAC"
    if raw.startswith("flac"):
        return "FLAC"
    return raw.split(".", 1)[0].upper()


def _resolution_label(height: int) -> str:
    """将像素高度映射为直观的清晰度名称。"""
    if height >= 2160:
        return f"4K {height}p"
    if height >= 1440:
        return f"2K {height}p"
    return f"{height}p"


def quality_options(formats: list) -> list[StreamQualityOption]:
    """智能聚合去重音视频轨道：按分辨率精选最优轨并自动配对最佳音频，杜绝纯视频静音与重复杂项。"""
    audio_formats: list[dict] = []
    video_by_height: dict[int, dict] = {}

    for fmt in formats:
        if not isinstance(fmt, dict) or not fmt.get("format_id") or fmt.get("has_drm"):
            continue
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        height = fmt.get("height")
        is_audio_only = vcodec == "none" and acodec not in ("none", None)
        if is_audio_only:
            audio_formats.append(fmt)
            continue
        if not isinstance(height, int) or height < 144 or vcodec in (None, "none"):
            continue
        prev = video_by_height.get(height)
        score = (
            1 if acodec not in (None, "none") and height <= 720 else 0,
            1 if (fmt.get("ext") or "").lower() == "mp4" else 0,
            float(fmt.get("fps") or 0),
            float(fmt.get("tbr") or fmt.get("vbr") or 0),
            int(fmt.get("filesize") or fmt.get("filesize_approx") or 0),
        )
        if prev is None or score > prev["_score"]:
            video_by_height[height] = {**fmt, "_score": score}

    best_audio = max(
        audio_formats,
        key=lambda f: (
            1 if "opus" in str(f.get("acodec") or "").lower() or "mp4a" in str(f.get("acodec") or "").lower() else 0,
            float(f.get("abr") or f.get("tbr") or 0),
            int(f.get("filesize") or f.get("filesize_approx") or 0),
        ),
        default=None,
    )
    best_audio_size = int(best_audio.get("filesize") or best_audio.get("filesize_approx") or 0) if best_audio else 0

    options: list[StreamQualityOption] = []
    for height in sorted(video_by_height.keys(), reverse=True):
        fmt = video_by_height[height]
        fmt_id = str(fmt["format_id"])
        has_audio = fmt.get("acodec") not in (None, "none")
        v_size = int(fmt.get("filesize") or fmt.get("filesize_approx") or 0)
        total_size = (v_size + (0 if has_audio else best_audio_size)) or None
        fps = fmt.get("fps")
        fps_tag = f"{int(round(fps))}fps" if isinstance(fps, (int, float)) and fps >= 48 else ""
        v_codec = _short_codec(fmt.get("vcodec"))
        ext_tag = (fmt.get("ext") or "mp4").upper()
        tag_parts = [p for p in ("MP4" if not has_audio else ext_tag, fps_tag) if p]
        desc_parts = [
            "音画合一" if has_audio else "含音频自动混流",
            v_codec,
            format_bytes(total_size) if total_size else "",
        ]
        options.append(StreamQualityOption(
            id=fmt_id if has_audio else f"{fmt_id}+bestaudio/{fmt_id}",
            label=_resolution_label(height),
            tag=" · ".join(tag_parts),
            desc=" · ".join(p for p in desc_parts if p),
            est_size_bytes=total_size,
            est_size_text=format_bytes(total_size) if total_size else "",
            audio_only=False,
        ))

    if best_audio is not None:
        a_size = best_audio_size or None
        a_codec = _short_codec(best_audio.get("acodec"))
        abr = best_audio.get("abr") or best_audio.get("tbr")
        abr_text = f"{int(round(abr))} kbps" if isinstance(abr, (int, float)) and abr > 0 else ""
        desc_parts = ["最高音质纯音频", a_codec, abr_text, format_bytes(a_size) if a_size else ""]
        options.append(StreamQualityOption(
            id=str(best_audio["format_id"]),
            label="仅音频",
            tag=(best_audio.get("ext") or "audio").upper(),
            desc=" · ".join(p for p in desc_parts if p),
            est_size_bytes=a_size,
            est_size_text=format_bytes(a_size) if a_size else "",
            audio_only=True,
        ))

    if options:
        return options
    return [
        StreamQualityOption(
            id=key,
            label=label,
            desc="视频 + 最佳音频自动混流" if key != "audio" else "仅提取最高音质音频",
            audio_only=key == "audio",
        )
        for key, label in (("4k_hdr", "4K HDR"), ("1080p", "1080p"), ("720p", "720p"), ("audio", "仅音频"))
    ]


class StreamSniffer(StreamSnifferProtocol):
    def __init__(self, bin_dir: Path | None = None) -> None:
        """可注入应用核心引擎目录，优先定位本地安装的 yt-dlp。"""
        self._bin_dir = bin_dir

    async def sniff(self, text: str, settings: AppSettings) -> SniffResponse:
        """提取分享文本中的媒体链接、磁力链接或独立编号。"""
        from app.providers.audio.japanese_asmr import SITE, japanese_work_url

        value = text.strip()
        for match in URL.finditer(value):
            url = match[0].rstrip(".,;!)]）")
            if url.lower().startswith("magnet:?"):
                if parse_qs(url.partition("?")[2]).get("xt"):
                    return recognized(url, "magnet", settings)
            elif _is_torrent_link(url):
                return recognized(url, "torrent", settings)
            elif (work := japanese_work_url(url)) or url.rstrip("/").lower() == SITE.rstrip("/"):
                return SniffResponse(
                    matched=True, kind="asmr", provider="japanese_asmr", action="asmr",
                    engine=EngineType.YTDLP, engine_badge="Japanese ASMR · M4A",
                    title="Japanese ASMR 作品" if work else "Japanese ASMR 目录",
                    normalized_url=work or SITE, code=work.split("/")[-2] if work else None,
                )
            elif provider := platform(url):
                return recognized(url, provider, settings)
        if settings.cloud_auto_sniff and (links := extract_links(value)):
            link = links[0]
            return SniffResponse(
                matched=True, kind="cloud", action="cloud", provider=link.platform,
                engine=EngineType.HTTP_TREE, engine_badge=link.platform_label,
                title=f"已识别 {link.platform_label}分享", normalized_url=link.url, code=link.passcode,
            )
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
        return await self.parse_stream(
            request.url, request.prefer_codec, request.prefer_audio, request.proxy_policy, settings,
        )

    async def parse_stream(
        self, url: str, prefer_codec: str | None, prefer_audio: str | None,
        proxy_policy: str | None, settings: AppSettings,
    ) -> StreamParseResult:
        """提取真实剧集与音视频轨道，缺少上游信息时保留可操作的预设。"""
        result = await self.sniff(url, settings)
        url = result.normalized_url or url.strip()
        provider = result.provider if result.kind == "stream" else "stream"
        if provider == "youtube" and (video_id := _extract_youtube_id(url)):
            url = f"https://www.youtube.com/watch?v={video_id}"
        label = PLATFORMS[provider]
        has_embed = provider in ("youtube", "youtube_music", "vimeo", "dailymotion", "soundcloud")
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
                data = await ytdlp_info(url, settings, bin_dir=self._bin_dir)
            else:
                raise ValueError("链接缺少可识别的平台")
        except httpx.HTTPStatusError as exc:
            hint = f"平台返回 HTTP {exc.response.status_code}，当前显示解析预设。请检查 Cookie、代理或稍后重试。"
        except SourceUnavailable as exc:
            hint = str(exc)
            if provider == "vimeo" and has_embed:
                try:
                    data = await video_oembed_info(url, settings)
                except (httpx.HTTPError, ValueError, TimeoutError):
                    pass
        except FileNotFoundError:
            hint = "未找到本机 yt-dlp，当前显示解析预设。请安装 yt-dlp 后重新解析。"
            if has_embed:
                try:
                    data = await video_oembed_info(url, settings)
                    hint = "未找到本机 yt-dlp，已通过公开接口获取视频信息；请安装 yt-dlp 后获取完整轨道。"
                except (httpx.HTTPError, ValueError, TimeoutError):
                    if video_id := _extract_youtube_id(url):
                        data["thumbnail"] = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
        except (OSError, TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            err_msg = str(exc) if isinstance(exc, ValueError) and "不可用" in str(exc) else ""
            if err_msg:
                hint = err_msg
            else:
                hint = (
                    "Vimeo 2026 年接口需要导入已登录 Cookie 后提取轨道；已尝试公开信息补充。"
                    if provider == "vimeo"
                    else "未取得完整轨道信息，当前显示解析预设。请检查网络、代理或本机引擎。"
                )
                if has_embed:
                    try:
                        data = await video_oembed_info(url, settings)
                        if provider == "vimeo":
                            hint = "已获取 Vimeo 标题与封面；完整视频轨道需导入已登录的浏览器 Cookie。"
                        else:
                            hint = "已通过公开接口获取视频标题与封面；画质轨道将在下载时由 yt-dlp 自动匹配。"
                    except ValueError as oe:
                        hint = str(oe)
                    except (httpx.HTTPError, TimeoutError):
                        if video_id := _extract_youtube_id(url):
                            data["thumbnail"] = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
        title = data.get("title") or f"{label} · {result.code or '待解析媒体'}"
        entries = [(i, entry) for i, entry in enumerate(data.get("entries") or [], 1) if isinstance(entry, dict)]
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
        asmr = has_asmr_hint(data, *(e.title for e in episodes), unquote(url) if provider != "youtube" else "")
        formats = data.get("formats") or (entries[0][1].get("formats") if entries else []) or []
        platform_tag = label
        if provider == "youtube":
            live = data.get("live_status") or ("is_live" if data.get("is_live") else "was_live" if data.get("was_live") else None)
            live_label = {
                "is_live": "正在直播", "is_upcoming": "预约直播", "post_live": "直播已结束", "was_live": "直播回放",
            }.get(live)
            if live_label:
                platform_tag = f"{label} · {live_label}"
        return StreamParseResult(
            url=url, provider=provider, engine=EngineType.BBDOWN if bili else EngineType.YTDLP,
            engine_label="BBDown · B站" if bili else f"yt-dlp · {label}", platform_tag=platform_tag,
            title=title, author=data.get("uploader") or data.get("artist") or data.get("channel"),
            publish_date=date, duration_text=duration_text(data.get("duration")), cover_url=data.get("thumbnail"),
            archive_dir=f"Streaming/{label}/", cover_theme="slate", codec_badge=prefer_codec or "",
            audio_badge=prefer_audio or "", cookie_hint=hint, is_asmr_hint=asmr,
            episodes=episodes, quality_options=quality_options(formats),
        )
