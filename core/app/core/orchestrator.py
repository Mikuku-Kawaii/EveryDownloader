"""持久化任务队列及下载生命周期管理。"""

import asyncio
import logging
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

from app.core.events import Event, EventBroadcaster
from app.core.models import (
    AppSettings,
    CreateTaskRequest,
    DownloadTask,
    TaskStatus,
    TaskSummary,
    TasksResponse,
    format_bytes,
    format_speed,
)
from app.db import Database
from app.core.organizer import VIDEO_TYPES, checked_source, media_files
from app.core.postprocessor import ArchivedMovie
from app.engines.base import BaseEngine, EngineError, EngineRegistry, ProgressUpdate

logger = logging.getLogger(__name__)

_ACTIVE_STATUSES = frozenset({TaskStatus.RESOLVING, TaskStatus.DOWNLOADING, TaskStatus.POSTPROCESSING})
_PAUSABLE_STATUSES = _ACTIVE_STATUSES | {TaskStatus.QUEUED}
_RETRYABLE_STATUSES = frozenset({TaskStatus.FAILED, TaskStatus.CANCELLED})
_STOP_HINTS = _RETRYABLE_STATUSES | {TaskStatus.PAUSED}
_PROGRESS_INTERVAL = 0.25

Postprocessor = Callable[[DownloadTask, Path, dict[str, Any], AppSettings], Awaitable[Path | ArchivedMovie | None]]


class TaskNotFound(LookupError):
    """指定 ID 的任务不存在。"""


class TaskStateError(RuntimeError):
    """任务状态或服务生命周期不允许执行当前操作。"""


class _EngineStopped(Exception):
    """引擎已通过进度回调报告停止状态。"""


@dataclass(slots=True)
class _Execution:
    """绑定到本次执行的协程、信号和最近一次进度。"""

    task: DownloadTask
    engine: BaseEngine | None
    pause_event: asyncio.Event = field(default_factory=asyncio.Event)
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    worker: asyncio.Task[None] | None = None
    engine_running: bool = False
    stop_engine: bool = False
    last_emit: float = 0

    @property
    def stopping(self) -> bool:
        """判断用户是否已经请求停止本次执行。"""
        return self.pause_event.is_set() or self.cancel_event.is_set()


def _free_disk_bytes(download_dir: str) -> int:
    """查询下载目录所在磁盘，目录尚未创建时使用其现有父目录。"""
    directory = Path(download_dir).absolute()
    for candidate in (directory, *directory.parents):
        try:
            return shutil.disk_usage(candidate).free
        except OSError:
            continue
    return 0


def _saved_movie(task: DownloadTask, settings: AppSettings) -> tuple[Path, int] | None:
    """重试后处理时核对引擎已经交付的正片，旧记录也可从磁盘恢复字节数。"""
    if task.category != "movie" or not task.save_path:
        return None
    try:
        source = checked_source(Path(settings.download_dir), Path(task.save_path))
        files = list(media_files(source))
        if not any(file.suffix.lower() in VIDEO_TYPES for file in files):
            return None
        if any(file.suffix.lower() == ".aria2" for file in files):
            return None
        size = sum(file.stat().st_size for file in files if file.suffix.lower() != ".torrent")
    except FileNotFoundError:
        return None
    return (source, size) if size and size >= (task.total_bytes or 0) else None


