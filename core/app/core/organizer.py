"""按媒体库目录规范解析标题、保留文件树并归档。"""

import filecmp
import os
import re
import shutil
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from app.config import safe_join, sanitize_filename
from app.core.models import AppSettings, DownloadTask

VIDEO_TYPES = {".mkv", ".mp4", ".m4v", ".webm", ".avi", ".mov", ".ts", ".flv"}
_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_PUBLISH_LOCK = Lock()
_EPISODE = re.compile(
    r"(?i)(?:\bS(?P<season>\d{1,2})\s*E|\bEP?\s*|\s+-\s*|第\s*(?=\d+\s*[话話集])|\[)"
    r"(?P<episode>\d{1,3})(?:v\d+)?(?:话|話|集|\])?(?!\w|\d)", re.ASCII
)
_SEASON = re.compile(r"(?i)(?:\bSeason\s*|\bS|第)(\d{1,2})(?:季)?(?=\s|$|[.\[-])")


def parse_anime(title: str) -> tuple[str, int, int | None]:
    """从常见发布标题提取番名、季号和集号，缺省为第一季。"""
    name = re.sub(r"^\s*(?:\[[^\]]+\]|【[^】]+】)\s*", "", title).strip()
    match = _EPISODE.search(name)
    season, episode = 1, None
    if match:
        episode = int(match["episode"])
        season = int(match["season"] or 1)
        name = name[:match.start()]
    season_match = _SEASON.search(name)
    if season_match:
        season = int(season_match[1])
        name = name[:season_match.start()]
    return name.strip(" .-_") or title, season, episode


def checked_source(root: Path, path: Path) -> Path:
    """验证下载结果和本地附件位于下载根目录内。"""
    resolved = path.resolve(strict=True)
    if ".." in path.parts or not resolved.is_relative_to(root.resolve()) or resolved == root.resolve():
        raise ValueError("媒体路径必须位于下载根目录内")
    return resolved


def media_files(source: Path) -> Iterator[Path]:
    """遍历普通文件，拒绝经符号链接或目录联接访问任务外的文件。"""
    if source.is_file():
        yield source
        return
    for directory, folders, files in os.walk(source, onerror=_raise_walk_error):
        parent = Path(directory)
        for name in (*folders, *files):
            path = parent / name
            if path.is_symlink() or path.resolve() != path.absolute():
                raise ValueError(f"媒体目录包含链接：{name}")
        for name in sorted(files):
            path = parent / name
            if path.is_file():
                yield path


def _raise_walk_error(error: OSError) -> None:
    """将无法读取目录的原因返回给任务。"""
    raise error


def album_options(source: Path, options: dict) -> dict:
    """按专辑根目录推断艺术家、专辑和年份，显式元数据优先。"""
    directory = source if source.is_dir() else source.parent
    artist, separator, album = directory.name.partition(" - ")
    if not separator:
        artist, album = directory.parent.name, directory.name
    year = _YEAR.search(album)
    return {**options, "artist": options.get("artist") or artist or "未知艺术家",
            "album": options.get("album") or album or "未知专辑",
            "date": options.get("date") or options.get("year") or (year[1] if year else None)}


