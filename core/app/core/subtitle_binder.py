"""读取字幕文件和 ZIP 字幕包，按视频名写入 UTF-8 字幕。"""

import codecs
import logging
import os
import re
import stat
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from zipfile import ZipFile, is_zipfile

from app.config import safe_join, sanitize_filename

logger = logging.getLogger(__name__)
SUBTITLE_TYPES = {".ass", ".ssa", ".srt", ".vtt"}
MAX_SUBTITLE_BYTES = 16 * 1024 * 1024
_COMMON = frozenset(
    "的一是在不了有和人這这中大為为上個个國国我以要他時时來来用們们生到作地於于出就分"
    "對对成會会可主發发年動动同工也能下過过子說说著着看好你她它自己家去過过還还裡里"
    "現现沒没嗎吗麼么誰谁聽听讓让給给愛爱開开始後后請请謝谢真想知道什麼怎樣样很點点"
    "字幕繁簡简體体測测試试語语電影电影時間间聲声音樂乐話话歡欢見见兩两場场與与這这"
    "，。！？、：「」『』（）《》…"
)


def _language_score(value: str, encoding: str) -> int:
    """用常见汉字及两种编码的一级字区分都能严格解码的短句。"""
    score = 0
    for char in value:
        if char.isascii():
            continue
        if char in _COMMON:
            score += 4
        if "\u4e00" <= char <= "\u9fff":
            lead = char.encode(encoding)[0]
            common = 0xA4 <= lead <= 0xC6 if encoding == "big5" else 0xB0 <= lead <= 0xD7
            score += 1 if common else -1
        elif char not in _COMMON:
            score -= 2
    return score


def _decode(data: bytes) -> str:
    """优先识别 Unicode 签名，再比较简繁编码的严格解码结果。"""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    if b"\x00" in data:
        even, odd = data[::2].count(0), data[1::2].count(0)
        if even != odd and len(data) % 2 == 0:
            return data.decode("utf-16-le" if odd > even else "utf-16-be")
        raise ValueError("字幕包含无法识别的二进制内容")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    candidates = {}
    for encoding in ("gb18030", "big5"):
        try:
            candidates[encoding] = data.decode(encoding)
        except UnicodeDecodeError:
            continue
    if not candidates:
        raise ValueError("无法识别字幕编码，请检查源文件")
    if len(candidates) == 1:
        return next(iter(candidates.values()))
    best = max(candidates, key=lambda key: _language_score(candidates[key], key))
    return candidates[best]


class SubtitleBinder:
    """将选中的字幕按语言和格式绑定到视频旁。"""

    def bind(self, video: Path, subtitle: Path, language: str = "zh", *,
             output_dir: Path | None = None) -> list[Path]:
        """每种格式选择一个安全成员，同名时优先匹配视频和语言。"""
        parent = (output_dir or video.parent).resolve()
        lang = sanitize_filename(language.strip() or "zh")
        tracks: dict[str, bytes] = {}
        if subtitle.suffix.lower() == ".zip" or is_zipfile(subtitle):
            with ZipFile(subtitle) as archive:
                matches = []
                for member in archive.infolist():
                    path = PureWindowsPath(member.filename)
                    try:
                        safe_join(parent, member.orig_filename)
                    except ValueError:
                        logger.warning("已忽略路径无效的 ZIP 条目：%r", member.filename)
                        continue
                    ext = path.suffix.lower()
                    if (member.is_dir() or stat.S_ISLNK(member.external_attr >> 16)
                            or ext not in SUBTITLE_TYPES):
                        continue
                    name = path.stem.casefold()
                    rank = (video.stem.casefold() in name, lang.casefold() in name)
                    matches.append((rank, ext, member))
                for _, ext, member in sorted(matches, key=lambda item: item[0], reverse=True):
                    if ext in tracks:
                        continue
                    if member.file_size > MAX_SUBTITLE_BYTES:
                        raise ValueError("解压后的字幕超过大小限制")
                    tracks[ext] = archive.read(member)
        elif subtitle.suffix.lower() in SUBTITLE_TYPES:
            if subtitle.stat().st_size > MAX_SUBTITLE_BYTES:
                raise ValueError("字幕超过大小限制")
            tracks[subtitle.suffix.lower()] = subtitle.read_bytes()
        if not tracks:
            raise ValueError("文件中没有可绑定的 ASS、SSA、SRT 或 VTT 字幕")

        outputs = []
        for ext, data in tracks.items():
            content = _decode(data)
            if re.match(r"\s*(?:<!doctype\s+html|<html\b)", content, re.I):
                raise ValueError("字幕源返回了网页，请检查验证状态或更换字幕源")
            encoded = content.encode("utf-8")
            target = safe_join(parent, sanitize_filename(f"{video.stem}.{lang}{ext}"))
            if target.exists():
                if target.read_bytes() == encoded:
                    outputs.append(target)
                    continue
                if target != subtitle.resolve():
                    raise FileExistsError(f"已有不同内容的同名字幕：{target.name}")
            with TemporaryDirectory(dir=parent) as scratch:
                temp = Path(scratch) / "subtitle"
                temp.write_bytes(encoded)
                if target == subtitle.resolve():
                    os.replace(temp, target)
                elif os.name == "nt":
                    temp.rename(target)
                else:
                    os.link(temp, target)
            outputs.append(target)
        return outputs
