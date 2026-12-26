"""使用 yt-dlp 下载流媒体并解析命令行进度。"""

import asyncio
import re
from pathlib import Path, PureWindowsPath
from typing import Any
from urllib.parse import urlsplit

from app.config import safe_join, sanitize_filename
from app.core.models import (
    AppSettings,
    DownloadTask,
    EngineType,
    normalize_prefer_audio,
    normalize_prefer_codec,
    normalize_proxy_policy,
)
from app.engines.base import EngineError, ProgressCallback, ProgressUpdate
from app.engines.manager import (
    ManagedEngine,
    download_url,
    js_runtime_args,
    parse_speed,
    result_path,
    run_cli,
    sanitize_cli_error,
    task_directory,
)
from app.providers.audio import SourceUnavailable
from app.providers.audio.japanese_asmr import resolve_japanese_asmr
from app.providers.audio.youtube_login import ytdlp_cookie_args

_PROGRESS = re.compile(r"^\[download\]\s+(\d+(?:\.\d+)?)%")
_ETA = re.compile(r"\bETA\s+(\d+(?::\d{2}){0,2})\b")
_OUTPUT_FIELD = re.compile(r"%\([^)]*\)[#0+ .\-\d]*[A-Za-z]")
_PATH_EXPANSION = re.compile(r"^~|\$(?:\w|\{)|%[\w.-]+%")
_FORMATS = {"flac", "opus"}
_PLAYLIST_ITEMS = re.compile(r"[0-9]+(?:[-:][0-9]+)?(?:,[0-9]+(?:[-:][0-9]+)?)*")
_AUDIO_PRESETS = {"audio", "audio_only"}
_QUALITY_PRESETS = {
    "4k_hdr": "(bv*+ba/b)[height<=2160][dynamic_range!=SDR]/(bv*+ba/b)[height<=?2160]",
    "1080p60": "(bv*+ba/b)[height<=1080][fps>30][fps<=60]/(bv*+ba/b)[height<=?1080]",
}
_AUDIO_CODECS = {"dolby": "eac3", "flac": "flac", "opus": "opus", "aac": "aac"}
_VIDEO_CODECS = {"hevc": "hevc", "av1": "av1", "avc": "h264", "h264": "h264", "vp9": "vp9"}
_YOUTUBE_FALLBACK_ARGS = ["--extractor-args", "youtube:player_client=tv_simply,web_safari,ios"]
_YTDLP_PROXY_RE = re.compile(r"Unable to connect to proxy|ProxyError|WinError 10061|Connection refused", re.I)
_YTDLP_FFMPEG_RE = re.compile(r"ffprobe and ffmpeg not found|ffmpeg is not installed|Postprocessing:.*ffmpeg", re.I)
_YTDLP_BOT_RE = re.compile(r"captcha|confirm you.?re not a bot|Sign in to confirm|cookies? (?:are|is) required|only works when logged-in", re.I)
_YTDLP_CHALLENGE_RE = re.compile(r"n challenge solving failed|No supported JavaScript runtime", re.I)
_YTDLP_RETRYABLE_403_RE = re.compile(
    r"HTTP Error 403|403 Forbidden|n challenge solving failed|No supported JavaScript runtime|"
    r"The downloaded file is empty|Requested format is not available",
    re.I,
)
_YTDLP_UNAVAILABLE_RE = re.compile(
    r"Video unavailable|Private video|has been removed|not available in your country|geo[- ]?restricted",
    re.I,
)
_YTDLP_NET_RE = re.compile(
    r"timed? out|ConnectionResetError|EOF occurred|getaddrinfo failed|NameResolutionError|Unable to download",
    re.I,
)
_YTDLP_REPARSE_RE = re.compile(r"WinError 448|untrusted mount point|不受信任的装入点", re.I)


def _is_youtube_url(url: str) -> bool:
    """判断链接是否属于 YouTube 或 YouTube Music。"""
    try:
        host = (urlsplit(url).hostname or "").casefold().rstrip(".")
    except ValueError:
        return False
    return host in {"youtube.com", "youtu.be", "music.youtube.com"} or host.endswith((".youtube.com", ".youtu.be"))


def _should_retry_youtube_fallback(url: str, lines: list[str]) -> bool:
    """识别 YouTube 流媒体 403 或挑战校验失败场景，可尝试切换备用播放器客户端。"""
    if not _is_youtube_url(url):
        return False
    text = "\n".join(lines[-40:])
    if _YTDLP_PROXY_RE.search(text) or _YTDLP_BOT_RE.search(text):
        return False
    return bool(_YTDLP_RETRYABLE_403_RE.search(text))


