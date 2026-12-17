"""覆盖媒体编码探测、AE/PR 兼容性诊断、FFmpeg 转码预设及任务路由的单元测试。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.config import Settings
from app.core.converter import (
    _build_ffmpeg_args,
    _probe_from_ffmpeg_stderr,
    build_convert_output_path,
    diagnose_ae_compatibility,
    probe_media,
    run_ffmpeg_convert,
    validate_media_source,
)
from app.core.models import AppSettings, DownloadTask, EngineType, MediaCategory, TaskStatus
from app.core.postprocessor import PostProcessorPipeline
from app.main import create_app
from test_core_api import open_api, set_download_settings, wait_for_task


def test_ae_compatibility_diagnosis_detects_youtube_issues():
    ok, issues, rec = diagnose_ae_compatibility(
        container="mp4",
        has_video=True,
        has_audio=True,
        video_codec="av1",
        audio_codec="opus",
        pixel_format="yuv420p",
        is_vfr=True,
    )
    assert not ok and rec == "ae_mp4"
    assert any("AV1" in item for item in issues)
    assert any("Opus" in item for item in issues)
    assert any("VFR" in item for item in issues)

    ok2, issues2, _ = diagnose_ae_compatibility(
        container="mp4",
        has_video=True,
        has_audio=True,
        video_codec="h264",
        audio_codec="aac",
        pixel_format="yuv420p",
        is_vfr=False,
    )
    assert ok2 and issues2 == []


def test_validate_source_and_output_path_guards(tmp_path):
    bad_exe = tmp_path / "payload.exe"
    bad_exe.write_bytes(b"MZ")
    with pytest.raises(ValueError, match="不允许处理可执行"):
        validate_media_source(str(bad_exe))

    with pytest.raises(ValueError, match="上级目录"):
        validate_media_source(str(tmp_path / ".." / "secret.mp4"))

    src = tmp_path / "demo video.mp4"
    src.write_bytes(b"video")
    out1 = build_convert_output_path(src, "ae_mp4", same_dir=True)
    assert out1 == tmp_path / "demo video_ae.mp4"
    out1.write_bytes(b"done")
    out2 = build_convert_output_path(src, "ae_mp4", same_dir=True)
    assert out2 == tmp_path / "demo video_ae (2).mp4"


def test_probe_ffmpeg_stderr_fallback_and_smart_copy_args(tmp_path):
    sample = tmp_path / "clip.mkv"
    sample.write_bytes(b"fake")
    stderr_sample = (
        "  Duration: 00:01:30.50, start: 0.000000\n"
        "  Stream #0:0: Video: h264 (High), yuv420p, 1920x1080, 60 fps\n"
        "  Stream #0:1: Audio: opus, 48000 Hz, stereo, fltp\n"
    )
    probed = _probe_from_ffmpeg_stderr(sample, 4, "mkv", stderr_sample)
    assert probed.has_video and probed.video_codec == "h264" and probed.width == 1920
    assert probed.has_audio and probed.audio_codec == "opus"
    assert not probed.ae_compatible and probed.recommended_preset == "smart_mp4"

    # smart_mp4 检测到 H.264 + yuv420p + CFR + opus 音频时，视频直拷且只重编音频
    args = _build_ffmpeg_args(
        sample,
        tmp_path / "out.mp4",
        "smart_mp4",
        probed,
        encoder="libx264",
        fps=None,
        quality="high",
        resolution="original",
        audio_format=None,
    )
    assert args[args.index("-c:v") + 1] == "copy"
    assert args[args.index("-c:a") + 1] == "aac"

    prores_args = _build_ffmpeg_args(
        sample,
        tmp_path / "out.mov",
        "ae_prores",
        probed,
        encoder="prores_ks",
        fps=30,
        quality="balanced",
        resolution="1080p",
        audio_format=None,
    )
    assert "prores_ks" in prores_args and "pcm_s16le" in prores_args and "30" in prores_args


@pytest.mark.asyncio
async def test_probe_media_json_and_run_ffmpeg_hw_fallback(tmp_path, monkeypatch):
    src = tmp_path / "ytb_av1.mp4"
    src.write_bytes(b"0" * 1024)
    out = tmp_path / "ytb_av1_ae.mp4"

    monkeypatch.setattr("app.core.converter.resolve_ffmpeg_tools", lambda _mgr=None: ("/usr/bin/ffmpeg", "/usr/bin/ffprobe"))

    probe_json = json.dumps({
        "format": {"duration": "20.0"},
        "streams": [
            {"codec_type": "video", "codec_name": "av1", "width": 1920, "height": 1080,
             "pix_fmt": "yuv420p", "r_frame_rate": "60/1", "avg_frame_rate": "58/1"},
            {"codec_type": "audio", "codec_name": "opus", "sample_rate": "48000", "channels": 2},
        ],
    }).encode("utf-8")

    class FakeProc:
        def __init__(self, rc, stdout=b"", stderr=b""):
            self.returncode = rc
            self._stdout = stdout
            self._stderr = stderr

        async def communicate(self):
            return self._stdout, self._stderr

    async def fake_exec(*args, **kwargs):
        if args[0].endswith("ffprobe"):
            return FakeProc(0, stdout=probe_json)
        return FakeProc(0, stdout=b" V..... h264_nvenc\n")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    probed = await probe_media(src)
    assert probed.ae_issues and probed.is_vfr and probed.recommended_preset == "ae_mp4"

    calls: list[list[str]] = []
    progress_updates = []

    async def fake_once(ffmpeg_path, ffmpeg_args, duration, label, on_progress, cancel_event):
        calls.append(ffmpeg_args)
        if "h264_nvenc" in ffmpeg_args:
            return False, "nvenc init error"
        if on_progress:
            from app.engines.base import ProgressUpdate
            await on_progress(ProgressUpdate(progress=50.0, detail_text=label))
        temp_file = Path(ffmpeg_args[-1])
        temp_file.write_bytes(b"converted-mp4")
        return True, ""

    monkeypatch.setattr("app.core.converter._run_ffmpeg_once", fake_once)
    monkeypatch.setattr("app.core.converter.detect_hw_encoders", AsyncMock(return_value=["h264_nvenc"]))

    async def collect(upd):
        progress_updates.append(upd)

    final_path = await run_ffmpeg_convert(src, out, "ae_mp4", hw_accel="auto", on_progress=collect)
    assert final_path == out and out.read_bytes() == b"converted-mp4"
    assert len(calls) == 2 and "h264_nvenc" in calls[0] and "libx264" in calls[1]
    assert progress_updates[-1].progress == 100.0


@pytest.mark.asyncio
async def test_convert_api_endpoints_and_postprocessor_convert_preset(tmp_path, monkeypatch):
    src = tmp_path / "source_clip.mp4"
    src.write_bytes(b"raw-ytb-data")

    monkeypatch.setattr("app.core.converter.resolve_ffmpeg_tools", lambda _mgr=None: ("/usr/bin/ffmpeg", "/usr/bin/ffprobe"))
    monkeypatch.setattr("app.core.converter.detect_hw_encoders", AsyncMock(return_value=["h264_nvenc"]))

    from app.core.models import MediaProbeResponse

    async def fake_probe(path: Path, _mgr=None):
        return MediaProbeResponse(
            path=str(path),
            filename=path.name,
            container="mp4",
            size_bytes=path.stat().st_size,
            duration_seconds=10.0,
            duration_text="00:10",
            has_video=True,
            has_audio=True,
            video_codec="av1",
            width=1920,
            height=1080,
            fps=60.0,
            fps_text="60 fps",
            is_vfr=False,
            pixel_format="yuv420p",
            audio_codec="opus",
            ae_compatible=False,
            ae_issues=["视频为 AV1 编码"],
            recommended_preset="ae_mp4",
        )

    async def fake_convert(source: Path, output: Path, preset_id: str, **kwargs):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"h264-ae-ready")
        if cb := kwargs.get("on_progress"):
            from app.engines.base import ProgressUpdate
            await cb(ProgressUpdate(progress=100.0, downloaded_bytes=13, total_bytes=13, detail_text="完成"))
        return output

    monkeypatch.setattr("app.api.convert_routes.probe_media", fake_probe)
    monkeypatch.setattr("app.core.converter.probe_media", fake_probe)
    monkeypatch.setattr("app.engines.ffmpeg_engine.run_ffmpeg_convert", fake_convert)
    monkeypatch.setattr("app.core.postprocessor.run_ffmpeg_convert", fake_convert)
    monkeypatch.setattr("app.engines.ffmpeg_engine.resolve_ffmpeg_tools", lambda _mgr=None: ("/usr/bin/ffmpeg", None))

    config = Settings(data_dir=tmp_path / "data", session_token="")
    async with open_api(create_app(config)) as api:
        await set_download_settings(api, config)
        presets_res = (await api.get("/api/convert/presets")).raise_for_status().json()
        assert presets_res["ffmpeg_available"] is True
        assert any(p["id"] == "ae_mp4" for p in presets_res["presets"])

        probe_res = (await api.post("/api/convert/probe", json={"path": str(src)})).raise_for_status().json()
        assert probe_res["recommended_preset"] == "ae_mp4" and not probe_res["ae_compatible"]

        created = (await api.post("/api/convert/tasks", json={
            "items": [{"source_path": str(src), "title": "转换测试"}],
            "preset": "ae_mp4",
            "same_dir": True,
        })).raise_for_status().json()
        assert created["count"] == 1
        done = await wait_for_task(api, created["tasks"][0]["id"], "completed")
        expected_out = tmp_path / "source_clip_ae.mp4"
        assert Path(done["save_path"]) == expected_out and expected_out.read_bytes() == b"h264-ae-ready"

    # 验证 PostProcessorPipeline 在携带 convert_preset 时自动转码并归档
    dl_root = tmp_path / "dl"
    dl_root.mkdir()
    raw_dl = dl_root / "ytb_raw.mp4"
    raw_dl.write_bytes(b"av1-stream")
    pipeline = PostProcessorPipeline()
    task = DownloadTask(
        id="tsk-stream-1",
        title="YouTube 演示",
        category=MediaCategory.STREAMING,
        provider="youtube",
        engine=EngineType.YTDLP,
        status=TaskStatus.POSTPROCESSING,
        created_at="2026-12-17T00:00:00Z",
        updated_at="2026-12-17T00:00:00Z",
    )
    archived = await pipeline.run(
        task,
        raw_dl,
        {"convert_preset": "ae_mp4", "author": "Tester"},
        AppSettings(download_dir=str(dl_root)),
    )
    assert isinstance(archived, Path) and archived.name == "ytb_raw_ae.mp4" and archived.read_bytes() == b"h264-ae-ready"
