"""下载完成后的字幕绑定、音频标签、FFmpeg 处理和分类归档。"""

import asyncio
import filecmp
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from app.config import safe_join, sanitize_filename
from app.core.audio_tagger import AUDIO_TYPES, AudioTagger, find_cover
from app.core.converter import PRESET_MAP, build_convert_output_path, run_ffmpeg_convert
from app.core.models import AppSettings, DownloadTask, MediaCategory
from app.core.organizer import VIDEO_TYPES, MediaOrganizer, checked_source, media_files
from app.core.subtitle_binder import MAX_SUBTITLE_BYTES, SUBTITLE_TYPES, SubtitleBinder
from app.db import Database
from app.engines.base import ProgressCallback, ProgressUpdate
from app.providers.base import build_http_client

if TYPE_CHECKING:
    from app.engines.manager import EngineManager


@dataclass(frozen=True)
class ArchivedMovie:
    """正片已归档，另附所选字幕未能绑定的原因。"""

    path: Path
    detail_text: str


def _local_file(value: str, base: Path, root: Path) -> Path:
    """解析本地附件，仅接收下载根目录内的现有文件。"""
    path = Path(value)
    result = checked_source(root, path if path.is_absolute() else safe_join(base, value))
    if not result.is_file():
        raise ValueError("本地附件必须是文件")
    return result


async def _file_io(function, *args, **kwargs):
    """取消时等待文件操作退出，再释放其占用的临时目录。"""
    worker = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        try:
            await worker
        finally:
            raise