def _classify_ytdlp_failure(exc: EngineError, lines: list[str], *, proxy_arg: str) -> EngineError:
    """将 yt-dlp 子进程日志分类为结构化中文提示、错误码与恢复入口。"""
    if exc.error_code is not None:
        return exc
    text = "\n".join(lines[-40:])
    if proxy_arg and _YTDLP_PROXY_RE.search(text):
        return EngineError(
            "代理连接失败，请检查代理软件是否已启动或切换为直连",
            error_code="PROXY_ERROR",
            recovery_action="open_settings:proxy",
        )
    if _YTDLP_FFMPEG_RE.search(text):
        return EngineError(
            "提取或封装音频需要 FFmpeg，请在「设置 → 核心引擎池」安装 FFmpeg 后重试",
            error_code="ENGINE_MISSING",
            recovery_action="open_settings:engines",
        )
    if _YTDLP_BOT_RE.search(text):
        return EngineError(
            "下载源要求人机验证或登录，请在站点完成验证并检查登录设置",
            error_code="CAPTCHA_REQUIRED",
            recovery_action="manual_verify",
        )
    if _YTDLP_CHALLENGE_RE.search(text):
        return EngineError(
            "YouTube 播放校验失败，请确认本机已安装 Node.js 或 Deno，并在「设置 → 核心引擎池」更新 yt-dlp 后重试",
            error_code="ENGINE_OUTDATED",
            recovery_action="open_settings:engines",
        )
    if _YTDLP_RETRYABLE_403_RE.search(text):
        return EngineError(
            "该音视频流被上游拒绝访问（HTTP 403，常见于版权音轨会话限制或代理节点受限），请尝试更新 yt-dlp、更换代理节点，或改用 B站音乐 / BT 无损等其他来源",
            error_code="STREAM_FORBIDDEN",
            recovery_action="open_settings:engines",
        )
    if _YTDLP_UNAVAILABLE_RE.search(text):
        return EngineError(
            "该资源不可用、已被移除或存在地区限制，请尝试更换来源",
            error_code="DOWNLOAD_FAILED",
            recovery_action="retry",
        )
    if _YTDLP_NET_RE.search(text):
        return EngineError(
            "网络连接超时或被重置，请检查网络或代理设置后重试",
            error_code="NETWORK_ERROR",
            recovery_action="open_settings:proxy" if not proxy_arg else "retry",
        )
    if _YTDLP_REPARSE_RE.search(text):
        return EngineError(
            "yt-dlp 扫描到 Windows 不受信任的目录装入点（WinError 448），请在设置中更换常规物理下载目录或清理系统 PATH 后重试",
            error_code="DOWNLOAD_FAILED",
            recovery_action="open_settings:general",
        )
    detail = next((sanitize_cli_error(line) for line in reversed(lines) if "ERROR:" in line), "")
    if detail and detail not in str(exc):
        return EngineError(f"{exc}（{detail}）")
    return exc


