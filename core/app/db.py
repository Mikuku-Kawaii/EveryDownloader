"""控制面的 SQLite 异步仓储。"""

import asyncio
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from time import time
from typing import Any
from uuid import uuid4

import aiosqlite
from pydantic import SecretStr

from app.core.models import AppSettings, CloudFavorite, CloudHistoryEntry, DownloadTask, RssSubscription, TaskStatus
from app.core.music_credentials import PERSISTENT, crypt_session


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
CREATE TABLE IF NOT EXISTS music_accounts (
    provider TEXT PRIMARY KEY,
    nickname TEXT NOT NULL,
    credential BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS media_cache (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cloud_accounts (
    id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    name TEXT NOT NULL,
    credential TEXT NOT NULL,
    is_default INTEGER NOT NULL CHECK (is_default IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS cloud_default_account_idx
    ON cloud_accounts (platform) WHERE is_default = 1;
CREATE TRIGGER IF NOT EXISTS cloud_default_account_on_insert
BEFORE INSERT ON cloud_accounts WHEN NEW.is_default = 1
BEGIN
    UPDATE cloud_accounts SET is_default = 0, updated_at = NEW.updated_at
    WHERE platform = NEW.platform AND is_default = 1;
END;
CREATE TRIGGER IF NOT EXISTS cloud_default_account_on_update
BEFORE UPDATE OF is_default ON cloud_accounts WHEN NEW.is_default = 1
BEGIN
    UPDATE cloud_accounts SET is_default = 0, updated_at = NEW.updated_at
    WHERE platform = NEW.platform AND is_default = 1 AND id != NEW.id;
END;
CREATE TABLE IF NOT EXISTS cloud_favorites (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    platform TEXT NOT NULL,
    url TEXT NOT NULL,
    passcode TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cloud_history (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    platform TEXT NOT NULL,
    url TEXT NOT NULL,
    passcode TEXT NOT NULL,
    parsed_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS cloud_history_limit
AFTER INSERT ON cloud_history
BEGIN
    DELETE FROM cloud_history WHERE rowid IN (
        SELECT rowid FROM cloud_history ORDER BY rowid DESC LIMIT -1 OFFSET 50
    );
END;
"""
_TASK_COLUMNS = tuple(DownloadTask.model_fields)


@dataclass(frozen=True, slots=True)
class CloudAccountRecord:
    """仅供仓储和网盘驱动使用的账号记录。"""

    id: str
    platform: str
    name: str
    credential: str = field(repr=False)
    is_default: bool
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: aiosqlite.Row) -> "CloudAccountRecord":
        """将 SQLite 布尔标记转换为账号记录。"""
        return cls(**{**dict(row), "is_default": bool(row["is_default"])})


class Database:
    """管理一个异步连接及任务、设置、订阅、缓存的读写。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._connection: aiosqlite.Connection | None = None
        self._rss_lock = asyncio.Lock()
        self.music_nickname = ""
        self.music_session: SecretStr | None = None
        self.music_expired = False
        self.music_revision = ""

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
            record = await self._fetchone("SELECT nickname, credential FROM music_accounts WHERE provider='netease'")
            if record and PERSISTENT:
                self.music_nickname = record["nickname"]
                try:
                    self.music_session = SecretStr(crypt_session(record["credential"], decrypt=True).decode())
                    self.music_revision = uuid4().hex
                except (OSError, UnicodeError):
                    self.music_expired = True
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

    async def list_tasks(self, status: TaskStatus | None = None, *, limit: int | None = None) -> list[DownloadTask]:
        """按创建顺序读取任务，派发队列时只取可以执行的前几项。"""
        sql = f"SELECT {', '.join(_TASK_COLUMNS)} FROM tasks"
        parameters = ()
        if status is not None:
            sql += " WHERE status = ?"
            parameters = (status,)
        sql += " ORDER BY created_at, id"
        if limit is not None:
            sql += " LIMIT ?"
            parameters += (min(limit, 2**63 - 1),)
        async with self.connection.execute(sql, parameters) as cursor:
            return [DownloadTask.model_validate(dict(row)) for row in await cursor.fetchall()]

    async def task_activity(self, statuses: frozenset[TaskStatus]) -> tuple[int, float]:
        """按状态索引统计活动任务及总速率，避免载入历史下载记录。"""
        placeholders = ", ".join("?" for _ in statuses)
        row = await self._fetchone(
            f"SELECT COUNT(*), TOTAL(speed_bps) FROM tasks WHERE status IN ({placeholders})", tuple(statuses),
        )
        return row[0], row[1]

    async def pause_queued_tasks(self) -> None:
        """在批量清理前暂停尚未启动的任务，避免它们在回收外部引擎期间被派发。"""
        await self._execute(
            "UPDATE tasks SET status = 'paused', updated_at = ? WHERE status = 'queued'",
            (datetime.now(UTC).isoformat(),),
        )

    async def get_task_inputs(self, task_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """读取任务的引擎载荷和执行选项。"""
        row = await self._fetchone("SELECT payload_json, options_json FROM tasks WHERE id = ?", (task_id,))
        if row is None:
            raise KeyError(task_id)
        return json.loads(row["payload_json"]), json.loads(row["options_json"])

    async def delete_task(self, task_id: str) -> bool:
        """按 ID 移除任务记录。"""
        return bool(await self._execute("DELETE FROM tasks WHERE id = ?", (task_id,)))

    async def delete_tasks(self, task_ids: list[str]) -> int:
        """分批删除清理快照内的任务，限制每条 SQL 的参数数目。"""
        removed = 0
        for start in range(0, len(task_ids), 500):
            batch = tuple(task_ids[start:start + 500])
            placeholders = ", ".join("?" for _ in batch)
            removed += await self._execute(f"DELETE FROM tasks WHERE id IN ({placeholders})", batch)
        return removed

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
        settings = AppSettings.model_validate_json(row["settings_json"])
        settings._netease_session = self.music_session
        settings._music_revision = self.music_revision
        return settings

    async def save_music_session(self, cookie: str = "", nickname: str = "", *, expired: bool = False) -> None:
        """原子替换账号凭据，并切换权限搜索结果的缓存版本。"""
        if cookie and PERSISTENT:
            encrypted = crypt_session(cookie.encode())
            await self._execute("INSERT OR REPLACE INTO music_accounts VALUES ('netease', ?, ?)", (nickname, encrypted))
        else:
            await self._execute("DELETE FROM music_accounts WHERE provider='netease'")
        self.music_nickname = nickname
        self.music_session = SecretStr(cookie) if cookie else None
        self.music_expired = expired
        self.music_revision = uuid4().hex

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

    async def cloud_account_counts(self) -> dict[str, int]:
        """统计各平台的已保存账号数。"""
        async with self.connection.execute(
            "SELECT platform, COUNT(*) FROM cloud_accounts GROUP BY platform"
        ) as cursor:
            return dict(await cursor.fetchall())

    async def list_cloud_accounts(self) -> list[CloudAccountRecord]:
        """读取账号列表，先展示同平台的默认账号。"""
        async with self.connection.execute(
            "SELECT * FROM cloud_accounts ORDER BY platform, is_default DESC, rowid"
        ) as cursor:
            return [CloudAccountRecord.from_row(row) for row in await cursor.fetchall()]

    async def get_cloud_account(self, account_id: str) -> CloudAccountRecord | None:
        """按 ID 读取单个账号及其凭证。"""
        row = await self._fetchone("SELECT * FROM cloud_accounts WHERE id = ?", (account_id,))
        return CloudAccountRecord.from_row(row) if row is not None else None

    async def get_default_cloud_account(self, platform: str) -> CloudAccountRecord | None:
        """读取平台的默认账号，未指定默认账号时使用最早保存的账号。"""
        row = await self._fetchone(
            "SELECT * FROM cloud_accounts WHERE platform = ? ORDER BY is_default DESC, rowid LIMIT 1",
            (platform,),
        )
        return CloudAccountRecord.from_row(row) if row is not None else None

    async def insert_cloud_account(self, account: CloudAccountRecord) -> bool:
        """原子插入账号。重试同一登录时跳过插入及其默认账号触发器。"""
        return bool(await self._execute(
            """
            INSERT INTO cloud_accounts (id, platform, name, credential, is_default, created_at, updated_at)
            SELECT ?, ?, ?, ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM cloud_accounts WHERE id = ?)
            """,
            (
                account.id, account.platform, account.name, account.credential,
                account.is_default, account.created_at, account.updated_at, account.id,
            ),
        ))

    async def update_cloud_account(
        self, account_id: str, *, name: str | None, credential: str | None, is_default: bool | None,
    ) -> CloudAccountRecord | None:
        """原子更新指定字段，保留未提交的名称、凭证或默认标记。"""
        row = await self._fetchone(
            """
            UPDATE cloud_accounts SET name = COALESCE(?, name), credential = COALESCE(?, credential),
                is_default = COALESCE(?, is_default), updated_at = ?
            WHERE id = ? RETURNING *
            """,
            (name, credential, is_default, datetime.now(UTC).isoformat(), account_id),
        )
        return CloudAccountRecord.from_row(row) if row is not None else None

    async def delete_cloud_account(self, account_id: str) -> bool:
        """移除指定账号及其凭证。"""
        return bool(await self._execute("DELETE FROM cloud_accounts WHERE id = ?", (account_id,)))

    async def list_cloud_favorites(self) -> list[CloudFavorite]:
        """按添加时间倒序读取网盘收藏。"""
        async with self.connection.execute("SELECT * FROM cloud_favorites ORDER BY rowid DESC") as cursor:
            return [CloudFavorite.model_validate(dict(row)) for row in await cursor.fetchall()]

    async def insert_cloud_favorite(self, favorite: CloudFavorite) -> None:
        """持久化一条网盘收藏。"""
        await self._execute(
            "INSERT INTO cloud_favorites (id, title, platform, url, passcode, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (favorite.id, favorite.title, favorite.platform, favorite.url, favorite.passcode, favorite.created_at.isoformat()),
        )

    async def delete_cloud_favorite(self, favorite_id: str) -> bool:
        """按 ID 删除一条网盘收藏。"""
        return bool(await self._execute("DELETE FROM cloud_favorites WHERE id = ?", (favorite_id,)))

    async def list_cloud_history(self) -> list[CloudHistoryEntry]:
        """按解析时间倒序读取最近 50 条历史。"""
        async with self.connection.execute("SELECT * FROM cloud_history ORDER BY rowid DESC LIMIT 50") as cursor:
            return [CloudHistoryEntry.model_validate(dict(row)) for row in await cursor.fetchall()]

    async def insert_cloud_history(self, entry: CloudHistoryEntry) -> None:
        """保存一次成功的分享解析并淘汰超出上限的历史。"""
        await self._execute(
            "INSERT INTO cloud_history (id, title, platform, url, passcode, parsed_at) VALUES (?, ?, ?, ?, ?, ?)",
            (entry.id, entry.title, entry.platform, entry.url, entry.passcode, entry.parsed_at.isoformat()),
        )

    async def clear_cloud_history(self) -> None:
        """清空全部网盘解析历史。"""
        await self._execute("DELETE FROM cloud_history")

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

    async def clear_cache_prefix(self, prefix: str) -> None:
        """清理指定接口的缓存，保留 RSS 等其他服务的持久记录。"""
        await self._execute("DELETE FROM media_cache WHERE substr(key, 1, length(?)) = ?", (prefix, prefix))
