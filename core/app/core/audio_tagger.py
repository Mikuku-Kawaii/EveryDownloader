"""为常见音频容器补全曲目信息和内嵌封面。"""

import base64
import logging
import re
from pathlib import Path

import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, TALB, TDRC, TIT2, TPE1, TRCK
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus

from app.core.organizer import album_options

logger = logging.getLogger(__name__)
AUDIO_TYPES = {".flac", ".mp3", ".m4a", ".opus"}
_FRAMES = {"artist": TPE1, "album": TALB, "title": TIT2, "tracknumber": TRCK, "date": TDRC}
_ATOMS = {"artist": "©ART", "album": "©alb", "title": "©nam", "tracknumber": "trkn", "date": "©day"}
_TRACK = re.compile(r"^(?:track\s*)?(\d{1,3})(?:\s*[-._]\s*|\s+)(.+)$", re.I)


def find_cover(directory: Path) -> Path | None:
    """查找目录下的标准封面文件。"""
    for name in ("cover.jpg", "cover.png"):
        path = directory / name
        if path.is_file() and not path.is_symlink() and path.resolve().parent == directory.resolve():
            return path
    return None


class AudioTagger:
    """保留已有标签和封面，用任务选项及曲目文件名补齐元数据。"""

    def tag(self, path: Path, options: dict | None = None, *, cover: Path | None = None,
            album_root: Path | None = None) -> bool:
        """写入单首曲目，遇到损坏或不支持的音频时记录警告并返回失败。"""
        options = options or {}
        try:
            audio = mutagen.File(path)
            if not isinstance(audio, (FLAC, MP3, MP4, OggOpus)):
                raise ValueError("无法识别音频容器")
            if audio.tags is None:
                audio.add_tags()
            values = album_options(album_root or path, options)
            match = _TRACK.match(path.stem)
            values["title"] = options.get("title") or (match[2] if match else path.stem)
            values["tracknumber"] = options.get("tracknumber") or (match[1] if match else None)
            changed = False
            for field in _FRAMES:
                if not values.get(field):
                    continue
                value = str(values[field])
                if isinstance(audio, MP3):
                    frame = _FRAMES[field]
                    if options.get(field) or frame.__name__ not in audio.tags:
                        audio.tags.add(frame(encoding=3, text=[value]))
                        changed = True
                elif isinstance(audio, MP4):
                    atom = _ATOMS[field]
                    if options.get(field) or atom not in audio:
                        if field == "tracknumber":
                            number, _, total = value.partition("/")
                            audio[atom] = [(int(number), int(total or 0))]
                        else:
                            audio[atom] = [value]
                        changed = True
                elif options.get(field) or field not in audio:
                    audio[field] = [value]
                    changed = True
            cover = cover or find_cover(path.parent)
            if cover and self._embed_cover(audio, cover):
                changed = True
            if changed:
                if isinstance(audio, MP3):
                    audio.save(v2_version=4)
                else:
                    audio.save()
            return True
        except (mutagen.MutagenError, OSError, ValueError, TypeError, OverflowError) as exc:
            logger.warning("无法写入音频标签，保留原曲目 %s：%s", path.name, exc)
            return False

    @staticmethod
    def _embed_cover(audio, cover: Path) -> bool:
        """按容器的封面规范写入正面封面，保留已有图片。"""
        png = cover.suffix.lower() == ".png"
        mime = "image/png" if png else "image/jpeg"
        if isinstance(audio, MP3):
            if any(frame.type == 3 for frame in audio.tags.getall("APIC")):
                return False
            audio.tags.add(APIC(encoding=3, mime=mime, type=3, desc="封面", data=cover.read_bytes()))
        elif isinstance(audio, MP4):
            if audio.get("covr"):
                return False
            image_format = MP4Cover.FORMAT_PNG if png else MP4Cover.FORMAT_JPEG
            audio["covr"] = [MP4Cover(cover.read_bytes(), imageformat=image_format)]
        else:
            if isinstance(audio, FLAC):
                if any(picture.type == 3 for picture in audio.pictures):
                    return False
            elif audio.get("metadata_block_picture"):
                return False
            picture = Picture()
            picture.type, picture.mime, picture.data = 3, mime, cover.read_bytes()
            if isinstance(audio, FLAC):
                audio.add_picture(picture)
            else:
                audio["metadata_block_picture"] = [base64.b64encode(picture.write()).decode("ascii")]
        return True