class MediaOrganizer:
    """按分类构造下载根目录下的归档，并优先使用硬链接。"""

    def directory(self, task: DownloadTask, source: Path, options: dict, settings: AppSettings) -> Path:
        """根据任务及落盘信息计算媒体库目录。"""
        if options.get("route_to_asmr") and (task.category == "streaming" or task.subtype == "asmr"):
            parts = ["Audio", "ASMR", "YouTube", options.get("author") or "未知作者"]
        elif task.category == "anime":
            name, season, _ = parse_anime(task.title)
            parts = ["Anime", options.get("series_title") or name,
                     f"Season {int(options.get('season') or season):02d}"]
        elif task.category == "movie":
            name = options.get("movie_title") or task.title
            year = options.get("year")
            years = list(_YEAR.finditer(name))
            match = next((m for m in reversed(years) if not year or m[1] == str(year)), None)
            if match:
                parsed = name[:match.start()].strip(" .-([")
                if parsed:
                    name = parsed
                    year = year or match[1]
            name = name.replace(".", " ").strip()
            parts = ["Movies", f"{name} ({year})" if year else name]
        elif task.category == "cloud":
            # 两份分享可能包含同名文件，以任务编号隔开各自的归档。
            parts = ["Cloud", task.provider, f"{task.title[:100]}-{task.id}"]
        elif task.category == "audio" and task.subtype == "asmr":
            name = re.sub(r"\s*\[(?:仅 FLAC \+ LRC|轻量 MP3|自定义目录)\]$", "", task.title)
            code = options.get("rj_code") or options.get("work_id")
            if code and not name.casefold().startswith(str(code).casefold()):
                name = f"{code} - {name}"
            circle = options.get("circle")
            if circle and not name.endswith(f"[{circle}]"):
                name += f" [{circle}]"
            parts = ["Audio", "ASMR", name]
        elif task.category == "audio":
            tags = album_options(source, options)
            parts = ["Audio", "Albums", tags["artist"], tags["album"]]
        else:
            platform = {"bilibili": "Bilibili", "youtube": "YouTube"}.get(
                task.provider.casefold(), task.provider
            )
            parts = ["Streaming", platform, options.get("author") or "未知作者"]
        return safe_join(Path(settings.download_dir), *(sanitize_filename(str(part)) for part in parts))

    @staticmethod
    def archive_file(source: Path, target: Path) -> Path:
        """优先硬链接，跨盘时独占创建副本，保留下载源和已有的不同文件。"""
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with _PUBLISH_LOCK:
                os.link(source, target)
            return target
        except FileExistsError:
            pass
        except OSError:
            if not target.exists():
                # 先在目标卷写完副本，再发布文件；中途退出不会留下半个归档。
                with TemporaryDirectory(dir=target.parent) as scratch:
                    copy = Path(scratch) / "copy"
                    shutil.copy2(source, copy)
                    with _PUBLISH_LOCK:
                        if not target.exists():
                            copy.rename(target)
                            return target
        if target.samefile(source) or filecmp.cmp(source, target, shallow=False):
            return target
        raise FileExistsError(f"归档目录已有不同内容的文件：{target}")

    def organize_with_artifacts(
        self, task: DownloadTask, downloaded_path: Path, options: dict, settings: AppSettings,
        *, companions: dict[Path, Path] | None = None,
    ) -> tuple[Path, list[Path]]:
        """归档单文件或目录树，返回归档主路径及本次归档生成的全部独占文件路径。"""
        source = checked_source(Path(settings.download_dir), downloaded_path)
        directory = self.directory(task, source, options, settings)
        if source.is_dir() and directory.is_relative_to(source):
            if directory == source:
                return directory, list(media_files(source))
            raise ValueError("归档目录不能位于源目录之内")
        root = source if source.is_dir() else source.parent
        directory.mkdir(parents=True, exist_ok=True)
        companions = companions or {}
        archived: list[Path] = []
        for file in media_files(source):
            if file not in companions:
                target = safe_join(directory, *(sanitize_filename(p) for p in file.relative_to(root).parts))
                archived.append(self.archive_file(file, target))
        for name, prepared in companions.items():
            target = safe_join(directory, *(sanitize_filename(p) for p in name.relative_to(root).parts))
            archived.append(self.archive_file(prepared, target))
        result = directory if source.is_dir() else safe_join(directory, sanitize_filename(source.name))
        return result, archived

    def organize(self, task: DownloadTask, downloaded_path: Path, options: dict, settings: AppSettings,
                 *, companions: dict[Path, Path] | None = None) -> Path:
        """归档单文件或目录树，配套文件可指定转换后的副本。"""
        result, _ = self.organize_with_artifacts(task, downloaded_path, options, settings, companions=companions)
        return result
