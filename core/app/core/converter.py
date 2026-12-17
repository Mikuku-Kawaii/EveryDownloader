"""FFmpeg 媒体探测、AE/PR 兼容性诊断、硬件编码器探测与实时转码管线。"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Any

from app.config import sanitize_filename
from app.core.models import ConvertPreset, MediaProbeResponse
from app.engines.base import EngineError, ProgressCallback, ProgressUpdate

if TYPE_CHECKING:
    from app.engines.manager import EngineManager

_NO_WINDOW = getattr(subprocess := __import__("subprocess"), "CREATE_NO_WINDOW", 0)
_FORBIDDEN_SUFFIXES = frozenset({".exe", ".bat", ".cmd", ".ps1", ".lnk", ".vbs", ".msi", ".dll", ".scr"})
_HW_CANDIDATES = ("h264_nvenc", "h264_qsv", "h264_amf")
_AUDIO_TARGET_CODECS = {
    "wav": ("pcm_s16le", ".wav"),
    "flac": ("flac", ".flac"),
    "mp3": ("libmp3lame", ".mp3"),
    "m4a": ("aac", ".m4a"),
    "opus": ("libopus", ".opus"),
}
_HW_ENCODER_CACHE: dict[str, list[str]] = {}

CONVERT_PRESETS: tuple[ConvertPreset, ...] = (
    ConvertPreset(
        id="ae_mp4",
        name="AE / PR 剪辑兼容 MP4",
        subtitle="H.264 + AAC + yuv420p + 恒定帧率 CFR",
        container="mp4",
        video_codec="H.264",
        audio_codec="AAC 256k",
        audio_only=False,
        recommended=True,
        suffix="_ae",
    ),
    ConvertPreset(
        id="ae_prores",
        name="AE / PR 中间帧 MOV",
        subtitle="Apple ProRes 422 LT + PCM 无损音频",
        container="mov",
        video_codec="ProRes 422 LT",
        audio_codec="PCM 16-bit",
        audio_only=False,
        recommended=False,
        suffix="_prores",
    ),
    ConvertPreset(
        id="smart_mp4",
        name="极速智能兼容 MP4",
        subtitle="已是 H.264 则零损直拷，仅修复音频或非兼容编码",
        container="mp4",
        video_codec="智能直拷 / H.264",
        audio_codec="AAC 256k",
        audio_only=False,
        recommended=False,
        suffix="_compat",
    ),
    ConvertPreset(
        id="web_mp4",
        name="通用分享 MP4",
        subtitle="H.264 + AAC 192k，兼顾画质与体积",
        container="mp4",
        video_codec="H.264",
        audio_codec="AAC 192k",
        audio_only=False,
        recommended=False,
        suffix="_web",
    ),
    ConvertPreset(
        id="audio_wav",
        name="剪辑无损 WAV",
        subtitle="提取或转换为 48kHz 16-bit PCM 音轨",
        container="wav",
        video_codec="仅音频",
        audio_codec="PCM 16-bit",
        audio_only=True,
        recommended=False,
        suffix="_pcm",
    ),
    ConvertPreset(
        id="audio_flac",
        name="无损 / 通用音频导出",
        subtitle="默认无损 FLAC，可在高级选项切换 MP3 / M4A / Opus",
        container="flac",
        video_codec="仅音频",
        audio_codec="FLAC",
        audio_only=True,
        recommended=False,
        suffix="_audio",
    ),
)
PRESET_MAP: dict[str, ConvertPreset] = {preset.id: preset for preset in CONVERT_PRESETS}


def resolve_ffmpeg_tools(engine_manager: "EngineManager | None" = None) -> tuple[str | None, str | None]:
    """解析本机可用的 ffmpeg 与 ffprobe 路径，优先核心引擎目录。"""
    ffmpeg_path: str | None = None
    ffprobe_path: str | None = None
    if engine_manager is not None:
        if binary := engine_manager.find_binary("ffmpeg"):
            ffmpeg_path = str(binary)
        if probe := engine_manager.find_binary("ffprobe"):
            ffprobe_path = str(probe)
    if not ffmpeg_path:
        ffmpeg_path = shutil.which("ffmpeg")
    if not ffprobe_path and ffmpeg_path:
        sibling = Path(ffmpeg_path).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
        if sibling.is_file():
            ffprobe_path = str(sibling)
    if not ffprobe_path:
        ffprobe_path = shutil.which("ffprobe")
    return ffmpeg_path, ffprobe_path


def validate_media_source(path_str: str) -> Path:
    """校验待转换或探测的本地媒体文件，阻断路径穿越、UNC 网络路径和可执行文件。"""
    raw = (path_str or "").strip()
    if not raw or raw.startswith("\\\\"):
        raise ValueError("请提供本机有效的媒体文件路径")
    candidate = Path(raw)
    if ".." in candidate.parts:
        raise ValueError("媒体文件路径不允许包含上级目录跳转")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise FileNotFoundError(f"未找到媒体文件：{raw}") from exc
    if not resolved.is_file():
        raise ValueError("所选路径不是有效文件")
    if resolved.suffix.casefold() in _FORBIDDEN_SUFFIXES:
        raise ValueError("出于安全考虑，不允许处理可执行或脚本文件")
    return resolved


def validate_output_directory(directory: Path) -> Path:
    """校验输出目录路径合法，避免指向系统敏感目录或 UNC 路径。"""
    raw = str(directory).strip()
    if not raw or raw.startswith("\\\\") or ".." in directory.parts:
        raise ValueError("输出目录路径无效")
    resolved = directory.resolve()
    if str(resolved).startswith("\\\\"):
        raise ValueError("不支持输出到网络 UNC 路径")
    if os.name == "nt":
        win_dir = Path(os.environ.get("SystemRoot", r"C:\Windows")).resolve()
        if resolved == win_dir or resolved.is_relative_to(win_dir):
            raise ValueError("禁止写入 Windows 系统目录")
    return resolved


def build_convert_output_path(
    source: Path,
    preset_id: str,
    *,
    same_dir: bool = True,
    output_dir: str | None = None,
    default_download_dir: str = "Downloads",
    audio_format: str | None = None,
) -> Path:
    """生成不覆盖原文件且清理过 Windows 非法字符的安全输出路径。"""
    preset = PRESET_MAP.get(preset_id)
    if preset is None:
        raise ValueError(f"未知的转换预设：{preset_id}")
    if same_dir:
        target_dir = source.parent
    elif output_dir and output_dir.strip():
        target_dir = Path(output_dir.strip())
    else:
        target_dir = Path(default_download_dir.strip() or "Downloads") / "Converted"
    target_dir = validate_output_directory(target_dir)

    if preset.audio_only and audio_format:
        if audio_format not in _AUDIO_TARGET_CODECS:
            raise ValueError("不支持所选音频输出格式")
        ext = _AUDIO_TARGET_CODECS[audio_format][1]
        suffix = "" if preset.id == "audio_flac" and audio_format == "flac" else f"_{audio_format}"
    else:
        ext = f".{preset.container}"
        suffix = preset.suffix

    stem = sanitize_filename(source.stem) or "converted"
    candidate = target_dir / f"{stem}{suffix}{ext}"
    index = 2
    while candidate == source or candidate.exists():
        candidate = target_dir / f"{stem}{suffix} ({index}){ext}"
        index += 1
    return candidate


def _parse_ratio(value: str | None) -> float | None:
    """将 ffprobe 返回的帧率分数字符串（如 60000/1001）解析为浮点数。"""
    if not value or value in {"0/0", "N/A"}:
        return None
    try:
        frac = Fraction(value)
        if frac.denominator == 0 or frac <= 0:
            return None
        fps = float(frac)
        return round(fps, 3) if fps <= 240 else None
    except (ValueError, ZeroDivisionError):
        return None


def _format_duration_text(seconds: float | None) -> str:
    """将秒数格式化为可读时长。"""
    if seconds is None or seconds < 0:
        return ""
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def diagnose_ae_compatibility(
    *,
    container: str,
    has_video: bool,
    has_audio: bool,
    video_codec: str,
    audio_codec: str,
    pixel_format: str,
    is_vfr: bool,
) -> tuple[bool, list[str], str]:
    """评估媒体文件直接导入 After Effects / Premiere Pro 的兼容风险并给出原因。"""
    issues: list[str] = []
    cont = container.casefold()
    vcodec = video_codec.casefold()
    acodec = audio_codec.casefold()
    pix = pixel_format.casefold()

    if has_video:
        if cont not in {"mp4", "mov", "m4v"}:
            issues.append(f"容器为 {container.upper()}，AE/PR 建议封装为 MP4 或 MOV")
        if vcodec in {"av1", "av01"}:
            issues.append("视频为 AV1 编码，AE/剪辑软件常见直接导入失败")
        elif vcodec in {"vp9", "vp8"}:
            issues.append(f"视频为 {vcodec.upper()} 编码，AE 原生兼容性较差")
        elif vcodec in {"hevc", "h265"}:
            issues.append("视频为 HEVC (H.265)，部分系统缺少解码器或拖动预览卡顿")
        elif vcodec and vcodec not in {"h264", "avc1", "prores", "dnxhd", "dnxhr"}:
            issues.append(f"视频编码 {vcodec} 非通用剪辑友好格式")

        if is_vfr:
            issues.append("检测到可变帧率（VFR），导入 AE 易出现音画不同步或时间轴错位")
        if pix and ("10le" in pix or "12le" in pix or pix not in {"yuv420p", "yuvj420p", "yuv422p", "yuv422p10le"}):
            if vcodec != "prores":
                issues.append(f"像素格式为 {pixel_format}（非常规 8-bit yuv420p）")

    if has_audio:
        if acodec == "opus":
            issues.append("音频为 Opus 编码，封装进 MP4 后在 AE/PR 中极易无声或报错")
        elif has_video and cont == "mp4" and acodec == "flac":
            issues.append("MP4 内嵌 FLAC 音轨在部分剪辑版本不识别")

    if not issues:
        if not has_video and has_audio:
            return True, [], "audio_wav"
        return True, [], "smart_mp4"

    if has_video:
        video_ok = (
            vcodec == "h264"
            and not is_vfr
            and (not pix or pix in {"yuv420p", "yuvj420p"})
            and cont in {"mp4", "mkv", "webm", "mov"}
        )
        return False, issues, ("smart_mp4" if video_ok else "ae_mp4")
    return False, issues, "audio_wav"


async def probe_media(path: Path, engine_manager: "EngineManager | None" = None) -> MediaProbeResponse:
    """使用 ffprobe（或回退 ffmpeg -i）解析媒体流信息并体检 AE 兼容性。"""
    ffmpeg_path, ffprobe_path = resolve_ffmpeg_tools(engine_manager)
    size_bytes = path.stat().st_size
    container = path.suffix.lstrip(".").lower()

    if ffprobe_path:
        args = [
            ffprobe_path,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ]
        try:
            async with asyncio.timeout(15):
                proc = await asyncio.create_subprocess_exec(
                    *args,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    creationflags=_NO_WINDOW,
                )
                stdout, stderr = await proc.communicate()
        except TimeoutError as exc:
            raise EngineError("探测媒体编码信息超时") from exc
        if proc.returncode == 0 and stdout:
            raw = json.loads(stdout.decode("utf-8", errors="replace"))
            return _probe_from_ffprobe_json(path, size_bytes, container, raw)
        err_msg = (stderr or b"").decode("utf-8", errors="replace").strip()
        if not ffmpeg_path:
            raise EngineError(f"无法读取媒体信息：{err_msg or '文件格式不受支持'}")

    if ffmpeg_path:
        args = [ffmpeg_path, "-hide_banner", "-i", str(path)]
        try:
            async with asyncio.timeout(15):
                proc = await asyncio.create_subprocess_exec(
                    *args,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                    creationflags=_NO_WINDOW,
                )
                _, stderr = await proc.communicate()
        except TimeoutError as exc:
            raise EngineError("探测媒体编码信息超时") from exc
        text = (stderr or b"").decode("utf-8", errors="replace")
        return _probe_from_ffmpeg_stderr(path, size_bytes, container, text)

    raise EngineError(
        "未检测到 FFmpeg / FFprobe，请在「设置 → 核心引擎池」一键安装 FFmpeg",
        error_code="ENGINE_MISSING",
        recovery_action="open_settings:engines",
    )


def _probe_from_ffprobe_json(
    path: Path, size_bytes: int, fallback_container: str, payload: dict[str, Any]
) -> MediaProbeResponse:
    """将 ffprobe JSON 结果规整为 MediaProbeResponse。"""
    fmt = payload.get("format") or {}
    streams = payload.get("streams") or []
    v_stream = next((s for s in streams if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic") != 1), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    duration = None
    if fmt.get("duration") not in (None, "N/A"):
        try:
            duration = float(fmt["duration"])
        except (TypeError, ValueError):
            duration = None

    has_video = v_stream is not None
    has_audio = a_stream is not None
    video_codec = str((v_stream or {}).get("codec_name") or "")
    width = (v_stream or {}).get("width")
    height = (v_stream or {}).get("height")
    pixel_format = str((v_stream or {}).get("pix_fmt") or "")

    r_fps = _parse_ratio((v_stream or {}).get("r_frame_rate"))
    avg_fps = _parse_ratio((v_stream or {}).get("avg_frame_rate"))
    fps = avg_fps or r_fps
    is_vfr = bool(
        has_video
        and r_fps
        and avg_fps
        and abs(r_fps - avg_fps) / max(r_fps, avg_fps) > 0.02
    )
    fps_text = f"{fps:g} fps" + (" (VFR)" if is_vfr else " (CFR)" if fps else "")

    audio_codec = str((a_stream or {}).get("codec_name") or "")
    sr_raw = (a_stream or {}).get("sample_rate")
    sample_rate = int(sr_raw) if str(sr_raw or "").isdigit() else None
    audio_channels = (a_stream or {}).get("channels")

    compatible, issues, rec = diagnose_ae_compatibility(
        container=fallback_container,
        has_video=has_video,
        has_audio=has_audio,
        video_codec=video_codec,
        audio_codec=audio_codec,
        pixel_format=pixel_format,
        is_vfr=is_vfr,
    )
    return MediaProbeResponse(
        path=str(path),
        filename=path.name,
        container=fallback_container,
        size_bytes=size_bytes,
        duration_seconds=duration,
        duration_text=_format_duration_text(duration),
        has_video=has_video,
        has_audio=has_audio,
        video_codec=video_codec,
        width=width,
        height=height,
        fps=fps,
        fps_text=fps_text,
        is_vfr=is_vfr,
        pixel_format=pixel_format,
        audio_codec=audio_codec,
        audio_sample_rate=sample_rate,
        audio_channels=audio_channels,
        ae_compatible=compatible,
        ae_issues=issues,
        recommended_preset=rec,
    )


def _probe_from_ffmpeg_stderr(
    path: Path, size_bytes: int, container: str, text: str
) -> MediaProbeResponse:
    """在缺少 ffprobe 时从 ffmpeg -i 的输出文本降级解析基础流信息。"""
    duration = None
    if dur_match := re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text):
        h, m, s = int(dur_match[1]), int(dur_match[2]), float(dur_match[3])
        duration = h * 3600 + m * 60 + s

    video_codec = ""
    width = height = None
    fps = None
    pixel_format = ""
    has_video = False
    if v_match := re.search(r"Stream #[^\n]*Video:\s*([A-Za-z0-9_.-]+)(?:[^\n]*?\b(yuv[a-z0-9]+|rgb[a-z0-9]+)\b)?[^\n]*?(\d{2,5})x(\d{2,5})(?:[^\n]*?(\d+(?:\.\d+)?)\s*(?:fps|tbr))?", text):
        has_video = True
        video_codec = v_match[1]
        pixel_format = v_match[2] or ""
        width, height = int(v_match[3]), int(v_match[4])
        fps = float(v_match[5]) if v_match[5] else None

    audio_codec = ""
    sample_rate = None
    has_audio = False
    if a_match := re.search(r"Stream #[^\n]*Audio:\s*([A-Za-z0-9_.-]+)[^\n]*?(\d{4,6})\s*Hz", text):
        has_audio = True
        audio_codec = a_match[1]
        sample_rate = int(a_match[2])

    if not has_video and not has_audio and "Invalid data found" in text:
        raise EngineError("无法解析该媒体文件，文件可能已损坏或格式不受支持")

    compatible, issues, rec = diagnose_ae_compatibility(
        container=container,
        has_video=has_video,
        has_audio=has_audio,
        video_codec=video_codec,
        audio_codec=audio_codec,
        pixel_format=pixel_format,
        is_vfr=False,
    )
    return MediaProbeResponse(
        path=str(path),
        filename=path.name,
        container=container,
        size_bytes=size_bytes,
        duration_seconds=duration,
        duration_text=_format_duration_text(duration),
        has_video=has_video,
        has_audio=has_audio,
        video_codec=video_codec,
        width=width,
        height=height,
        fps=fps,
        fps_text=f"{fps:g} fps" if fps else "",
        is_vfr=False,
        pixel_format=pixel_format,
        audio_codec=audio_codec,
        audio_sample_rate=sample_rate,
        audio_channels=None,
        ae_compatible=compatible,
        ae_issues=issues,
        recommended_preset=rec,
    )


async def detect_hw_encoders(engine_manager: "EngineManager | None" = None) -> list[str]:
    """探测本机 FFmpeg 支持的 H.264 硬件编码器列表。"""
    ffmpeg_path, _ = resolve_ffmpeg_tools(engine_manager)
    if not ffmpeg_path:
        return []
    if ffmpeg_path in _HW_ENCODER_CACHE:
        return _HW_ENCODER_CACHE[ffmpeg_path]
    try:
        async with asyncio.timeout(5):
            proc = await asyncio.create_subprocess_exec(
                ffmpeg_path,
                "-hide_banner",
                "-encoders",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
            )
            stdout, _ = await proc.communicate()
    except (OSError, TimeoutError):
        return []
    output = (stdout or b"").decode("utf-8", errors="replace")
    found = [enc for enc in _HW_CANDIDATES if re.search(rf"\b{enc}\b", output)]
    _HW_ENCODER_CACHE[ffmpeg_path] = found
    return found


def _video_encoder_args(
    encoder: str,
    quality: str,
    preset_id: str,
) -> list[str]:
    """为所选视频编码器与画质档位构造参数。"""
    if encoder == "prores_ks":
        return ["-c:v", "prores_ks", "-profile:v", "1" if quality != "high" else "2", "-vendor", "apl0", "-pix_fmt", "yuv422p10le"]

    crf_map = {
        "ae_mp4": {"high": "16", "balanced": "20", "compact": "24"},
        "smart_mp4": {"high": "17", "balanced": "20", "compact": "24"},
        "web_mp4": {"high": "19", "balanced": "23", "compact": "27"},
    }.get(preset_id, {"high": "18", "balanced": "22", "compact": "26"})
    val = crf_map.get(quality, "20")

    if encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", val, "-pix_fmt", "yuv420p"]
    if encoder == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "medium", "-global_quality", val, "-pix_fmt", "nv12"]
    if encoder == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", val, "-qp_p", val, "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", val, "-pix_fmt", "yuv420p"]


def _build_ffmpeg_args(
    source: Path,
    temp_output: Path,
    preset_id: str,
    probe: MediaProbeResponse,
    *,
    encoder: str,
    fps: int | None,
    quality: str,
    resolution: str,
    audio_format: str | None,
) -> list[str]:
    """构造无 shell 注入风险的完整 FFmpeg 转换参数列表。"""
    preset = PRESET_MAP[preset_id]
    args = [
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-progress",
        "pipe:1",
        "-nostats",
        "-y",
        "-i",
        str(source),
    ]

    if preset.audio_only:
        if not probe.has_audio:
            raise EngineError("源文件不包含音频轨道，无法执行音频导出")
        fmt = audio_format or ("wav" if preset_id == "audio_wav" else "flac")
        acodec, _ = _AUDIO_TARGET_CODECS[fmt]
        args += ["-vn", "-map", "0:a:0", "-c:a", acodec]
        if fmt == "wav":
            args += ["-ar", "48000"]
        elif fmt == "mp3":
            args += ["-b:a", "320k"]
        elif fmt == "m4a":
            args += ["-b:a", "256k"]
        elif fmt == "opus":
            args += ["-b:a", "192k"]
        args.append(str(temp_output))
        return args

    if not probe.has_video:
        raise EngineError("源文件不包含视频轨道，请选择音频输出预设")

    args += ["-map", "0:v:0", "-map", "0:a?"]

    can_smart_copy = (
        preset_id == "smart_mp4"
        and probe.video_codec.casefold() in {"h264", "avc1"}
        and not probe.is_vfr
        and (not probe.pixel_format or probe.pixel_format.casefold() in {"yuv420p", "yuvj420p"})
        and fps is None
        and resolution == "original"
    )

    if can_smart_copy:
        args += ["-c:v", "copy"]
    else:
        filters: list[str] = []
        if resolution == "1080p":
            filters.append("scale=-2:min(1080\\,ih)")
        elif resolution == "720p":
            filters.append("scale=-2:min(720\\,ih)")
        else:
            filters.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
        if filters:
            args += ["-vf", ",".join(filters)]
        if fps is not None:
            args += ["-r", str(fps), "-fps_mode", "cfr"]
        elif preset_id in {"ae_mp4", "ae_prores", "smart_mp4"}:
            args += ["-fps_mode", "cfr"]
        args += _video_encoder_args(encoder, quality, preset_id)

    if preset_id == "ae_prores":
        if probe.has_audio:
            args += ["-c:a", "pcm_s16le", "-ar", "48000"]
    else:
        if probe.has_audio:
            if can_smart_copy and probe.audio_codec.casefold() == "aac":
                args += ["-c:a", "copy"]
            else:
                bitrate = "192k" if preset_id == "web_mp4" else "256k"
                args += ["-c:a", "aac", "-b:a", bitrate, "-ar", "48000"]
        args += ["-movflags", "+faststart"]

    args.append(str(temp_output))
    return args


async def _run_ffmpeg_once(
    ffmpeg_path: str,
    ffmpeg_args: list[str],
    duration: float | None,
    label: str,
    on_progress: ProgressCallback | None,
    cancel_event: asyncio.Event | None,
) -> tuple[bool, str]:
    """执行单次 FFmpeg 进程，实时解析 -progress pipe:1 并支持取消回收。"""
    proc = await asyncio.create_subprocess_exec(
        ffmpeg_path,
        *ffmpeg_args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=_NO_WINDOW,
    )
    last_emit = 0.0
    out_time_us = 0
    speed_text = ""

    async def read_progress() -> None:
        nonlocal last_emit, out_time_us, speed_text
        if proc.stdout is None:
            return
        while line_bytes := await proc.stdout.readline():
            if cancel_event is not None and cancel_event.is_set():
                proc.kill()
                break
            line = line_bytes.decode("utf-8", errors="replace").strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            if key == "out_time_us" and val.isdigit():
                out_time_us = int(val)
            elif key == "speed":
                speed_text = val.strip()
            elif key == "progress":
                now = monotonic()
                if val == "end" or now - last_emit >= 0.25:
                    last_emit = now
                    pct: float | None = None
                    eta: int | None = None
                    elapsed_sec = out_time_us / 1_000_000
                    if duration and duration > 0:
                        pct = min(99.5 if val != "end" else 100.0, (elapsed_sec / duration) * 100.0)
                        if speed_text.endswith("x"):
                            try:
                                spd = float(speed_text[:-1])
                                if spd > 0:
                                    eta = max(0, int((duration - elapsed_sec) / spd))
                            except ValueError:
                                pass
                    detail = label if not speed_text else f"{label} · {speed_text}"
                    if on_progress is not None:
                        await on_progress(ProgressUpdate(progress=pct, eta_seconds=eta, detail_text=detail))

    async def watch_cancel() -> None:
        if cancel_event is None:
            return
        await cancel_event.wait()
        if proc.returncode is None:
            proc.kill()

    cancel_task = asyncio.create_task(watch_cancel())
    stderr_task = asyncio.create_task(proc.stderr.read()) if proc.stderr is not None else None
    try:
        await read_progress()
        await proc.wait()
        err_bytes = await stderr_task if stderr_task is not None else b""
    except BaseException:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise
    finally:
        cancel_task.cancel()
        await asyncio.gather(cancel_task, return_exceptions=True)

    if cancel_event is not None and cancel_event.is_set():
        raise asyncio.CancelledError

    err_msg = (err_bytes or b"").decode("utf-8", errors="replace").strip()
    return proc.returncode == 0, err_msg


async def run_ffmpeg_convert(
    source: Path,
    output: Path,
    preset_id: str,
    *,
    engine_manager: "EngineManager | None" = None,
    hw_accel: str = "auto",
    fps: int | None = None,
    quality: str = "high",
    resolution: str = "original",
    audio_format: str | None = None,
    on_progress: ProgressCallback | None = None,
    cancel_event: asyncio.Event | None = None,
) -> Path:
    """执行媒体格式转换，先写同目录隐藏临时文件再原子落盘，硬件编码异常自动降级 CPU。"""
    if preset_id not in PRESET_MAP:
        raise EngineError(f"不支持的转换预设：{preset_id}")
    ffmpeg_path, _ = resolve_ffmpeg_tools(engine_manager)
    if not ffmpeg_path:
        raise EngineError(
            "需要 FFmpeg 才能进行格式转换，请在「设置 → 核心引擎池」安装 FFmpeg 后重试",
            error_code="ENGINE_MISSING",
            recovery_action="open_settings:engines",
        )

    probe = await probe_media(source, engine_manager)
    output.parent.mkdir(parents=True, exist_ok=True)
    temp_output = output.parent / f".edpart.{sanitize_filename(output.stem)}{output.suffix}"
    preset = PRESET_MAP[preset_id]

    if preset_id == "ae_prores":
        encoders_to_try = ["prores_ks"]
    elif preset.audio_only:
        encoders_to_try = ["audio"]
    elif hw_accel == "cpu":
        encoders_to_try = ["libx264"]
    elif hw_accel in _HW_CANDIDATES:
        encoders_to_try = [hw_accel]
    else:
        detected = await detect_hw_encoders(engine_manager)
        encoders_to_try = [*detected[:1], "libx264"] if detected else ["libx264"]

    last_error = ""
    try:
        for idx, encoder in enumerate(encoders_to_try):
            temp_output.unlink(missing_ok=True)
            args = _build_ffmpeg_args(
                source,
                temp_output,
                preset_id,
                probe,
                encoder=encoder,
                fps=fps,
                quality=quality,
                resolution=resolution,
                audio_format=audio_format,
            )
            label = f"正在转换 · {preset.name}"
            if encoder in _HW_CANDIDATES:
                label += f" ({encoder.removeprefix('h264_').upper()})"
            ok, err_msg = await _run_ffmpeg_once(
                ffmpeg_path, args, probe.duration_seconds, label, on_progress, cancel_event
            )
            if ok and temp_output.is_file() and temp_output.stat().st_size > 0:
                temp_output.replace(output)
                if on_progress is not None:
                    await on_progress(
                        ProgressUpdate(
                            progress=100.0,
                            speed_bps=0.0,
                            downloaded_bytes=output.stat().st_size,
                            total_bytes=output.stat().st_size,
                            detail_text=f"已完成 · {output.name}",
                        )
                    )
                return output
            last_error = err_msg or "FFmpeg 返回非零退出码"
            if idx + 1 < len(encoders_to_try):
                continue
        raise EngineError(f"格式转换失败：{last_error[-400:]}")
    except BaseException:
        temp_output.unlink(missing_ok=True)
        raise
