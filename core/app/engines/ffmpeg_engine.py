"""基于本地 FFmpeg 的格式转换与剪辑兼容重封装引擎适配器。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from app.core.converter import build_convert_output_path, resolve_ffmpeg_tools, run_ffmpeg_convert, validate_media_source
from app.core.models import AppSettings, DownloadTask, EngineStatus, EngineType
from app.engines.base import EngineError, ProgressCallback
from app.engines.manager import ManagedEngine


class FfmpegEngine(ManagedEngine):
    """承接队列化本地格式转换任务，支持取消回收与实时进度报告。"""

    name = "ffmpeg"
    engine_type = EngineType.FFMPEG

    async def is_available(self) -> bool:
        """探测 FFmpeg 是否已安装到引擎目录或系统 PATH。"""
        ffmpeg_path, _ = resolve_ffmpeg_tools(self.manager)
        return ffmpeg_path is not None

    async def get_status(self) -> EngineStatus:
        """复用意大利版/标准引擎池二进制检测返回 FFmpeg 状态。"""
        return await self.manager.binary_status("ffmpeg")

    async def download(
        self,
        task: DownloadTask,
        payload: dict[str, Any],
        options: dict[str, Any],
        settings: AppSettings,
        on_progress: ProgressCallback,
        cancel_event: asyncio.Event,
        pause_event: asyncio.Event,
    ) -> Path:
        """执行队列化的格式转换任务，支持取消并保持原文件不被覆盖。"""
        if pause_event.is_set() or cancel_event.is_set():
            raise asyncio.CancelledError

        stop_event = asyncio.Event()

        async def bridge_stop() -> None:
            waiters = [
                asyncio.create_task(cancel_event.wait()),
                asyncio.create_task(pause_event.wait()),
            ]
            try:
                _, pending = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
                stop_event.set()
                for item in pending:
                    item.cancel()
            except asyncio.CancelledError:
                for item in waiters:
                    item.cancel()
                raise

        async def execute() -> Path:
            source = validate_media_source(str(payload.get("source_path") or ""))
            preset_id = str(options.get("preset") or payload.get("preset") or "ae_mp4")
            same_dir = bool(options.get("same_dir", True))
            output_dir = options.get("output_dir")
            audio_format = options.get("audio_format")
            target = build_convert_output_path(
                source,
                preset_id,
                same_dir=same_dir,
                output_dir=str(output_dir) if output_dir else None,
                default_download_dir=settings.download_dir,
                audio_format=str(audio_format) if audio_format else None,
            )
            watcher = asyncio.create_task(bridge_stop())
            try:
                return await run_ffmpeg_convert(
                    source,
                    target,
                    preset_id,
                    engine_manager=self.manager,
                    hw_accel=str(options.get("hw_accel") or "auto"),
                    fps=int(options["fps"]) if options.get("fps") in {24, 30, 60} else None,
                    quality=str(options.get("quality") or "high"),
                    resolution=str(options.get("resolution") or "original"),
                    audio_format=str(audio_format) if audio_format else None,
                    on_progress=on_progress,
                    cancel_event=stop_event,
                )
            except FileNotFoundError as exc:
                raise EngineError(str(exc), error_code="FILE_NOT_FOUND") from exc
            except ValueError as exc:
                raise EngineError(str(exc), error_code="VALIDATION_ERROR") from exc
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

        return await self._run(task.id, cancel_event, pause_event, execute)
