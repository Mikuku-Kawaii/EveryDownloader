"""使用 BBDown 下载 B 站视频、音轨和弹幕。"""

import asyncio
import os
import re
from contextlib import suppress
from pathlib import Path
from time import monotonic
from typing import Any

from app.core.models import AppSettings, DownloadTask, EngineType, normalize_prefer_codec, normalize_proxy_policy
from app.engines.base import EngineError, ProgressCallback, ProgressUpdate
from app.engines.manager import (
    ManagedEngine,
    download_url,
    parse_speed,
    result_path,
    run_cli,
    sanitize_cli_error,
    task_directory,
)

_PROGRESS = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*%")
_MEDIA_SUFFIXES = {".mp4", ".m4a", ".mkv", ".aac", ".flac", ".mp3", ".opus", ".webm"}
_BBDOWN_AUTH_RE = re.compile(r"大会员|VIP|需要登录|尚未登录|无权|HTTP\s*40[13]", re.I)
_BBDOWN_BOT_RE = re.compile(r"人机验证|验证码|风控校验|captcha|\b412\b", re.I)
_BBDOWN_GEO_RE = re.compile(r"地区限制|区域限制|版权限制|仅限.*地区", re.I)
_BBDOWN_FFMPEG_RE = re.compile(r"ffmpeg|混流失败", re.I)
_BBDOWN_NET_RE = re.compile(r"proxy|代理|refused|timed? out|超时|无法连接", re.I)


def _classify_bbdown_failure(exc: EngineError, lines: list[str]) -> EngineError:
    """将 BBDown 退出错误分类为可恢复的结构化中文提示。"""
    if exc.error_code is not None:
        return exc
    text = "\n".join(lines[-40:])
    if _BBDOWN_BOT_RE.search(text):
        return EngineError(
            "B 站要求人机验证，请在站点完成验证并检查 Cookie 设置",
            error_code="CAPTCHA_REQUIRED",
            recovery_action="manual_verify",
        )
    if _BBDOWN_AUTH_RE.search(text):
        return EngineError(
            "该 B 站资源需要登录或大会员权限，请在「设置 → 账号与集成」配置 B 站 Cookie",
            error_code="AUTH_EXPIRED",
            recovery_action="relogin:bilibili",
        )
    if _BBDOWN_GEO_RE.search(text):
        return EngineError(
            "该 B 站资源受地区版权限制，当前网络无法直接下载",
            error_code="DOWNLOAD_FAILED",
            recovery_action="retry",
        )
    if _BBDOWN_FFMPEG_RE.search(text):
        return EngineError(
            "合并音视频或转换格式需要 FFmpeg，请在「设置 → 核心引擎池」安装 FFmpeg 后重试",
            error_code="ENGINE_MISSING",
            recovery_action="open_settings:engines",
        )
    if _BBDOWN_NET_RE.search(text):
        return EngineError(
            "BBDown 网络或代理连接失败，请检查代理策略或网络设置后重试",
            error_code="PROXY_ERROR",
            recovery_action="open_settings:proxy",
        )
    detail = next(
        (sanitize_cli_error(line) for line in reversed(lines) if re.search(r"error|失败|异常|不支持", line, re.I)),
        "",
    )
    if detail and detail not in str(exc):
        return EngineError(f"{exc}（{detail}）")
    return exc
_QUALITY_NAMES = {
    "127": "8K 超高清", "126": "杜比视界", "125": "HDR 真彩", "120": "4K 超清",
    "116": "1080P 高帧率", "112": "1080P 高码率", "80": "1080P 高清",
    "74": "720P 高帧率", "64": "720P 高清", "32": "480P 清晰", "16": "360P 流畅",
}


