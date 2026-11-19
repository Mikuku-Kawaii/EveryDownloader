"""Sidecar 启动配置和下载路径工具。"""

import os
import re
from pathlib import Path, PureWindowsPath

from pydantic import Field, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_data_dir() -> Path:
    """优先使用用户的 Windows 应用数据目录。"""
    appdata = os.environ.get("APPDATA")
    return Path(appdata) / "EveryDownloader" if appdata else Path.cwd() / "data"


class Settings(BaseSettings):
    """由 ED_ 环境变量和 Sidecar 启动参数配置的服务选项。"""

    model_config = SettingsConfigDict(env_prefix="ED_")

    host: str = "127.0.0.1"
    port: int = Field(default=18765, ge=0, le=65535)
    session_token: str = ""
    data_dir: Path = Field(default_factory=_default_data_dir)
    db_path: Path = Field(default=None, validate_default=True)
    bin_dir: Path = Field(default=None, validate_default=True)

    @field_validator("db_path", "bin_dir", mode="before")
    @classmethod
    def _derive_data_path(cls, value: Path | str | None, info: ValidationInfo) -> Path | str:
        """在未显式指定路径时使用数据目录下的默认位置。"""
        if value is not None:
            return value
        name = "everydownloader.sqlite" if info.field_name == "db_path" else "bin"
        return info.data.get("data_dir", Path()) / name


_INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_FILENAME = re.compile(r"(?:CON|CONIN\$|CONOUT\$|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])", re.I)


def sanitize_filename(name: str) -> str:
    """将名称清理为可在 Windows 上创建的单个文件名。"""
    name = _INVALID_FILENAME.sub("_", name).rstrip(" .") or "_"
    stem = name.split(".", 1)[0].rstrip(" ")
    is_reserved = getattr(os.path, "isreserved", None)
    if _RESERVED_FILENAME.fullmatch(stem) or (is_reserved is not None and is_reserved(name)):
        name = "_" + name
    return name


def safe_join(base_dir: Path, *parts: str) -> Path:
    """拼接下载根目录内的相对路径，拒绝绝对路径、盘符和父级跳转。"""
    root = base_dir.resolve()
    components = []
    for part in parts:
        path = PureWindowsPath(part)
        if path.anchor or ":" in part or "\x00" in part:
            raise ValueError("下载路径必须为相对路径")
        for component in path.parts:
            if not component.rstrip(" ."):
                raise ValueError("下载路径包含无效的目录或文件名")
            components.append(component)

    target = root.joinpath(*components).resolve()
    if not target.is_relative_to(root):
        raise ValueError("下载路径超出下载根目录")
    return target