class PostProcessorPipeline:
    """可直接注入 TaskOrchestrator 的异步后处理器。"""

    def __init__(self, db: Database | None = None, engine_manager: "EngineManager | None" = None) -> None:
        self.db = db
        self.engine_manager = engine_manager
        self.binder = SubtitleBinder()
        self.tagger = AudioTagger()
        self.organizer = MediaOrganizer()

    async def _record_archived(
        self, task_id: str, created: list[Path], referenced: list[Path] | None = None
    ) -> None:
        """分别登记独占新建与复用引用的归档文件清单，并标记已完成产物清单跟踪。"""
        if self.db is not None:
            if created:
                await self.db.add_task_artifacts(task_id, created, "archived")
            if referenced:
                await self.db.add_task_artifacts(task_id, referenced, "referenced")
            await self.db.mark_task_artifacts_tracked(task_id)

    async def run(
        self, task: DownloadTask, downloaded_path: Path, options: dict, settings: AppSettings,
        on_progress: ProgressCallback | None = None,
    ) -> Path | ArchivedMovie:
        """处理单文件或整棵下载树，以现有进度模型报告处理步骤。"""
        root = Path(settings.download_dir)
        if task.category == MediaCategory.CONVERT:
            converted = downloaded_path.resolve()
            if self.db is not None and converted.is_file():
                await self._record_archived(task.id, [converted], [])
            return converted
        source = checked_source(root, downloaded_path)
        if on_progress:
            await on_progress(ProgressUpdate(detail_text="正在处理并归档媒体"))
        if task.category == "movie" and options.get("auto_bind_subtitle", True):
            movie = await self._movie_subtitles(task, source, options, settings)
            if movie is not None:
                return movie
        convert_preset = str(options.get("convert_preset") or "")
        if convert_preset in PRESET_MAP:
            return await self._convert_and_archive(task, source, convert_preset, options, settings, on_progress)
        streaming = task.category == "streaming" or (
            task.subtype == "asmr" and options.get("route_to_asmr")
        )
        if streaming and any(options.get(key) for key in (
            "audio_only", "audio_path", "mux", "transcode", "output_format"
        )):
            reserved: list[Path] = []
            try:
                result, created, referenced = await self._stream(
                    task, source, options, settings, reserve_paths=reserved
                )
                await self._record_archived(task.id, created, referenced)
                return result
            finally:
                self.organizer.release_inflight_refs(reserved)
        if task.category == "audio" and task.subtype != "asmr" and options.get("auto_tag", True):
            reserved = []
            try:
                result, created, referenced = await _file_io(
                    self._album, task, source, options, settings, reserve_paths=reserved
                )
                await self._record_archived(task.id, created, referenced)
                return result
            finally:
                self.organizer.release_inflight_refs(reserved)
        reserved = []
        try:
            result, created, referenced = await _file_io(
                self.organizer.organize_with_ownership,
                task, source, options, settings, reserve_paths=reserved,
            )
            await self._record_archived(task.id, created, referenced)
            if task.category == "cloud" and options.get("game_id") and self.db is not None:
                from app.core.game_archive import process_archives
                from app.core.games import GameArchive
                key = options["game_id"]
                extract = options.get("game_extract") is True
                password = await self.db.games.secret(key) if extract else ""
                if extract and on_progress:
                    await on_progress(ProgressUpdate(detail_text="正在检查并解压游戏文件"))
                expanded, note = await _file_io(process_archives, result, extract, password)
                if expanded:
                    await self._record_archived(task.id, expanded)
                parts = result.relative_to(root.resolve()).parts
                folder = root.resolve().joinpath(*parts[:2])
                method = "授权取链" if task.provider == "letmoe" else "直链" if task.provider in ("games", "key") else "网盘"
                archive = GameArchive(folder=str(folder.joinpath(*parts[2:4])), kind=parts[2],
                                      provider=task.engine_badge or task.provider, method=method)
                await self.db.games.archived(key, folder, note, task.id, archive)
            return result
        finally:
            self.organizer.release_inflight_refs(reserved)

    async def _convert_and_archive(
        self,
        task: DownloadTask,
        source: Path,
        preset_id: str,
        options: dict,
        settings: AppSettings,
        on_progress: ProgressCallback | None,
    ) -> Path:
        """对刚下载完成的主媒体执行剪辑兼容格式转换后按规范归档。"""
        root = Path(settings.download_dir)
        base = source if source.is_dir() else source.parent
        files = await asyncio.to_thread(lambda: list(media_files(source)))
        videos = [file for file in files if file.suffix.lower() in VIDEO_TYPES]
        targets = videos if videos else ([source] if source.is_file() else [])
        if not targets:
            raise ValueError("未找到可执行格式转换的主媒体文件")

        with TemporaryDirectory(dir=root) as scratch:
            scratch_path = Path(scratch)
            companions: dict[Path, Path] = {}
            converted_single: Path | None = None
            for media in targets:
                preset = PRESET_MAP[preset_id]
                out_name = f"{sanitize_filename(media.stem)}{preset.suffix}.{preset.container}"
                staged_out = safe_join(scratch_path, out_name)
                await run_ffmpeg_convert(
                    media,
                    staged_out,
                    preset_id,
                    engine_manager=self.engine_manager,
                    on_progress=on_progress,
                )
                if source.is_file():
                    converted_single = staged_out
                else:
                    rel = media.relative_to(base).with_name(staged_out.name)
                    staged_rel = safe_join(scratch_path, *(sanitize_filename(p) for p in rel.parts))
                    staged_rel.parent.mkdir(parents=True, exist_ok=True)
                    if staged_out != staged_rel:
                        staged_out.replace(staged_rel)
                    companions[media] = staged_rel

            directory = self.organizer.directory(task, source, options, settings)
            directory.mkdir(parents=True, exist_ok=True)
            reserved: list[Path] = []
            created_files: list[Path] = []
            referenced_files: list[Path] = []
            try:
                if converted_single is not None:
                    dest = safe_join(directory, converted_single.name)
                    path, created = await _file_io(
                        self.organizer.archive_file_status, converted_single, dest, reserve_paths=reserved
                    )
                    (created_files if created else referenced_files).append(path)
                    await self._record_archived(task.id, created_files, referenced_files)
                    return path

                for item in files:
                    actual = companions.get(item, item)
                    rel = item.relative_to(base).with_name(actual.name)
                    dest = safe_join(directory, *(sanitize_filename(p) for p in rel.parts))
                    path, created = await _file_io(
                        self.organizer.archive_file_status, actual, dest, reserve_paths=reserved
                    )
                    (created_files if created else referenced_files).append(path)
                await self._record_archived(task.id, created_files, referenced_files)
                return directory
            finally:
                self.organizer.release_inflight_refs(reserved)

    async def _movie_subtitles(
        self, task: DownloadTask, source: Path, options: dict, settings: AppSettings
    ) -> Path | ArchivedMovie | None:
        """从任务选项或原始提交载荷取得字幕，绑定后与正片一同归档。"""
        info = options.get("subtitle") or {}
        if not info and self.db and options.get("auto_bind_subtitle"):
            payload, _ = await self.db.get_task_inputs(task.id)
            info = payload.get("subtitle") or {}
        url = info.get("download_url") or options.get("subtitle_url")
        local = info.get("path") or options.get("subtitle_path")
        if info and not local and (not url or info.get("requires_manual_verify")):
            # 旧版本会将仅供展示的在线字幕也加入下载任务。
            reserved: list[Path] = []
            try:
                archive, created, referenced = await _file_io(
                    self.organizer.organize_with_ownership,
                    task, source, options, settings, reserve_paths=reserved,
                )
                await self._record_archived(task.id, created, referenced)
            finally:
                self.organizer.release_inflight_refs(reserved)
            reason = "需要人工验证" if info.get("requires_manual_verify") else "没有下载地址"
            return ArchivedMovie(archive, f"正片已归档，所选字幕{reason}，未绑定外挂字幕")
        if not (url or local or options.get("auto_bind_subtitle")):
            return
        files = await asyncio.to_thread(lambda: list(media_files(source)))
        videos = [file for file in files if file.suffix.lower() in VIDEO_TYPES]
        if not videos:
            raise ValueError("没有找到可绑定字幕的主视频")
        video = max(videos, key=lambda path: path.stat().st_size)
        root = Path(settings.download_dir)
        lang = options.get("subtitle_lang") or info.get("language") or "zh"
        if re.search("[简繁中双雙英]", lang):
            lang = "en" if lang in ("英文", "英语") else "zh"
        with TemporaryDirectory(dir=root) as scratch:
            if local:
                subtitle = _local_file(local, video.parent, root)
            elif url:
                subtitle = await self._fetch_subtitle(url, info, Path(scratch), settings)
            else:
                candidates = [p for p in files if p.suffix.lower() in SUBTITLE_TYPES | {".zip"}]
                # 再次处理时忽略前一次生成的同名副本，继续从原字幕读取。
                originals = [p for p in candidates if p.parent != video.parent
                             or p.stem.casefold() != f"{video.stem}.{sanitize_filename(lang)}".casefold()]
                candidates = originals or candidates
                if len(candidates) != 1:
                    raise ValueError("缺少选定的字幕文件或下载地址，请重新选择字幕")
                subtitle = candidates[0]
            bound = await _file_io(self.binder.bind, video, subtitle, lang, output_dir=Path(scratch))
            companions = {}
            for track in bound:
                sibling = safe_join(video.parent, track.name)
                if sibling != subtitle:
                    await _file_io(self.organizer.archive_file, track, sibling)
                # 同名源字幕可能属于做种文件，归档时使用转换后的副本。
                companions[sibling] = track
            reserved = []
            try:
                archive, created, referenced = await _file_io(
                    self.organizer.organize_with_ownership,
                    task, source, options, settings, companions=companions, reserve_paths=reserved,
                )
                await self._record_archived(task.id, created, referenced)
            finally:
                self.organizer.release_inflight_refs(reserved)
            return archive

    @staticmethod
    async def _fetch_subtitle(url: str, info: dict, scratch: Path, settings: AppSettings) -> Path:
        """使用应用代理下载字幕包，识别人工验证响应及实际附件格式。"""
        if urlsplit(url).scheme not in {"http", "https"}:
            raise ValueError("字幕下载地址必须使用 HTTP 或 HTTPS")
        async with build_http_client(settings) as client, client.stream("GET", url) as response:
            if response.status_code in {401, 403, 429} or "text/html" in response.headers.get("content-type", ""):
                raise ValueError("字幕源限制访问，请检查 Cookie 或代理，或更换字幕源")
            response.raise_for_status()
            ext = Path(response.url.path).suffix.lower()
            if ext not in SUBTITLE_TYPES | {".zip"}:
                ext = "." + str(info.get("format", "")).lower().strip(".")
            target = safe_join(scratch, sanitize_filename("subtitle" + ext))
            with target.open("wb") as output:
                async for chunk in response.aiter_bytes():
                    if output.tell() + len(chunk) > MAX_SUBTITLE_BYTES:
                        raise ValueError("下载的字幕包超过大小限制")
                    output.write(chunk)
        return target

    def _album(
        self, task: DownloadTask, source: Path, options: dict, settings: AppSettings,
        *, reserve_paths: list[Path] | None = None,
    ) -> tuple[Path, list[Path], list[Path]]:
        """在独立副本写入标签，BT 做种文件始终保持原始字节，并返回新建与引用文件列表。"""
        directory = self.organizer.directory(task, source, options, settings)
        if source.is_dir() and directory.is_relative_to(source):
            raise ValueError("专辑归档目录不能位于源目录之内")
        root = source if source.is_dir() else source.parent
        album_cover = find_cover(root)
        files = list(media_files(source))
        if source.is_file() and album_cover and album_cover != source:
            files.append(album_cover)
        directory.mkdir(parents=True, exist_ok=True)
        created_files: list[Path] = []
        referenced_files: list[Path] = []
        with TemporaryDirectory(dir=settings.download_dir) as scratch:
            for file in files:
                target = safe_join(directory, *(sanitize_filename(p) for p in file.relative_to(root).parts))
                prepared = file
                if file.suffix.lower() in AUDIO_TYPES:
                    copy = safe_join(Path(scratch), sanitize_filename(file.name))
                    shutil.copyfile(file, copy)
                    tagged = self.tagger.tag(copy, options, cover=find_cover(file.parent) or album_cover,
                                             album_root=root)
                    if tagged and not filecmp.cmp(file, copy, shallow=False):
                        prepared = copy
                path, created = self.organizer.archive_file_status(prepared, target, reserve_paths=reserve_paths)
                (created_files if created else referenced_files).append(path)
                if file.suffix.lower() in AUDIO_TYPES:
                    # 归档可能是临时文件的硬链接，下首同名曲目必须创建新文件。
                    copy.unlink()
        result = directory if source.is_dir() else safe_join(directory, sanitize_filename(source.name))
        return result, created_files, referenced_files

    async def _stream(
        self, task: DownloadTask, source: Path, options: dict, settings: AppSettings,
        *, reserve_paths: list[Path] | None = None,
    ) -> tuple[Path, list[Path], list[Path]]:
        """处理分离的音视频或提取音轨，合集中的附属文件按原层次归档，并返回新建与引用文件列表。"""
        root = Path(settings.download_dir)
        base = source if source.is_dir() else source.parent
        files = await asyncio.to_thread(lambda: list(media_files(source)))
        directory = self.organizer.directory(task, source, options, settings)
        if source.is_dir() and directory.is_relative_to(source):
            raise ValueError("流媒体归档目录不能位于源目录之内")
        audio = _local_file(options["audio_path"], base, root) if options.get("audio_path") else None
        videos = [file for file in files if file.suffix.lower() in VIDEO_TYPES]
        if audio and len(videos) != 1:
            raise ValueError("指定的独立音轨需要匹配一个视频文件")
        pairs = {}
        if options.get("mux") or audio:
            if not videos:
                raise ValueError("缺少需要混流的视频文件")
            for video in videos:
                tracks = []
                if not audio:
                    for ext in sorted(AUDIO_TYPES | {".aac", ".wav", ".ogg"}):
                        track = video.with_suffix(ext)
                        if track.is_file():
                            tracks.append(checked_source(root, track))
                if not audio and len(tracks) != 1:
                    raise ValueError(f"无法确定 {video.name} 的独立音轨，请指定 audio_path")
                pairs[video] = audio or tracks[0]
        created_files: list[Path] = []
        referenced_files: list[Path] = []
        with TemporaryDirectory(dir=root) as scratch:
            for file in files:
                if file in pairs.values():
                    continue
                prepared = file
                if file in videos or (options.get("audio_only") and options.get("audio_format")
                                      and file.suffix.lower() in AUDIO_TYPES):
                    prepared = await self._ffmpeg(file, pairs.get(file), options, Path(scratch))
                relative = file.relative_to(base).with_name(prepared.name)
                target = safe_join(directory, *(sanitize_filename(p) for p in relative.parts))
                path, created = await _file_io(
                    self.organizer.archive_file_status, prepared, target, reserve_paths=reserve_paths
                )
                (created_files if created else referenced_files).append(path)
                if prepared != file:
                    prepared.unlink()
                if source.is_file():
                    return target, created_files, referenced_files
        return directory, created_files, referenced_files

    def _resolve_ffmpeg(self) -> str | None:
        """优先从引擎池 bin_dir 查找 FFmpeg，其次回退到系统 PATH。"""
        if self.engine_manager is not None:
            binary = self.engine_manager.find_binary("ffmpeg")
            if binary is not None:
                return str(binary)
        return shutil.which("ffmpeg")

    async def _ffmpeg(self, video: Path, audio: Path | None, options: dict, scratch: Path) -> Path:
        """使用本地文件和独立参数调用 FFmpeg，取消时回收子进程。"""
        exe = self._resolve_ffmpeg()
        if not exe:
            raise RuntimeError("需要 FFmpeg 才能完成音视频处理，请安装 FFmpeg 后重试")
        audio_only = options.get("audio_only")
        if audio_only:
            ext = str(options.get("audio_format") or options.get("output_format") or "opus").lower().lstrip(".")
            codecs = {"opus": "libopus", "m4a": "aac", "mp3": "libmp3lame", "flac": "flac", "wav": "pcm_s16le"}
            if ext not in codecs:
                raise ValueError("不支持所选的音频输出格式")
            args = ["-map", "1:a:0" if audio else "0:a:0", "-vn", "-c:a", codecs[ext]]
        else:
            ext = str(options.get("output_format") or "mkv").lower().lstrip(".")
            if ext not in {"mp4", "mkv", "webm"}:
                raise ValueError("不支持所选的视频输出格式")
            args = ["-map", "0:v:0", "-map", "1:a:0" if audio else "0:a?"]
            if options.get("transcode"):
                args += (["-c:v", "libvpx-vp9", "-c:a", "libopus"] if ext == "webm"
                         else ["-c:v", "libx264", "-c:a", "aac"])
            else:
                args += ["-c", "copy"]
        output = safe_join(scratch, sanitize_filename(f"{video.stem}.{ext}"))
        inputs = []
        for path in (video, audio):
            if path:
                inputs += ["-protocol_whitelist", "file", "-format_whitelist",
                           "mov,matroska,webm,mpegts,avi,flv,aac,ogg,mp3,flac,wav,m4v", "-i", str(path)]
        proc = await asyncio.create_subprocess_exec(
            exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-n", *inputs, *args,
            "-fflags", "+bitexact", str(output),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, error = await proc.communicate()
        except asyncio.CancelledError:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()
            raise
        if proc.returncode or not output.is_file():
            raise RuntimeError(f"FFmpeg 处理失败：{error.decode(errors='replace')[-1000:]}")
        return output
