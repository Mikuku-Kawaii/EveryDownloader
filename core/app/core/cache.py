"""管理封面的两级缓存与查询接口的短期缓存。"""

import asyncio
import json
import logging
import os
import stat
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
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
        self.generation = 0
        self._disk_headroom = 0
        self._directory_mtime: int | None = None

    def get(self, url: str, *, now_monotonic: float, memory_ttl: float = _IMAGE_CACHE_TTL,
            stale_if_error: bool = False) -> tuple[bytes, str] | None:
        """命中有效的热缓存或磁盘副本，热缓存过期时触发回源。"""
        with self._lock:
            hot = self._memory.get(url)
            if hot is not None:
                expires_at, data, media_type = hot
                # 热缓存沿用默认到期时间，允许读取方指定不同的有效期。
                grace = self.disk_ttl_seconds if stale_if_error else 0
                if now_monotonic >= expires_at + (memory_ttl - _IMAGE_CACHE_TTL) + grace:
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
                    or not 0 <= time.time() - cached_at < self.disk_ttl_seconds * (2 if stale_if_error else 1)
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
            if not stale_if_error:
                self._remember(url, data, media_type, now_monotonic)
            return data, media_type

    def put(self, url: str, data: bytes, media_type: str, *, now_monotonic: float,
            generation: int | None = None) -> None:
        """用新图片更新缓存，忽略清理前发出的请求，并在超出容量时淘汰旧副本。"""
        with self._lock:
            if generation is not None and generation != self.generation:
                return
            self._remember(url, data, media_type, now_monotonic)
            try:
                data_path, metadata_path = self._paths(url)
                if len(data) > _DISK_IMAGE_MAX_BYTES:
                    metadata_path.unlink(missing_ok=True)
                    data_path.unlink(missing_ok=True)
                    return
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                if self.cache_dir.stat().st_mtime_ns != self._directory_mtime:
                    self._disk_headroom = 0
                # 先撤下旧元数据，避免写入中断后新图片与旧元数据被当成一对。
                metadata_path.unlink(missing_ok=True)
                metadata = json.dumps({
                    "media_type": media_type, "cached_at": time.time(), "size": len(data),
                }).encode("utf-8")
                self._atomic_write(data_path, data)
                self._atomic_write(metadata_path, metadata)
                self._evict_disk(len(data) + len(metadata))
                self._directory_mtime = self.cache_dir.stat().st_mtime_ns
            except (OSError, RuntimeError):
                self._disk_headroom = 0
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
            self.generation += 1
            self._disk_headroom = 0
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

    def _evict_disk(self, written: int) -> None:
        """已知剩余容量足够时直接记账，可能超限时才统计并淘汰旧图。"""
        # 覆写也扣除完整写入量，因此剩余容量只会低估。
        if written <= self._disk_headroom:
            self._disk_headroom -= written
            return
        files = self._disk_files()
        total = sum(info.st_size for info in files.values())
        if total <= self.disk_max_bytes:
            self._disk_headroom = self.disk_max_bytes - total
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
        self._disk_headroom = max(0, self.disk_max_bytes - total)


