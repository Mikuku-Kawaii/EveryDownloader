"""管理封面的两级缓存与查询接口的短期缓存。"""

import json
import logging
import os
import stat
import time
from collections import OrderedDict
from collections.abc import Hashable
from hashlib import sha256
from pathlib import Path
from tempfile import mkstemp
from threading import Lock
from typing import Generic, TypeVar

from app.core.models import AppSettings

logger = logging.getLogger(__name__)

_IMAGE_CACHE_MAX_BYTES = 2 * 1024 * 1024
_IMAGE_CACHE_TTL = 1800.0
_DISK_IMAGE_MAX_BYTES = 4 * 1024 * 1024
_DISK_SUFFIXES = {".bin", ".json"}
_Response = TypeVar("_Response")


class DiskImageCache:
    """在热内存中保留小图，并在磁盘保留可跨进程重启使用的副本。"""

    def __init__(
        self,
        cache_dir: Path,
        memory_max_items: int = 64,
        disk_max_bytes: int = 256 * 1024 * 1024,
        disk_ttl_seconds: float = 7 * 24 * 3600,
        *,
        memory: OrderedDict[str, tuple[float, bytes, str]] | None = None,
    ) -> None:
        """设置内存容量和磁盘时效，可沿用服务已有的热缓存。"""
        self.cache_dir = Path(os.path.abspath(cache_dir))
        self.memory_max_items = memory_max_items
        self.disk_max_bytes = disk_max_bytes
        self.disk_ttl_seconds = disk_ttl_seconds
        self._memory = memory if memory is not None else OrderedDict()
        for url, (_, data, _) in list(self._memory.items()):
            if len(data) > _IMAGE_CACHE_MAX_BYTES:
                del self._memory[url]
        while len(self._memory) > max(0, self.memory_max_items):
            self._memory.popitem(last=False)
        self._lock = Lock()

    def get(self, url: str, *, now_monotonic: float, memory_ttl: float = _IMAGE_CACHE_TTL) -> tuple[bytes, str] | None:
        """命中有效的热缓存或磁盘副本，热缓存过期时触发回源。"""
        with self._lock:
            hot = self._memory.get(url)
            if hot is not None:
                expires_at, data, media_type = hot
                # 热缓存沿用默认到期时间，允许读取方指定不同的有效期。
                if now_monotonic >= expires_at + (memory_ttl - _IMAGE_CACHE_TTL):
                    # 保留过期记录，避免回源失败后的重试重新命中旧磁盘副本。
                    return None
                self._memory.move_to_end(url)
                return data, media_type

            try:
                data_path, metadata_path = self._paths(url)
                data_info = self._file_info(data_path)
                if data_info is None or data_info.st_size > _DISK_IMAGE_MAX_BYTES:
                    return None
                if self._file_info(metadata_path) is None:
                    return None
                metadata = json.loads(metadata_path.read_bytes())
                if not isinstance(metadata, dict):
                    return None
                media_type = metadata.get("media_type")
                cached_at = metadata.get("cached_at")
                size = metadata.get("size")
                if (
                    not isinstance(media_type, str) or not media_type.startswith("image/")
                    or not isinstance(cached_at, (int, float))
                    or not 0 <= time.time() - cached_at < self.disk_ttl_seconds
                    or size != data_info.st_size
                ):
                    return None
                data = data_path.read_bytes()
                if len(data) != size:
                    return None
            except (OSError, ValueError, OverflowError, RuntimeError):
                return None

            try:
                os.utime(data_path, None, follow_symlinks=os.utime not in os.supports_follow_symlinks)
            except OSError:
                logger.debug("无法更新图片缓存的最近访问时间", exc_info=True)
            self._remember(url, data, media_type, now_monotonic)
            return data, media_type

    def put(self, url: str, data: bytes, media_type: str, *, now_monotonic: float) -> None:
        """用新图片更新缓存，并在超出磁盘容量时淘汰旧副本。"""
        with self._lock:
            self._remember(url, data, media_type, now_monotonic)
            try:
                data_path, metadata_path = self._paths(url)
                # 先撤下旧元数据，避免写入中断后新图片与旧元数据被当成一对。
                metadata_path.unlink(missing_ok=True)
                if len(data) > _DISK_IMAGE_MAX_BYTES:
                    data_path.unlink(missing_ok=True)
                    return
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                self._atomic_write(data_path, data)
                self._atomic_write(metadata_path, json.dumps({
                    "media_type": media_type, "cached_at": time.time(), "size": len(data),
                }).encode("utf-8"))
                self._evict_disk()
            except (OSError, RuntimeError):
                logger.debug("无法更新图片磁盘缓存", exc_info=True)

    def stats(self) -> dict[str, int]:
        """统计完整图片副本数量及图片和元数据占用的磁盘字节。"""
        with self._lock:
            files = self._disk_files()
            return {
                "image_count": sum(path.suffix == ".bin" and path.with_suffix(".json") in files for path in files),
                "image_bytes": sum(info.st_size for info in files.values()),
            }

    def clear(self) -> tuple[int, int]:
        """清空热内存，并返回删除的磁盘文件数和释放字节数。"""
        with self._lock:
            self._memory.clear()
            cleared_files = freed_bytes = 0
            for path, info in self._disk_files().items():
                try:
                    path.unlink()
                except FileNotFoundError:
                    continue
                cleared_files += 1
                freed_bytes += info.st_size
            return cleared_files, freed_bytes

    def _remember(self, url: str, data: bytes, media_type: str, now_monotonic: float) -> None:
        """只将不超过 2 MiB 的图片写入热内存，并淘汰最久未访问的项。"""
        if len(data) > _IMAGE_CACHE_MAX_BYTES or self.memory_max_items <= 0:
            self._memory.pop(url, None)
            return
        self._memory[url] = (now_monotonic + _IMAGE_CACHE_TTL, data, media_type)
        self._memory.move_to_end(url)
        if len(self._memory) > self.memory_max_items:
            self._memory.popitem(last=False)

    def _check_directory(self) -> None:
        """禁止缓存目录经符号链接或 Windows 联接转向其他位置（忽略 Windows 盘符大小写差异）。"""
        if os.path.normcase(str(self.cache_dir.resolve())) != os.path.normcase(str(self.cache_dir)):
            raise OSError("图片缓存目录指向配置路径之外")

    def _paths(self, url: str) -> tuple[Path, Path]:
        """将任意 URL 映射成缓存目录中的固定格式文件名。"""
        self._check_directory()
        digest = sha256(url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.bin", self.cache_dir / f"{digest}.json"

    @staticmethod
    def _file_info(path: Path) -> os.stat_result | None:
        """只读取普通缓存文件的属性，跳过链接和重解析点。"""
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return info
        return None

    def _disk_files(self) -> dict[Path, os.stat_result]:
        """列出缓存目录下白名单后缀的普通文件及其属性。"""
        self._check_directory()
        try:
            return {
                path: info for path in self.cache_dir.iterdir()
                if path.suffix in _DISK_SUFFIXES and (info := self._file_info(path)) is not None
            }
        except FileNotFoundError:
            return {}

    @staticmethod
    def _atomic_write(path: Path, data: bytes) -> None:
        """在同一目录写入临时文件，关闭后原子替换目标文件。"""
        fd, filename = mkstemp(prefix=".cache-", suffix=path.suffix, dir=path.parent)
        temporary = Path(filename)
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(data)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _evict_disk(self) -> None:
        """以图片文件的修改时间排序，成对删除并降至磁盘上限的 85% 以下。"""
        files = self._disk_files()
        total = sum(info.st_size for info in files.values())
        if total <= self.disk_max_bytes:
            return
        oldest_first = sorted(
            files, key=lambda path: files.get(path.with_suffix(".bin"), files[path]).st_mtime_ns,
        )
        for path in oldest_first:
            for suffix in (".json", ".bin"):
                candidate = path.with_suffix(suffix)
                info = files.pop(candidate, None)
                if info is not None:
                    candidate.unlink(missing_ok=True)
                    total -= info.st_size
            if total < self.disk_max_bytes * 0.85:
                break


class ApiResponseCache(Generic[_Response]):
    """按接口和查询参数存储有独立时效的内存响应。"""

    def __init__(self, max_items: int = 128) -> None:
        """初始化指定容量的响应缓存。"""
        self.max_items = max_items
        self._entries: OrderedDict[tuple[str, Hashable], tuple[float, _Response]] = OrderedDict()

    def get(self, namespace: str, key: Hashable) -> _Response | None:
        """返回仍有效的响应，并将命中项移到 LRU 末尾。"""
        cache_key = (namespace, key)
        entry = self._entries.get(cache_key)
        if entry is None:
            return None
        expires_at, response = entry
        if time.monotonic() >= expires_at:
            del self._entries[cache_key]
            return None
        self._entries.move_to_end(cache_key)
        return response

    def set(self, namespace: str, key: Hashable, response: _Response, *, ttl_seconds: float) -> None:
        """覆写响应，并优先移除过期项以腾出容量。"""
        now = time.monotonic()
        self._drop_expired(now)
        cache_key = (namespace, key)
        self._entries[cache_key] = (now + ttl_seconds, response)
        self._entries.move_to_end(cache_key)
        if len(self._entries) > self.max_items:
            self._entries.popitem(last=False)

    def count(self) -> int:
        """返回当前仍有效的响应数量。"""
        self._drop_expired(time.monotonic())
        return len(self._entries)

    def clear(self) -> int:
        """清空响应缓存，并返回清理前的有效项数。"""
        count = self.count()
        self._entries.clear()
        return count

    def _drop_expired(self, now: float) -> None:
        """移除已到期的响应。"""
        for cache_key, (expires_at, _) in list(self._entries.items()):
            if now >= expires_at:
                del self._entries[cache_key]


def api_cache_key(
    settings: AppSettings, *parameters: Hashable, provider_settings: tuple[str, ...] = (),
) -> tuple[Hashable, ...]:
    """将查询参数与代理、数据源配置摘要合并为缓存键。"""
    configuration = json.dumps((settings.proxy_url, *provider_settings)).encode("utf-8")
    return (settings.proxy_enabled, sha256(configuration).hexdigest(), *parameters)
