"""任务 WebSocket 事件广播。"""

import asyncio
from threading import Lock
from typing import Any, Literal

from app.core.models import DownloadTask, TaskSummary, TasksResponse

Event = dict[str, Any]


class EventBroadcaster:
    """为每个 WebSocket 连接维护独立队列，按发布顺序交付事件。"""

    def __init__(self) -> None:
        self._lock = Lock()
        self._clients: dict[asyncio.Queue[Event | None], asyncio.AbstractEventLoop] = {}

    async def connect(self, snapshot: TasksResponse) -> asyncio.Queue[Event | None]:
        """订阅事件，并将任务快照放在队列首位。"""
        queue: asyncio.Queue[Event | None] = asyncio.Queue(maxsize=128)
        queue.put_nowait({"type": "snapshot", **snapshot.model_dump(mode="json")})
        with self._lock:
            self._clients[queue] = asyncio.get_running_loop()
        return queue

    async def disconnect(self, queue: asyncio.Queue[Event | None]) -> None:
        """移除断开的客户端。"""
        with self._lock:
            self._clients.pop(queue, None)

    async def broadcast(self, event: Event) -> None:
        """将发布操作按顺序交给每个连接所属的事件循环。"""
        with self._lock:
            for queue, loop in tuple(self._clients.items()):
                try:
                    loop.call_soon_threadsafe(self._deliver, queue, event)
                except RuntimeError:
                    self._clients.pop(queue, None)

    def _deliver(self, queue: asyncio.Queue[Event | None], event: Event) -> None:
        """向仍连接的客户端投递一帧，积压过多时请求重连。"""
        with self._lock:
            if queue not in self._clients:
                return
            if not queue.full():
                queue.put_nowait(event)
                return
            del self._clients[queue]
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait(None)

    async def task_update(self, task: DownloadTask, summary: TaskSummary) -> None:
        """发布单个任务更新和当前队列统计。"""
        await self.broadcast({
            "type": "task_update",
            "task": task.model_dump(mode="json"),
            "summary": summary.model_dump(mode="json"),
        })

    async def task_deleted(self, task_id: str, summary: TaskSummary) -> None:
        """通知客户端移除任务并刷新队列统计。"""
        await self.broadcast({
            "type": "task_deleted",
            "task_id": task_id,
            "summary": summary.model_dump(mode="json"),
        })

    async def toast(self, level: Literal["info", "success", "warn", "error"], message: str) -> None:
        """发布系统通知。"""
        await self.broadcast({"type": "toast", "level": level, "message": message})
