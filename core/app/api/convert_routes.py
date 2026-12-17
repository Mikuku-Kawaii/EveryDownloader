"""本地媒体探测与 FFmpeg 格式转换任务接口。"""

from fastapi import APIRouter, Depends

from app.api.deps import ApiError, Services, require_token
from app.core.converter import (
    CONVERT_PRESETS,
    PRESET_MAP,
    detect_hw_encoders,
    probe_media,
    resolve_ffmpeg_tools,
    validate_media_source,
    validate_output_directory,
)
from app.core.models import (
    ConvertPresetsResponse,
    CreateConvertTasksRequest,
    CreateConvertTasksResponse,
    CreateTaskRequest,
    EngineType,
    MediaCategory,
    MediaProbeRequest,
    MediaProbeResponse,
)
from app.engines.base import EngineError
from pathlib import Path

convert_router = APIRouter(prefix="/api/convert", tags=["convert"], dependencies=[Depends(require_token)])


@convert_router.get("/presets")
async def get_convert_presets(services: Services) -> ConvertPresetsResponse:
    """返回内置格式转换预设与本机 FFmpeg / 硬件编码能力。"""
    ffmpeg_path, ffprobe_path = resolve_ffmpeg_tools(services.engine_manager)
    hw_encoders = await detect_hw_encoders(services.engine_manager) if ffmpeg_path else []
    return ConvertPresetsResponse(
        ffmpeg_available=ffmpeg_path is not None,
        ffprobe_available=ffprobe_path is not None,
        hw_encoders=hw_encoders,
        presets=list(CONVERT_PRESETS),
    )


@convert_router.post("/probe")
async def probe_local_media(body: MediaProbeRequest, services: Services) -> MediaProbeResponse:
    """探测本地音视频文件的编码格式并诊断剪辑软件兼容性。"""
    try:
        path = validate_media_source(body.path)
        return await probe_media(path, services.engine_manager)
    except FileNotFoundError as exc:
        raise ApiError(404, "FILE_NOT_FOUND", str(exc)) from exc
    except ValueError as exc:
        raise ApiError(422, "VALIDATION_ERROR", str(exc)) from exc
    except EngineError as exc:
        code = exc.error_code or "PROBE_FAILED"
        status = 503 if code == "ENGINE_MISSING" else 422
        raise ApiError(status, code, str(exc)) from exc


@convert_router.post("/tasks", status_code=201)
async def create_convert_tasks(
    body: CreateConvertTasksRequest, services: Services
) -> CreateConvertTasksResponse:
    """批量校验源文件并提交 FFmpeg 格式转换任务到统一任务调度队列。"""
    preset = PRESET_MAP.get(body.preset)
    if preset is None:
        raise ApiError(422, "VALIDATION_ERROR", f"不支持的转换预设：{body.preset}")
    if not body.same_dir and body.output_dir:
        try:
            validate_output_directory(Path(body.output_dir))
        except ValueError as exc:
            raise ApiError(422, "VALIDATION_ERROR", str(exc)) from exc

    tasks = []
    for item in body.items:
        try:
            source = validate_media_source(item.source_path)
        except FileNotFoundError as exc:
            raise ApiError(404, "FILE_NOT_FOUND", str(exc)) from exc
        except ValueError as exc:
            raise ApiError(422, "VALIDATION_ERROR", str(exc)) from exc

        display_title = item.title.strip() or f"{source.stem} [{preset.name}]"
        request = CreateTaskRequest(
            title=display_title,
            category=MediaCategory.CONVERT,
            provider="local_convert",
            engine=EngineType.FFMPEG,
            engine_badge=f"FFmpeg · {preset.name}",
            payload={
                "source_path": str(source),
                "preset": preset.id,
            },
            options={
                "preset": preset.id,
                "hw_accel": body.hw_accel,
                "fps": body.fps,
                "quality": body.quality,
                "resolution": body.resolution,
                "audio_format": body.audio_format,
                "output_dir": body.output_dir,
                "same_dir": body.same_dir,
            },
        )
        tasks.append(await services.orchestrator.create_task(request))
    return CreateConvertTasksResponse(tasks=tasks, count=len(tasks))