class ApiResponseCache(Generic[_Response]):
    """按接口命名空间独立隔离容量并存储短期内存响应。"""

    def __init__(self, max_items: int = 128, *, namespace_limits: dict[str, int] | None = None) -> None:
        """初始化默认命名空间容量和可选的各命名空间独立配额。"""
        self.max_items = max_items
        self._namespace_limits = dict(namespace_limits or {})
        self._buckets: dict[str, OrderedDict[Hashable, tuple[float, _Response]]] = {}
        self._pending: dict[tuple[str, Hashable], asyncio.Task[_Response]] = {}

    def _limit_for(self, namespace: str) -> int:
        """返回指定命名空间允许缓存的最大条目数。"""
        return max(1, self._namespace_limits.get(namespace, self.max_items))

    def refresh(
        self, namespace: str, key: Hashable, fetch: Callable[[], Awaitable[tuple[_Response, int]]],
    ) -> asyncio.Task[_Response]:
        """为同一资源共用一次上游请求，成功后按返回的时效写入缓存。"""
        cache_key = (namespace, key)
        if pending := self._pending.get(cache_key):
            return pending

        async def load() -> _Response:
            """取回并缓存完整响应。"""
            result, ttl = await fetch()
            self.set(namespace, key, result, ttl_seconds=ttl)
            return result

        def finished(task: asyncio.Task[_Response]) -> None:
            """回收请求并记录后台刷新的异常。"""
            self._pending.pop(cache_key, None)
            if not task.cancelled() and (error := task.exception()):
                logger.warning("接口缓存刷新失败（%s）", namespace, exc_info=error)

        task = asyncio.create_task(load())
        self._pending[cache_key] = task
        task.add_done_callback(finished)
        return task

    async def stop_refreshes(self) -> None:
        """停止并等待正在写入缓存的请求，随后可清理缓存或关闭数据库。"""
        tasks = list(self._pending.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def pending(self, namespace: str, key: Hashable) -> asyncio.Task[_Response] | None:
        """取得指定资源正在进行的刷新，供快照读者等待同一结果。"""
        return self._pending.get((namespace, key))

    def get(self, namespace: str, key: Hashable) -> _Response | None:
        """返回仍有效的响应，并将命中项移到对应命名空间 LRU 末尾。"""
        bucket = self._buckets.get(namespace)
        if bucket is None:
            return None
        entry = bucket.get(key)
        if entry is None:
            return None
        expires_at, response = entry
        if time.monotonic() >= expires_at:
            del bucket[key]
            if not bucket:
                del self._buckets[namespace]
            return None
        bucket.move_to_end(key)
        return response

    def set(self, namespace: str, key: Hashable, response: _Response, *, ttl_seconds: float) -> None:
        """在独立命名空间桶内覆写响应，优先移除过期项，超限时只淘汰本命名空间最旧项。"""
        now = time.monotonic()
        self._drop_expired(now, namespace=namespace)
        bucket = self._buckets.setdefault(namespace, OrderedDict())
        bucket[key] = (now + ttl_seconds, response)
        bucket.move_to_end(key)
        limit = self._limit_for(namespace)
        while len(bucket) > limit:
            bucket.popitem(last=False)

    def values(self, namespace: str) -> list[_Response]:
        """返回指定命名空间中当前仍有效的全部响应副本。"""
        self._drop_expired(time.monotonic(), namespace=namespace)
        bucket = self._buckets.get(namespace)
        if not bucket:
            return []
        return [response for _, response in bucket.values()]

    def count(self) -> int:
        """返回全部命名空间中当前仍有效的响应数量。"""
        self._drop_expired(time.monotonic())
        return sum(len(bucket) for bucket in self._buckets.values())

    def clear(self) -> int:
        """清空所有命名空间响应缓存，并返回清理前的有效项数。"""
        count = self.count()
        self._buckets.clear()
        return count

    def _drop_expired(self, now: float, *, namespace: str | None = None) -> None:
        """移除已到期的响应并回收空命名空间桶。"""
        targets = (namespace,) if namespace is not None else tuple(self._buckets)
        for name in targets:
            bucket = self._buckets.get(name)
            if bucket is None:
                continue
            for key, (expires_at, _) in list(bucket.items()):
                if now >= expires_at:
                    del bucket[key]
            if not bucket:
                del self._buckets[name]


def api_cache_key(
    settings: AppSettings, *parameters: Hashable, provider_settings: tuple[str, ...] = (),
) -> tuple[Hashable, ...]:
    """将查询参数与代理、数据源配置摘要合并为缓存键。"""
    address, enabled = settings.proxy_url, settings.proxy_enabled
    if enabled and settings.proxy_follow_system:
        address = settings.active_proxy_url
        enabled = bool(address)
    configuration = json.dumps((address, *provider_settings)).encode("utf-8")
    return (enabled, sha256(configuration).hexdigest(), *parameters)
