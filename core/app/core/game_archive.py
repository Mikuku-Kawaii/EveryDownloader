"""检查分卷并在独立目录内解压，绝不运行归档中的程序。"""

import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import tempfile
from zipfile import BadZipFile, ZipFile

from app.config import safe_join, sanitize_filename
from app.core.organizer import media_files

_PART = re.compile(r"^(.*?)(\.part(\d+)\.rar|\.(\d{3,5})|\.z(\d{2,4})|\.r(\d{2,4}))$", re.I)
_LIMIT = 64 * 1024**3


def volumes(files: list[Path]) -> tuple[list[Path], list[str]]:
    """分目录、基础名和格式识别各组分卷，连续序列无法推断未知的末卷。"""
    groups: dict[tuple[Path, str, int], dict[int, Path]] = {}
    archives = []
    names = {(p.parent, p.name.casefold()): p for p in files}
    for file in files:
        match = _PART.fullmatch(file.name)
        if match:
            idx = next(i for i in range(3, 7) if match[i] is not None)
            groups.setdefault((file.parent, match[1].casefold(), idx), {})[int(match[idx])] = file
        elif file.suffix.lower() in (".zip", ".rar", ".7z"):
            archives.append(file)
    warnings = []
    for (parent, base, mode), parts in groups.items():
        first = 0 if mode == 6 else 1
        missing = [str(j) for j in range(first, max(parts) + 1) if j not in parts][:10]
        if mode in (5, 6):
            main = base + (".zip" if mode == 5 else ".rar")
            if (parent, main) not in names:
                missing.append(main)
        elif first in parts:
            archives.append(parts[first])
        if missing:
            warnings.append(f"{base} 缺少分卷 " + "、".join(missing))
    return archives, warnings


def _target(root: Path, name: str) -> Path:
    member = PureWindowsPath(name)
    if member.anchor or not member.parts or ".." in member.parts or ":" in name or "\x00" in name:
        raise ValueError("压缩包内有不安全的路径")
    return safe_join(root, *(sanitize_filename(s) for s in member.parts))


def _write(stream, target: Path, expected: int) -> None:
    """独占创建并按声明大小封顶，防止重复条目覆盖和超量写入。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as dst:
        remaining = expected
        while remaining:
            chunk = stream.read(min(1024 * 1024, remaining))
            if not chunk:
                raise ValueError("归档内容不完整")
            dst.write(chunk)
            remaining -= len(chunk)
        if stream.read(1):
            raise ValueError("文件大小与清单不符")


def _budget(count: int, size: int, folder: Path) -> None:
    if count > 50000 or size < 0 or size > min(_LIMIT, shutil.disk_usage(folder).free - 128 * 1024**2):
        raise ValueError("文件过多、解压体积超过 64 GiB 或磁盘空间不足")


def _zip(path: Path, folder: Path, password: str) -> None:
    with ZipFile(path) as z:
        entries = z.infolist()
        _budget(len(entries), sum(item.file_size for item in entries), folder)
        for item in entries:
            dst = _target(folder, item.filename)
            if stat.S_ISLNK(item.external_attr >> 16):
                raise ValueError("不解压符号链接")
            if item.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
                continue
            with z.open(item, pwd=password.encode() if password else None) as stream:
                _write(stream, dst, item.file_size)


def _seven(path: Path, folder: Path, password: str) -> None:
    """可选 7-Zip 只输出数据流，文件创建始终由受限路径写入器完成。"""
    exe = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip" / "7z.exe"
    if os.name != "nt" or not exe.is_file():
        raise ValueError("此格式需要安装 7-Zip，也可手动解压")
    base = [str(exe), "-sccUTF-8", "-bd", "-spd"]
    secret = (password + "\n").encode("utf-8")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("ED_")}
    listing = subprocess.run([*base, "l", "-slt", "-ba", "--", str(path)], input=secret, capture_output=True,
                             timeout=90, creationflags=subprocess.CREATE_NO_WINDOW, env=env)
    if listing.returncode:
        raise ValueError("读取归档失败，请检查分卷和密码")
    blocks = re.split(r"\r?\n\r?\n", listing.stdout.decode("utf-8-sig"))
    entries = []
    for block in blocks:
        item = dict(line.split(" = ", 1) for line in block.splitlines() if " = " in line)
        if "Path" not in item or item.get("Folder") == "+" or item.get("Attributes", "").startswith("D"):
            continue
        if any(k in item for k in ("Symbolic Link", "Hard Link", "Reparse Point")):
            raise ValueError("不解压链接")
        name = item["Path"]
        size = int(item["Size"])
        if size < 0 or name.startswith("@"):
            raise ValueError("压缩包清单无效")
        entries.append((name, _target(folder, name), size))
    _budget(len(entries), sum(row[2] for row in entries), folder)
    if not entries:
        raise ValueError("未找到可解压文件")
    for name, dst, size in entries:
        with subprocess.Popen([*base, "x", "-so", "-y", "--", str(path), name], env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            try:
                proc.stdin.write(secret)
                proc.stdin.close()
                _write(proc.stdout, dst, size)
                if proc.wait(timeout=30):
                    raise ValueError("解压失败，请检查密码与分卷")
            finally:
                if proc.poll() is None:
                    proc.kill()


def process_archives(result: Path, extract: bool, password: str) -> tuple[list[Path], str]:
    """只发布完整的解压目录，出错时保留已下载的压缩包。"""
    files = list(media_files(result))
    archives, warnings = volumes(files)
    if warnings or not extract:
        return [], "；".join(warnings)[:400]
    created = []
    for path in archives:
        try:
            dest = safe_join(path.parent, sanitize_filename(path.name + " 解压"))
            if dest.exists():
                continue
            with tempfile.TemporaryDirectory(dir=path.parent, prefix=".unpack-") as scratch:
                temp = Path(scratch) / "files"
                temp.mkdir()
                regular = path.suffix.casefold() == ".zip" and not path.with_suffix(".z01").exists()
                if regular:
                    try:
                        _zip(path, temp, password)
                    except NotImplementedError:
                        temp = Path(scratch) / "extra"
                        temp.mkdir()
                        _seven(path, temp, password)
                else:
                    _seven(path, temp, password)
                temp.rename(dest)
                created.extend(media_files(dest))
        except (OSError, BadZipFile, RuntimeError, ValueError, subprocess.SubprocessError, KeyError, EOFError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else "请检查密码、文件完整性或压缩格式"
            warnings.append(f"{path.name} 未解压，{reason}")
    return created, "；".join(warnings)[:400]