class YtDlpEngine(ManagedEngine):
    """通过独立子进程执行 yt-dlp，将其输出限制在任务目录中。"""

    name = "yt-dlp"
    engine_type = EngineType.YTDLP

    @staticmethod
    def parse_progress(line: str) -> ProgressUpdate | None:
        """从 yt-dlp 下载行解析百分比、速率和剩余秒数。"""
        match = _PROGRESS.match(line.strip())
        if match is None:
            return None
        eta_seconds = None
        if eta := _ETA.search(line):
            eta_seconds = 0
            for part in eta[1].split(":"):
                eta_seconds = eta_seconds * 60 + int(part)
        return ProgressUpdate(progress=min(100, float(match[1])), speed_bps=parse_speed(line), eta_seconds=eta_seconds)

    @staticmethod
    def _template(output: Path, value: Any) -> str:
        """清理 Windows 模板路径，并拒绝绝对路径和父级目录跳转。"""
        if value is None:
            return "%(title).180B [%(id)s].%(ext)s"
        if not isinstance(value, str) or _PATH_EXPANSION.search(_OUTPUT_FIELD.sub("", value)):
            raise EngineError("yt-dlp 输出模板必须为相对路径")
        path = PureWindowsPath(value)
        if path.anchor or not path.parts or any(not part.rstrip(" .") for part in path.parts):
            raise EngineError("yt-dlp 输出模板必须位于任务目录内")
        parts = [sanitize_filename(part) for part in path.parts]
        try:
            safe_join(output, *parts)
        except ValueError as exc:
            raise EngineError("yt-dlp 输出模板超出下载目录") from exc
        return str(Path(*parts))

    def _js_runtime_args(self) -> list[str]:
        """复用 EngineManager 探测可用的 Node/Deno/Bun/QuickJS 运行时。"""
        return js_runtime_args(self.manager.find_binary)

    @staticmethod
    def _proxy_arg(payload: dict[str, Any], options: dict[str, Any], settings: AppSettings) -> str:
        """按任务的代理策略解析传递给 yt-dlp 的 --proxy 参数。"""
        policy = normalize_proxy_policy(options.get("proxy_policy", payload.get("proxy_policy", "auto")))
        return "" if policy == "direct" else (
            settings.active_proxy_url or (settings.proxy_url.strip() if policy == "proxy" else "")
        )

    def build_command(
        self, binary: Path, url: str, output: Path,
        payload: dict[str, Any], options: dict[str, Any], settings: AppSettings,
        *, extra_args: list[str] | None = None, asmr_page: str | None = None,
    ) -> list[str]:
        """构造受控的下载参数、JS 运行时、画质、音轨和输出模板。"""
        args = [
            str(binary), "--ignore-config", "--no-colors", "--newline", "--progress", "--continue",
            "--encoding", "utf-8",
            "--windows-filenames", "--no-simulate", "--print", "after_move:ED_FILE:%(filepath)s",
            "-P", ".", "-o", self._template(output, options.get("output_template")),
        ]
        args += ["--proxy", self._proxy_arg(payload, options, settings)]
        if ffmpeg := self.manager.find_binary("ffmpeg"):
            args += ["--ffmpeg-location", str(ffmpeg)]
        args += self._js_runtime_args()

        selection = options.get("playlist_items")
        if not selection:
            selection = payload.get("episodes")
            # 解析器用 p1 标记单视频，播放列表使用数字位置。
            if selection in (["p1"], ["P1"], "p1", "P1"):
                selection = None
        if isinstance(selection, list):
            selection = ",".join(re.sub(r"^[pP]", "", str(item)) for item in selection)
        if isinstance(selection, str) and _PLAYLIST_ITEMS.fullmatch(selection):
            args += ["--yes-playlist", "--playlist-items", selection]
        else:
            args.append("--no-playlist")

        quality = str(options.get("quality") or payload.get("quality_id") or "")
        preset = quality.lower()
        audio_only = bool(options.get("audio_only")) or preset in _AUDIO_PRESETS
        selected = options.get("format")
        if selected is None:
            if preset in _QUALITY_PRESETS:
                selected = None if audio_only else _QUALITY_PRESETS[preset]
            elif height := re.fullmatch(r"([0-9]{3,4})p", preset):
                if not audio_only:
                    selected = f"(bv*+ba/b)[height<=?{height[1]}]"
            elif (preset not in {"", "best", "auto", "default"} | _AUDIO_PRESETS
                  and not (audio_only and preset in _FORMATS)):
                selected = quality
        order = []
        convert_preset = str(options.get("convert_preset") or "")
        norm_vcodec = normalize_prefer_codec(options.get("prefer_codec") or payload.get("prefer_codec")) or ""
        if not norm_vcodec and convert_preset in {"ae_mp4", "smart_mp4"}:
            norm_vcodec = "h264"
        if codec := _VIDEO_CODECS.get(norm_vcodec):
            order.append(f"vcodec:{codec}")
        norm_acodec = normalize_prefer_audio(options.get("prefer_audio") or payload.get("prefer_audio")) or ""
        if not norm_acodec and convert_preset in {"ae_mp4", "smart_mp4"}:
            norm_acodec = "aac"
        if codec := _AUDIO_CODECS.get(norm_acodec):
            order.append(f"acodec:{codec}")
        if order:
            args += ["-S", ",".join(order)]
        if audio_track := options.get("audio_track"):
            if not re.fullmatch(r"[\w.-]+", str(audio_track)):
                raise EngineError("yt-dlp 音轨编号无效")
            selected = str(audio_track) if audio_only else f"bestvideo+{audio_track}"
        if asmr_page:
            # 公开播放器使用 AAC 音轨。保留原始音质，缺片时停止，避免把残缺文件标为成功。
            args += [
                "--referer", asmr_page, "--hls-prefer-native", "--abort-on-unavailable-fragments",
                "--concurrent-fragments", "4", "-x", "--audio-format", "m4a",
            ]
        elif audio_only:
            audio_format = options.get("audio_format") or ("opus" if preset == "opus" else "flac")
            if not isinstance(audio_format, str) or audio_format not in _FORMATS:
                raise EngineError("仅提取音频支持 FLAC 或 Opus 格式")
            args += ["-x", "--audio-format", audio_format]
            selected = selected or "bestaudio/best"
        if selected:
            if not isinstance(selected, str) or selected.startswith("-"):
                raise EngineError("yt-dlp 格式选择无效")
            # 非纯音频任务若传入单个纯视频轨道编号，自动附加 +bestaudio 防止下载出无声视频
            if not audio_only and re.fullmatch(r"[\w.-]+", selected):
                selected = f"{selected}+bestaudio/{selected}"
            args += ["-f", selected]
            if not audio_only and "+" in selected:
                args += ["--merge-output-format", "mp4"]
        if options.get("download_subtitles") or options.get("write_subs"):
            args.append("--write-subs")
        if options.get("download_cover") or options.get("embed_thumbnail"):
            args += ["--write-thumbnail", "--embed-thumbnail"]
        if extra_args:
            args += extra_args
        return [*args, "--", url]

    async def download(
        self, task: DownloadTask, payload: dict[str, Any], options: dict[str, Any],
        settings: AppSettings, on_progress: ProgressCallback,
        cancel_event: asyncio.Event, pause_event: asyncio.Event,
    ) -> Path:
        """执行 yt-dlp 并回报进度，必要时对 YouTube 自动切换备用客户端重试。"""
        url = payload.get("url")
        # 旧版队列保存的是 ytsearch1:，新版任务在选中视频时已固定原链接。
        if not isinstance(url, str) or not re.fullmatch(r"ytsearch1:ASMR(?: [^\x00-\x1f\x7f]+)?", url):
            url = download_url(payload, "url")
        output = task_directory(task, settings)

        async def execute() -> Path:
            """保存工具报告的最终媒体路径，并在失败时精准归因。"""
            binary = self.require_binary()
            media_url = url
            asmr_page = None
            if task.provider == "japanese_asmr":
                if not self.manager.find_binary("ffmpeg"):
                    raise EngineError(
                        "封装 Japanese ASMR 音频需要 FFmpeg，请在核心引擎池安装后重试",
                        error_code="ENGINE_MISSING", recovery_action="open_settings:engines",
                    )
                try:
                    media_url = await resolve_japanese_asmr(url, settings)
                except SourceUnavailable as exc:
                    raise EngineError(str(exc), error_code="DOWNLOAD_FAILED", recovery_action="retry") from exc
                asmr_page = url
            proxy_arg = self._proxy_arg(payload, options, settings)
            files: set[Path] = set()
            captured_lines: list[str] = []

            async def consume(line: str) -> None:
                """发布下载进度、记录移动完成的文件，并采集错误线索。"""
                if line.strip():
                    captured_lines.append(line)
                    if len(captured_lines) > 40:
                        del captured_lines[:-40]
                if update := self.parse_progress(line):
                    await on_progress(update)
                elif line.startswith("ED_FILE:"):
                    files.add(result_path(output, line.removeprefix("ED_FILE:")))
                elif line.startswith("ERROR:") and _YTDLP_BOT_RE.search(line):
                    raise EngineError(
                        "下载源要求人机验证，请在站点完成验证并检查登录设置",
                        error_code="CAPTCHA_REQUIRED",
                        recovery_action="manual_verify",
                    )

            with ytdlp_cookie_args(settings if _is_youtube_url(url) else None) as cookie_args:
                args = self.build_command(
                    binary, media_url, output, payload, options, settings,
                    extra_args=cookie_args or None, asmr_page=asmr_page,
                )
                try:
                    await run_cli(args, output, self.name, consume)
                except EngineError as exc:
                    if exc.error_code is None and _should_retry_youtube_fallback(url, captured_lines):
                        files.clear()
                        captured_lines.clear()
                        fallback_args = self.build_command(
                            binary, url, output, payload, options, settings,
                            extra_args=[*_YOUTUBE_FALLBACK_ARGS, *cookie_args],
                        )
                        try:
                            await run_cli(fallback_args, output, self.name, consume)
                        except EngineError as retry_exc:
                            raise _classify_ytdlp_failure(retry_exc, captured_lines, proxy_arg=proxy_arg) from retry_exc
                    else:
                        raise _classify_ytdlp_failure(exc, captured_lines, proxy_arg=proxy_arg) from exc
            await on_progress(ProgressUpdate(progress=100, speed_bps=0))
            return next(iter(files)) if len(files) == 1 else output

        return await self._run(task.id, cancel_event, pause_event, execute)
