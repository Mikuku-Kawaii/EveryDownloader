"""使用 yt-dlp 下载流媒体并解析命令行进度。"""

import asyncio
import re
from pathlib import Path, PureWindowsPath
from typing import Any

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
from app.engines.manager import ManagedEngine, download_url, parse_speed, result_path, run_cli, task_directory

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

    def build_command(
        self, binary: Path, url: str, output: Path,
        payload: dict[str, Any], options: dict[str, Any], settings: AppSettings,
    ) -> list[str]:
        """构造受控的下载参数、画质、音轨和输出模板。"""
        args = [
            str(binary), "--ignore-config", "--no-colors", "--newline", "--progress", "--continue",
            "--encoding", "utf-8",
            "--windows-filenames", "--no-simulate", "--print", "after_move:ED_FILE:%(filepath)s",
            "-P", ".", "-o", self._template(output, options.get("output_template")),
        ]
        policy = normalize_proxy_policy(options.get("proxy_policy", payload.get("proxy_policy", "auto")))
        proxy_arg = "" if policy == "direct" else (
            settings.active_proxy_url or (settings.proxy_url.strip() if policy == "proxy" else "")
        )
        args += ["--proxy", proxy_arg]
        if ffmpeg := self.manager.find_binary("ffmpeg"):
            args += ["--ffmpeg-location", str(ffmpeg)]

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
        norm_vcodec = normalize_prefer_codec(options.get("prefer_codec") or payload.get("prefer_codec")) or ""
        if codec := _VIDEO_CODECS.get(norm_vcodec):
            order.append(f"vcodec:{codec}")
        norm_acodec = normalize_prefer_audio(options.get("prefer_audio") or payload.get("prefer_audio")) or ""
        if codec := _AUDIO_CODECS.get(norm_acodec):
            order.append(f"acodec:{codec}")
        if order:
            args += ["-S", ",".join(order)]
        if audio_track := options.get("audio_track"):
            if not re.fullmatch(r"[\w.-]+", str(audio_track)):
                raise EngineError("yt-dlp 音轨编号无效")
            selected = str(audio_track) if audio_only else f"bestvideo+{audio_track}"
        if audio_only:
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
        return [*args, "--", url]

    async def download(
        self, task: DownloadTask, payload: dict[str, Any], options: dict[str, Any],
        settings: AppSettings, on_progress: ProgressCallback,
        cancel_event: asyncio.Event, pause_event: asyncio.Event,
    ) -> Path:
        """执行 yt-dlp 并回报进度，暂停和取消时终止进程树。"""
        url = payload.get("url")
        # 旧版队列保存的是 ytsearch1:，新版任务在选中视频时已固定原链接。
        if not isinstance(url, str) or not re.fullmatch(r"ytsearch1:ASMR(?: [^\x00-\x1f\x7f]+)?", url):
            url = download_url(payload, "url")
        output = task_directory(task, settings)

        async def execute() -> Path:
            """保存工具报告的最终媒体路径。"""
            args = self.build_command(self.require_binary(), url, output, payload, options, settings)
            files: set[Path] = set()

            async def consume(line: str) -> None:
                """发布下载进度并记录移动完成的文件。"""
                if update := self.parse_progress(line):
                    await on_progress(update)
                elif line.startswith("ED_FILE:"):
                    files.add(result_path(output, line.removeprefix("ED_FILE:")))
                elif line.startswith("ERROR:") and re.search(r"captcha|confirm you.re not a bot", line, re.I):
                    raise EngineError("下载源要求人机验证，请在站点完成验证并检查登录设置")

            await run_cli(args, output, self.name, consume)
            await on_progress(ProgressUpdate(progress=100, speed_bps=0))
            return next(iter(files)) if len(files) == 1 else output

        return await self._run(task.id, cancel_event, pause_event, execute)
