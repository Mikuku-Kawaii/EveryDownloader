"""控制面的 SQLite 异步仓储。"""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from time import time
from typing import Any

import aiosqlite

from app.core.models import AppSettings, DownloadTask, RssSubscription, TaskStatus


_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    subtype TEXT,
    provider TEXT NOT NULL,
    engine TEXT NOT NULL,
    engine_badge TEXT NOT NULL,
    status TEXT NOT NULL,
    progress REAL NOT NULL,
    speed_bps REAL NOT NULL,
    speed_text TEXT NOT NULL,
    total_bytes INTEGER,
    downloaded_bytes INTEGER NOT NULL,
    files_done INTEGER NOT NULL,
    files_total INTEGER,
    eta_seconds INTEGER,
    detail_text TEXT NOT NULL,
    save_path TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    options_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tasks_status_created_idx ON tasks(status, created_at, id);
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    settings_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rss_subscriptions (
    id TEXT PRIMARY KEY,
    subscription_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS media_cache (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    expires_at REAL NOT NULL
);
"""
_TASK_COLUMNS = tuple(DownloadTask.model_fields)


class Database:
    """管理一个异步连接及任务、设置、订阅、缓存的读写。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._connection: aiosqlite.Connection | None = None
        self._rss_lock = asyncio.Lock()

    @property
    def connection(self) -> aiosqlite.Connection:
        """返回已打开的连接。"""
        if self._connection is None:
            raise RuntimeError("数据库尚未打开")
        return self._connection

    async def open(self) -> None:
        """初始化数据库，并在首次启动时写入默认设置。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = await aiosqlite.connect(self.path, isolation_level=None)
        self.connection.row_factory = aiosqlite.Row
        try:
            async with self.connection.executescript(
                "PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;" + _SCHEMA
            ):
                pass
            await self._execute(
                "INSERT OR IGNORE INTO settings (id, settings_json) VALUES (1, ?)",
                (AppSettings().model_dump_json(),),
            )
        except BaseException:
            await self.close()
            raise

    async def close(self) -> None:
        """关闭 SQLite 连接。"""
        if self._connection is not None:
            await self._connection.close()
            self._connection = None

    async def _execute(self, sql: str, parameters: tuple = ()) -> int:
        """执行写入语句并返回受影响的行数。"""
        async with self.connection.execute(sql, parameters) as cursor:
            return cursor.rowcount

    async def _fetchone(self, sql: str, parameters: tuple = ()) -> aiosqlite.Row | None:
        """读取查询的第一行。"""
        async with self.connection.execute(sql, parameters) as cursor:
            return await cursor.fetchone()

    async def recover_interrupted_tasks(self) -> int:
        """暂停上次进程退出时尚在执行的任务，并清除即时速度。"""
        return await self._execute(
            """
            UPDATE tasks SET status = ?, speed_bps = 0, speed_text = '0 B/s',
                eta_seconds = NULL, updated_at = ?
            WHERE status IN ('downloading', 'resolving', 'postprocessing')
            """,
            (TaskStatus.PAUSED, datetime.now(UTC).isoformat()),
        )

    async def insert_task(
        self, task: DownloadTask, payload: dict[str, Any], options: dict[str, Any]
    ) -> None:
        """保存新任务及其下载参数。"""
        columns = (*_TASK_COLUMNS, "payload_json", "options_json")
        values = task.model_dump(mode="json")
        placeholders = ", ".join("?" for _ in columns)
        await self._execute(
            f"INSERT INTO tasks ({', '.join(columns)}) VALUES ({placeholders})",
            (
                *(values[column] for column in _TASK_COLUMNS),
                json.dumps(payload, ensure_ascii=False),
                json.dumps(options, ensure_ascii=False),
            ),
        )

    async def update_task(self, task: DownloadTask) -> None:
        """保存任务进度和状态，保留创建时的下载参数。"""
        columns = _TASK_COLUMNS[1:]
        values = task.model_dump(mode="json")
        assignments = ", ".join(f"{column} = ?" for column in columns)
        await self._execute(
            f"UPDATE tasks SET {assignments} WHERE id = ?",
            (*(values[column] for column in columns), task.id),
        )

    async def get_task(self, task_id: str) -> DownloadTask | None:
        """按 ID 读取一个任务。"""
        row = await self._fetchone(f"SELECT {', '.join(_TASK_COLUMNS)} FROM tasks WHERE id = ?", (task_id,))
        return DownloadTask.model_validate(dict(row)) if row is not None else None

    async def list_tasks(self, status: TaskStatus | None = None) -> list[DownloadTask]:
        """按创建顺序列出任务，可限定一个状态。"""
        sql = f"SELECT {', '.join(_TASK_COLUMNS)} FROM tasks"
        parameters = ()
        if status is not None:
            sql += " WHERE status = ?"
            parameters = (status,)
        async with self.connection.execute(f"{sql} ORDER BY created_at, id", parameters) as cursor:
            return [DownloadTask.model_validate(dict(row)) for row in await cursor.fetchall()]

    async def get_task_inputs(self, task_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """读取任务的引擎载荷和执行选项。"""
        row = await self._fetchone("SELECT payload_json, options_json FROM tasks WHERE id = ?", (task_id,))
        if row is None:
            raise KeyError(task_id)
        return json.loads(row["payload_json"]), json.loads(row["options_json"])

    async def delete_task(self, task_id: str) -> bool:
        """按 ID 移除任务记录。"""
        return bool(await self._execute("DELETE FROM tasks WHERE id = ?", (task_id,)))

    async def clear_completed(self) -> int:
        """删除已完成和已取消的任务记录，返回删除数量。"""
        return await self._execute(
            "DELETE FROM tasks WHERE status IN (?, ?)", (TaskStatus.COMPLETED, TaskStatus.CANCELLED),
        )

    async def get_settings(self) -> AppSettings:
        """读取持久化的应用设置。"""
        row = await self._fetchone("SELECT settings_json FROM settings WHERE id = 1")
        if row is None:
            raise RuntimeError("应用设置尚未初始化")
        return AppSettings.model_validate_json(row["settings_json"])

    async def save_settings(self, settings: AppSettings) -> None:
        """保存应用设置。"""
        await self._execute(
            "UPDATE settings SET settings_json = ? WHERE id = 1", (settings.model_dump_json(),)
        )

    async def list_subscriptions(self) -> list[RssSubscription]:
        """按添加顺序列出 RSS 订阅。"""
        async with self.connection.execute(
            "SELECT subscription_json FROM rss_subscriptions ORDER BY rowid"
        ) as cursor:
            return [RssSubscription.model_validate_json(row[0]) for row in await cursor.fetchall()]

    async def get_subscription(self, sub_id: str) -> RssSubscription | None:
        """按 ID 读取一个 RSS 订阅。"""
        row = await self._fetchone(
            "SELECT subscription_json FROM rss_subscriptions WHERE id = ?", (sub_id,)
        )
        return RssSubscription.model_validate_json(row[0]) if row is not None else None

    async def insert_subscription(self, subscription: RssSubscription) -> None:
        """写入一个新订阅。"""
        await self._execute(
            "INSERT INTO rss_subscriptions (id, subscription_json) VALUES (?, ?)",
            (subscription.id, subscription.model_dump_json()),
        )

    async def update_subscription(self, sub_id: str, changes: dict[str, Any]) -> RssSubscription | None:
        """合并订阅的指定字段，保留其他字段及同步状态。"""
        async with self._rss_lock:
            subscription = await self.get_subscription(sub_id)
            if subscription is None:
                return None
            updated = RssSubscription.model_validate({**subscription.model_dump(), **changes, "id": sub_id})
            await self._execute(
                "UPDATE rss_subscriptions SET subscription_json = ? WHERE id = ?",
                (updated.model_dump_json(), sub_id),
            )
            return updated

    async def delete_subscription(self, sub_id: str) -> bool:
        """移除一个 RSS 订阅。"""
        async with self._rss_lock:
            return bool(await self._execute("DELETE FROM rss_subscriptions WHERE id = ?", (sub_id,)))

    async def set_cache(self, key: str, value: Any, ttl_seconds: float) -> None:
        """缓存 JSON 值并设置保留时长。"""
        await self._execute(
            """
            INSERT INTO media_cache (key, value_json, expires_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, expires_at=excluded.expires_at
            """,
            (key, json.dumps(value, ensure_ascii=False), time() + ttl_seconds),
        )

    async def get_cache(self, key: str) -> Any:
        """读取未过期的缓存值。"""
        row = await self._fetchone(
            "SELECT value_json FROM media_cache WHERE key = ? AND expires_at > ?", (key, time())
        )
        return json.loads(row[0]) if row is not None else None