class BBDownEngine(ManagedEngine):
    """将 BBDown 的工作目录和输出限制在当前任务目录。"""

    name = "BBDown"
    engine_type = EngineType.BBDOWN

    @staticmethod
    def parse_progress(line: str) -> ProgressUpdate | None:
        """读取 BBDown 进度条中的百分比和速度。"""
        if match := _PROGRESS.search(line):
            return ProgressUpdate(progress=min(100, float(match[1])), speed_bps=parse_speed(line))
        return None

    def build_command(
        self, binary: Path, url: str, output: Path,
        payload: dict[str, Any], options: dict[str, Any], settings: AppSettings,
    ) -> list[str]:
        """生成 B 站 Cookie、分 P、画质、弹幕和输出目录参数。"""
        args = [
            str(binary), url, "--work-dir", str(output), "--config-file", os.devnull,
            "-F", "<bvid> [<videoTitle>]", "-M", "[P<pageNumberWithZero>] <bvid> [<pageTitle>]",
        ]
        if settings.bilibili_cookie.strip():
            args += ["-c", settings.bilibili_cookie.strip()]
        pages = options.get("pages") or payload.get("pages") or payload.get("episodes")
        if isinstance(pages, list):
            pages = ",".join(re.sub(r"^[pP](?=\d)", "", str(page)) for page in pages)
        if pages:
            if not re.fullmatch(r"(?:\d+(?:-\d+)?|ALL|LAST|LATEST)(?:,(?:\d+(?:-\d+)?|LAST|LATEST))*", str(pages), re.I):
                raise EngineError("BBDown 分 P 编号无效")
            args += ["-p", str(pages)]

        quality = str(options.get("quality") or payload.get("quality_id") or "")
        quality_name = _QUALITY_NAMES.get(quality, quality)
        is_audio_only = bool(options.get("audio_only")) or quality.casefold() in {"audio", "audio_only"}
        if quality_name and quality_name.casefold() not in {"auto", "best", "default", "audio", "audio_only"}:
            if quality_name.startswith("-"):
                raise EngineError("BBDown 画质优先级无效")
            args += ["-q", quality_name]
        raw_codec = normalize_prefer_codec(options.get("prefer_codec") or payload.get("prefer_codec")) or ""
        codec = "avc" if raw_codec == "h264" else raw_codec
        if codec in {"hevc", "avc", "av1"}:
            args += ["-e", codec]
        if options.get("danmaku_to_ass") or options.get("download_danmaku"):
            args.append("-dd")
        if is_audio_only:
            args.append("--audio-only")
        if options.get("download_cover") is False:
            args.append("--skip-cover")
        if options.get("download_subtitles") is False:
            args.append("--skip-subtitle")
        if ffmpeg := self.manager.find_binary("ffmpeg"):
            args += ["--ffmpeg-path", str(ffmpeg)]
        return args

    @staticmethod
    def build_env(payload: dict[str, Any], options: dict[str, Any], settings: AppSettings) -> dict[str, str]:
        """按代理策略为 BBDown 进程设置或清除 HTTP/HTTPS 代理环境变量。"""
        env = dict(os.environ)
        policy = normalize_proxy_policy(options.get("proxy_policy", payload.get("proxy_policy", "auto")))
        proxy_url = "" if policy == "direct" else (
            settings.active_proxy_url or (settings.proxy_url.strip() if policy == "proxy" else "")
        )
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            if proxy_url:
                env[key] = proxy_url
            else:
                env.pop(key, None)
        if policy == "direct":
            env["NO_PROXY"] = "*"
            env["no_proxy"] = "*"
        return env

    @staticmethod
    def _file_sizes(output: Path, *, include_partial: bool) -> dict[Path, int]:
        """采样任务目录中媒体与临时文件的大小。"""
        sizes = {}
        suffixes = _MEDIA_SUFFIXES | {".tmp"} if include_partial else _MEDIA_SUFFIXES
        for path in output.rglob("*"):
            if path.suffix.casefold() not in suffixes:
                continue
            with suppress(FileNotFoundError):
                if path.is_file():
                    path = result_path(output, str(path))
                    sizes[path] = path.stat().st_size
        return sizes

    async def download(
        self, task: DownloadTask, payload: dict[str, Any], options: dict[str, Any],
        settings: AppSettings, on_progress: ProgressCallback,
        cancel_event: asyncio.Event, pause_event: asyncio.Event,
    ) -> Path:
        """执行 BBDown，并在停止时回收进程树。"""
        url = download_url(payload, "url")
        output = task_directory(task, settings)

        async def execute() -> Path:
            """读取进度行，并为关闭了进度条的版本采样文件大小。"""
            args = self.build_command(self.require_binary(), url, output, payload, options, settings)
            env = self.build_env(payload, options, settings)
            has_progress = False
            estimate = payload.get("est_size_bytes")
            total = estimate if type(estimate) is int and estimate > 0 else None
            captured_lines: list[str] = []

            async def consume(line: str) -> None:
                """读取 CLI 进度并采集错误线索。"""
                nonlocal has_progress
                if line.strip():
                    captured_lines.append(line)
                    if len(captured_lines) > 40:
                        del captured_lines[:-40]
                if _BBDOWN_BOT_RE.search(line):
                    raise EngineError(
                        "B 站要求人机验证，请在站点完成验证并检查 Cookie 设置",
                        error_code="CAPTCHA_REQUIRED",
                        recovery_action="manual_verify",
                    )
                if update := self.parse_progress(line):
                    has_progress = True
                    await on_progress(update)

            async def sample() -> None:
                """BBDown 1.6.3 重定向输出时禁用进度条，改读实际落盘字节。"""
                previous = 0
                last = monotonic()
                while not has_progress:
                    await asyncio.sleep(0.5)
                    if has_progress:
                        return
                    now = monotonic()
                    size = sum(self._file_sizes(output, include_partial=True).values())
                    await on_progress(ProgressUpdate(
                        progress=min(99.0, size * 100 / total) if total else None,
                        downloaded_bytes=size, total_bytes=total,
                        speed_bps=max(0, size - previous) / max(now - last, 0.001),
                    ))
                    previous, last = size, now

            sampler = asyncio.create_task(sample())
            try:
                await run_cli(args, output, self.name, consume, env=env)
            except EngineError as exc:
                raise _classify_bbdown_failure(exc, captured_lines) from exc
            finally:
                sampler.cancel()
                await asyncio.gather(sampler, return_exceptions=True)
            files = self._file_sizes(output, include_partial=False)
            if not files:
                raise EngineError("BBDown 未生成媒体文件，请检查链接、Cookie 或 FFmpeg 后重试")
            size = sum(files.values())
            await on_progress(ProgressUpdate(progress=100, speed_bps=0, downloaded_bytes=size, total_bytes=size))
            return next(iter(files)) if len(files) == 1 else output

        return await self._run(task.id, cancel_event, pause_event, execute)