class TaskOrchestrator:
    """调度下载与后处理，并按提交顺序发布持久化状态。"""

    def __init__(
        self,
        db: Database,
        engines: EngineRegistry,
        events: EventBroadcaster,
        postprocessor: Postprocessor | None = None,
    ) -> None:
        self.db = db
        self.engines = engines
        self.events = events
        self.postprocessor = postprocessor
        self._lock = asyncio.Lock()
        self._commands = asyncio.Lock()
        self._active: dict[str, _Execution] = {}
        self._slots = asyncio.Semaphore(0)
        self._limit = 0
        self._closing = False

    async def start(self) -> None:
        """恢复上次中断的任务，重新调度持久化队列。"""
        async with self._lock:
            await self.db.recover_interrupted_tasks()
            settings = await self.db.get_settings()
            self._set_limit_locked(settings.max_concurrent_tasks)
            await self._dispatch_locked()

    async def save_settings(self, settings: AppSettings) -> None:
        """保存设置并立即按新并发上限派发等待中的任务。"""
        async with self._commands, self._lock:
            await self.db.save_settings(settings)
            self._set_limit_locked(settings.max_concurrent_tasks)
            await self._dispatch_locked()

    def _set_limit_locked(self, limit: int) -> None:
        """重算可用并发槽位，正在运行的任务继续执行。"""
        self._limit = limit
        self._slots = asyncio.Semaphore(max(0, limit - len(self._active)))

    async def _dispatch_locked(self) -> None:
        """按入队顺序启动有空闲槽位的任务。"""
        if self._closing or self._slots.locked():
            return
        # 已分配槽位的任务可能还没更新状态，队首取并发上限条即可覆盖所有空位。
        for task in await self.db.list_tasks(TaskStatus.QUEUED, limit=self._limit):
            if self._slots.locked():
                break
            if task.id in self._active:
                continue
            await self._slots.acquire()
            execution = _Execution(task=task, engine=self.engines.get(task.engine))
            self._active[task.id] = execution
            execution.worker = asyncio.create_task(self._run(execution), name=task.id)

    async def _release(self, execution: _Execution) -> None:
        """回收一次执行的槽位，并尝试派发下一项任务。"""
        async with self._lock:
            task_id = execution.task.id
            if self._active.get(task_id) is execution:
                del self._active[task_id]
                if len(self._active) < self._limit:
                    self._slots.release()
            await self._dispatch_locked()

    async def _summary_locked(self, tasks: list[DownloadTask] | None = None) -> TaskSummary:
        """统计执行中的任务和下载目录所在磁盘的剩余空间。"""
        if tasks is None:
            active_count, total_speed = await self.db.task_activity(_ACTIVE_STATUSES)
        else:
            active = [task for task in tasks if task.status in _ACTIVE_STATUSES]
            active_count, total_speed = len(active), sum(task.speed_bps for task in active)
        settings = await self.db.get_settings()
        free = await asyncio.to_thread(_free_disk_bytes, settings.download_dir)
        return TaskSummary(
            active_count=active_count,
            total_speed_bps=total_speed,
            total_speed_text=format_speed(total_speed),
            free_disk_bytes=free,
            free_disk_text=format_bytes(free),
        )

    async def get_summary(self) -> TaskSummary:
        """返回当前任务统计。"""
        async with self._lock:
            return await self._summary_locked()

    async def _list_locked(self) -> TasksResponse:
        """读取一致的任务列表和统计。"""
        tasks = await self.db.list_tasks()
        return TasksResponse(tasks=tasks, summary=await self._summary_locked(tasks))

    async def list_tasks(self) -> TasksResponse:
        """返回任务列表和统计。"""
        async with self._lock:
            return await self._list_locked()

    async def subscribe(self) -> asyncio.Queue[Event | None]:
        """在同一状态锁下读取快照并订阅后续事件。"""
        async with self._lock:
            return await self.events.connect(await self._list_locked())

    async def _require_task(self, task_id: str) -> DownloadTask:
        """读取任务，或报告任务不存在。"""
        task = await self.db.get_task(task_id)
        if task is None:
            raise TaskNotFound("下载任务不存在")
        return task

    async def _publish_locked(self, task: DownloadTask) -> DownloadTask:
        """持久化最新任务状态，再广播给订阅方。"""
        task = task.model_copy(update={"updated_at": datetime.now(UTC)})
        await self.db.update_task(task)
        await self.events.task_update(task, await self._summary_locked())
        return task

    async def _transition_locked(
        self, task: DownloadTask, status: TaskStatus, **fields: Any
    ) -> DownloadTask:
        """提交状态转换，并清除离开下载状态时的即时速率。"""
        if status != TaskStatus.DOWNLOADING:
            fields.update(speed_bps=0.0, speed_text="0 B/s", eta_seconds=None)
        return await self._publish_locked(task.model_copy(update={"status": status, **fields}))

    async def create_task(self, request: CreateTaskRequest) -> DownloadTask:
        """持久化新任务及其输入，再异步派发下载。"""
        async with self._commands, self._lock:
            self._ensure_running()
            now = datetime.now(UTC)
            task = DownloadTask(
                id=f"tsk-{uuid4().hex}",
                created_at=now,
                updated_at=now,
                **request.model_dump(exclude={"payload", "options"}),
            )
            await self.db.insert_task(task, request.payload, request.options)
            await self.events.task_update(task, await self._summary_locked())
            await self._dispatch_locked()
            return task

    def _ensure_running(self) -> None:
        """在服务关闭后拒绝接收新的下载。"""
        if self._closing:
            raise TaskStateError("下载服务正在关闭")

    def _request_stop_locked(
        self, task: DownloadTask, *, cancel: bool = False
    ) -> _Execution | None:
        """通知当前执行停止后续状态变更。"""
        execution = self._active.get(task.id)
        if execution is not None:
            execution.stop_engine = execution.engine_running
            event = execution.cancel_event if cancel else execution.pause_event
            event.set()
        return execution

    async def _stop_execution(self, execution: _Execution) -> None:
        """调用外部引擎停止钩子，并等待本地协程释放资源。"""
        worker = execution.worker
        if worker is None:
            return
        try:
            if execution.stop_engine and execution.engine is not None:
                if execution.cancel_event.is_set():
                    await execution.engine.cancel(execution.task.id)
                else:
                    await execution.engine.pause(execution.task.id)
        except Exception:
            logger.exception("引擎停止任务失败：%s", execution.task.id)
        finally:
            if not worker.done():
                worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            await self._release(execution)

    async def _pause_locked(self, task: DownloadTask) -> tuple[DownloadTask, _Execution | None]:
        """持久化暂停状态，保留本次执行的最新进度。"""
        execution = self._request_stop_locked(task)
        latest = execution.task if execution is not None else task
        return await self._transition_locked(latest, TaskStatus.PAUSED), execution

    async def pause_task(self, task_id: str) -> DownloadTask:
        """暂停排队或执行中的任务。"""
        async with self._commands:
            async with self._lock:
                task = await self._require_task(task_id)
                if task.status == TaskStatus.PAUSED:
                    return task
                if task.status not in _PAUSABLE_STATUSES:
                    raise TaskStateError("当前任务状态无法暂停")
                task, execution = await self._pause_locked(task)
            if execution is not None:
                await self._stop_execution(execution)
            return task

    async def _queue_locked(self, task: DownloadTask, *, reset: bool = False) -> DownloadTask:
        """清理错误信息，将任务重新放入下载队列。"""
        fields: dict[str, Any] = {"error_message": None}
        if reset and not (task.status == TaskStatus.FAILED and task.category == "movie" and task.save_path):
            fields.update(
                progress=0.0, downloaded_bytes=0, total_bytes=None, files_done=0,
                files_total=None, detail_text="", save_path=None,
            )
        return await self._transition_locked(task, TaskStatus.QUEUED, **fields)

    async def resume_task(self, task_id: str) -> DownloadTask:
        """恢复已暂停的任务。"""
        async with self._commands, self._lock:
            self._ensure_running()
            task = await self._require_task(task_id)
            if task.status in _PAUSABLE_STATUSES:
                return task
            if task.status != TaskStatus.PAUSED:
                raise TaskStateError("只有已暂停的任务可以恢复")
            task = await self._queue_locked(task)
            await self._dispatch_locked()
            return task

    async def retry_task(self, task_id: str) -> DownloadTask:
        """重新排队失败或已取消的任务。"""
        async with self._commands, self._lock:
            self._ensure_running()
            task = await self._require_task(task_id)
            if task.status in _PAUSABLE_STATUSES:
                return task
            if task.status not in _RETRYABLE_STATUSES:
                raise TaskStateError("只有失败或已取消的任务可以重试")
            task = await self._queue_locked(task, reset=True)
            await self._dispatch_locked()
            return task

    async def delete_task(self, task_id: str) -> None:
        """停止任务执行并删除队列记录。"""
        async with self._commands:
            async with self._lock:
                task = await self._require_task(task_id)
                execution = self._request_stop_locked(task, cancel=True)
                if task.status in _PAUSABLE_STATUSES:
                    latest = execution.task if execution is not None else task
                    cancelled = latest.model_copy(update={
                        "status": TaskStatus.CANCELLED,
                        "speed_bps": 0.0,
                        "speed_text": "0 B/s",
                        "eta_seconds": None,
                        "updated_at": datetime.now(UTC),
                    })
                    await self.db.update_task(cancelled)
            if execution is not None:
                await self._stop_execution(execution)
            elif task.status == TaskStatus.PAUSED:
                engine = self.engines.get(task.engine)
                if engine is not None:
                    try:
                        await engine.cancel(task_id)
                    except Exception:
                        logger.exception("引擎取消已暂停任务失败：%s", task_id)
            async with self._lock:
                await self.db.delete_task(task_id)
                await self.events.task_deleted(task_id, await self._summary_locked())

    async def clear_completed(self) -> int:
        """清理已完成和已取消的任务记录，并广播最新任务快照。"""
        async with self._commands, self._lock:
            removed = await self.db.clear_completed()
            snapshot = await self._list_locked()
            await self.events.broadcast({"type": "snapshot", **snapshot.model_dump(mode="json")})
            return removed

    @staticmethod
    def _delete_task_files(save_path: str | None, download_root: Path) -> bool:
        """安全删除位于下载根目录内的单个任务文件或任务目录，严防路径穿越。"""
        if not save_path:
            return False
        try:
            root = download_root.resolve()
            target = Path(save_path).resolve()
            if target == root or not target.is_relative_to(root) or not target.exists():
                return False
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
            return True
        except OSError:
            logger.warning("删除任务源文件失败：%s", save_path)
            return False

    async def clear_inactive(self, *, delete_files: bool = False) -> tuple[int, int, int]:
        """删除除正在下载/处理中之外的所有任务，可选同时安全删除源文件。"""
        async with self._commands:
            async with self._lock:
                all_tasks = await self.db.list_tasks()
                settings = await self.db.get_settings()
                download_root = Path(settings.download_dir)
                removable = [t for t in all_tasks if t.status not in _ACTIVE_STATUSES]
                skipped_active = len(all_tasks) - len(removable)
                queued = [task for task in removable if task.status == TaskStatus.QUEUED]
                stopping = []
                if queued:
                    await self.db.pause_queued_tasks()
                    for task in queued:
                        if execution := self._request_stop_locked(task, cancel=True):
                            stopping.append(execution)

            await asyncio.gather(*(self._stop_execution(execution) for execution in stopping))
            deleted_files = 0
            for task in removable:
                if task.status == TaskStatus.PAUSED:
                    engine = self.engines.get(task.engine)
                    if engine is not None:
                        try:
                            await engine.cancel(task.id)
                        except Exception:
                            logger.exception("清理队列时取消已暂停任务失败：%s", task.id)
                if delete_files and task.save_path:
                    if await asyncio.to_thread(self._delete_task_files, task.save_path, download_root):
                        deleted_files += 1

            async with self._lock:
                removed = await self.db.delete_tasks([task.id for task in removable])
                snapshot = await self._list_locked()
                await self.events.broadcast({"type": "snapshot", **snapshot.model_dump(mode="json")})
                return removed, deleted_files, skipped_active

    async def pause_all(self) -> int:
        """暂停所有正在排队或执行的任务。"""
        async with self._commands:
            return await self._pause_many(_PAUSABLE_STATUSES)

    async def _pause_many(self, statuses: frozenset[TaskStatus]) -> int:
        """批量写入暂停状态后，等待所有已启动任务停止。"""
        executions = []
        async with self._lock:
            tasks = [task for task in await self.db.list_tasks() if task.status in statuses]
            for task in tasks:
                _, execution = await self._pause_locked(task)
                if execution is not None:
                    executions.append(execution)
        await asyncio.gather(*(self._stop_execution(execution) for execution in executions))
        return len(tasks)

    async def resume_all(self) -> int:
        """恢复所有已暂停的任务。"""
        async with self._commands, self._lock:
            self._ensure_running()
            paused = await self.db.list_tasks(TaskStatus.PAUSED)
            for task in paused:
                await self._queue_locked(task)
            await self._dispatch_locked()
            return len(paused)

    async def shutdown(self) -> None:
        """停止派发并暂停已经获得执行槽位的任务。"""
        async with self._commands:
            async with self._lock:
                if self._closing:
                    return
                self._closing = True
                executions = list(self._active.values())
                for execution in executions:
                    if execution.task.status in _PAUSABLE_STATUSES:
                        await self._pause_locked(execution.task)
            await asyncio.gather(*(self._stop_execution(execution) for execution in executions))

    async def _progress(self, execution: _Execution, update: ProgressUpdate) -> None:
        """合并最近进度，并按间隔或状态变更发布。"""
        async with self._lock:
            if execution.stopping or execution.task.status != TaskStatus.DOWNLOADING:
                return
            fields = {
                name: value
                for name in (
                    "progress", "speed_bps", "total_bytes", "downloaded_bytes",
                    "files_done", "files_total", "eta_seconds", "detail_text",
                )
                if (value := getattr(update, name)) is not None
            }
            if update.progress is not None:
                fields["progress"] = min(100.0, max(0.0, update.progress))
            if update.speed_bps is not None:
                fields["speed_bps"] = max(0.0, update.speed_bps)
                fields["speed_text"] = format_speed(fields["speed_bps"])
            execution.task = execution.task.model_copy(update=fields)
            if update.status_hint in _STOP_HINTS:
                error = None
                if update.status_hint == TaskStatus.FAILED:
                    error = update.detail_text or "下载引擎报告执行失败，请检查后重试"
                execution.task = await self._transition_locked(
                    execution.task, update.status_hint, error_message=error
                )
                raise _EngineStopped
            now = monotonic()
            if now - execution.last_emit >= _PROGRESS_INTERVAL:
                execution.task = await self._publish_locked(execution.task)
                execution.last_emit = monotonic()

    @staticmethod
    def _result_path(path: Path, settings: AppSettings) -> Path:
        """验证引擎或后处理器返回的实际路径仍在下载目录内。"""
        resolved = path.resolve()
        if ".." in path.parts or not resolved.is_relative_to(Path(settings.download_dir).resolve()):
            raise EngineError("任务结果路径超出下载目录")
        return resolved

    async def _run(self, execution: _Execution) -> None:
        """执行一次从解析到完成的任务生命周期。"""
        task_id = execution.task.id
        try:
            async with self._lock:
                if execution.stopping:
                    return
                execution.task = await self._transition_locked(execution.task, TaskStatus.RESOLVING)
                settings = await self.db.get_settings()
                payload, options = await self.db.get_task_inputs(task_id)

            saved = await asyncio.to_thread(_saved_movie, execution.task, settings) if execution.task.save_path else None
            if saved:
                path, size = saved
            else:
                engine = execution.engine
                if engine is None or not await engine.is_available():
                    name = self.engines.display_name(execution.task.engine)
                    raise EngineError(f"下载引擎 {name} 不可用，请安装或配置后重试")
                async with self._lock:
                    if execution.stopping:
                        return
                    reset = dict(progress=0.0, downloaded_bytes=0, total_bytes=None, detail_text="") if execution.task.save_path else {}
                    execution.task = await self._transition_locked(execution.task, TaskStatus.DOWNLOADING, save_path=None, **reset)
                    execution.engine_running = True
                    execution.last_emit = monotonic()
                try:
                    path = await engine.download(
                        execution.task, payload, options, settings,
                        lambda update: self._progress(execution, update),
                        execution.cancel_event, execution.pause_event,
                    )
                finally:
                    execution.engine_running = False

            if execution.stopping:
                return
            path = self._result_path(path, settings)
            receipt = ""
            postprocessor = self.postprocessor
            if postprocessor is not None:
                async with self._lock:
                    if execution.stopping:
                        return
                    execution.task = await self._transition_locked(
                        execution.task, TaskStatus.POSTPROCESSING, save_path=str(path), detail_text="正在处理并归档媒体",
                        **({"progress": 100.0, "total_bytes": size, "downloaded_bytes": size} if saved else {}),
                    )
                processed = await postprocessor(execution.task, path, options, settings)
                if isinstance(processed, ArchivedMovie):
                    receipt = processed.detail_text
                    processed = processed.path
                if processed is not None:
                    path = self._result_path(processed, settings)

            async with self._lock:
                if not execution.stopping:
                    execution.task = await self._transition_locked(
                        execution.task, TaskStatus.COMPLETED, progress=100.0, save_path=str(path), detail_text=receipt
                    )
        except _EngineStopped:
            pass
        except asyncio.CancelledError:
            async with self._lock:
                if not execution.stopping and execution.task.status in _ACTIVE_STATUSES:
                    execution.task = await self._transition_locked(execution.task, TaskStatus.CANCELLED)
        except Exception as exc:
            message = "任务执行失败，请检查下载设置后重试"
            if isinstance(exc, EngineError):
                message = str(exc)
            else:
                logger.exception("任务执行失败：%s", task_id)
                if execution.task.status == TaskStatus.POSTPROCESSING:
                    message = "文件后处理失败，请检查后处理设置后重试"
            async with self._lock:
                if not execution.stopping and execution.task.status in _ACTIVE_STATUSES:
                    execution.task = await self._transition_locked(
                        execution.task, TaskStatus.FAILED, error_message=message
                    )
        finally:
            await self._release(execution)
