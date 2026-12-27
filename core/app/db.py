"""控制面的 SQLite 异步仓储。"""

import asyncio
import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from time import time
from typing import Any, Literal
from uuid import uuid4

import aiosqlite
from pydantic import SecretStr

from app.core import proxy
from app.core.models import (
    CREDENTIAL_URL_FIELDS,
    SENSITIVE_SETTING_FIELDS,
    AppSettings,
    CloudFavorite,
    CloudHistoryEntry,
    DownloadTask,
    RssSubscription,
    TaskStatus,
)
from app.core.vault import PERSISTENT, VaultError, crypt_bytes, decrypt_secret, encrypt_secret, needs_migration

logger = logging.getLogger(__name__)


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
    error_code TEXT,
    recovery_action TEXT,
    sub_files TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    options_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tasks_status_created_idx ON tasks(status, created_at, id);
CREATE TABLE IF NOT EXISTS task_artifacts (
    task_id TEXT NOT NULL,
    path TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('staging', 'archived', 'referenced')),
    PRIMARY KEY (task_id, path, kind),
    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS task_artifacts_path_idx ON task_artifacts(path);
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    settings_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rss_subscriptions (
    id TEXT PRIMARY KEY,
    subscription_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rss_seen_entries (
    entry_key TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    updated_at REAL NOT NULL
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
CREATE TABLE IF NOT EXISTS game_library (
    key TEXT PRIMARY KEY,
    snapshot TEXT NOT NULL,
    favorite INTEGER NOT NULL DEFAULT 0,
    executable TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL DEFAULT '',
    seconds INTEGER NOT NULL DEFAULT 0,
    folder TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    updated INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS game_archives (
    task_id TEXT PRIMARY KEY,
    game_key TEXT NOT NULL REFERENCES game_library(key) ON DELETE CASCADE,
    folder TEXT NOT NULL,
    kind TEXT NOT NULL,
    method TEXT NOT NULL,
    provider TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS game_archives_key_idx ON game_archives(game_key);
CREATE TABLE IF NOT EXISTS game_secrets (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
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
_PROTECTED_TASK_HEADERS = frozenset({"cookie", "authorization", "proxy-authorization"})
_SENSITIVE_EXTRA_TOKENS = (
    "token", "cookie", "auth", "secret", "passcode", "sign", "sig", "key", "pwd", "password", "credential", "session",
)


def _transform_secret_value(value: Any, *, decrypt: bool) -> Any:
    """对单个非空字符串凭证进行透明加解密。"""
    if not isinstance(value, str) or not value:
        return value
    if decrypt:
        if not value.startswith(("dpapi:v1:", "plain:v1:")):
            return value
        try:
            return decrypt_secret(value)
        except VaultError:
            logger.warning("任务内保护凭证无法解密，已按空值处理")
            return ""
    return encrypt_secret(value)


def _transform_task_headers(headers: Any, *, decrypt: bool) -> Any:
    """加解密任务请求头中的 Cookie/Authorization 等敏感字段。"""
    if not isinstance(headers, dict):
        return headers
    transformed: dict[str, Any] = {}
    for key, val in headers.items():
        if isinstance(key, str) and key.lower() in _PROTECTED_TASK_HEADERS and isinstance(val, str) and val:
            transformed[key] = _transform_secret_value(val, decrypt=decrypt)
        else:
            transformed[key] = val
    return transformed


def _transform_extra_dict(extra: Any, *, decrypt: bool) -> Any:
    """加解密网盘 extra 元数据中的 stoken/fid_token 等动态令牌。"""
    if not isinstance(extra, dict):
        return extra
    out: dict[str, Any] = {}
    for key, val in extra.items():
        if isinstance(key, str) and any(tok in key.lower() for tok in _SENSITIVE_EXTRA_TOKENS) and isinstance(val, str):
            out[key] = _transform_secret_value(val, decrypt=decrypt)
        elif isinstance(val, dict):
            out[key] = _transform_extra_dict(val, decrypt=decrypt)
        else:
            out[key] = val
    return out


_SENSITIVE_URL_QUERY_RE = re.compile(
    r"(?:[?&](?:pwd|password|passcode|stoken|fid_token|token|sig|signature|sign|auth|auth_key|cookie|session|api_key|apikey|ossaccesskeyid|policy|x-amz-[a-z0-9-]+|x-oss-[a-z0-9-]+|x-cos-[a-z0-9-]+|x-goog-[a-z0-9-]+)=)",
    re.IGNORECASE,
)


def _url_needs_protection(value: Any) -> bool:
    """判断任务 URL/分享链接是否携带内嵌账密、提取码或签名查询参数。"""
    return isinstance(value, str) and bool(value) and (
        proxy.has_credentials(value) or bool(_SENSITIVE_URL_QUERY_RE.search(value))
    )


def _transform_task_node(node: dict[str, Any], *, decrypt: bool) -> dict[str, Any]:
    """递归保护任务节点与嵌套字典（含 subtitle、item 等）中的请求头、提取码、带密钥 URL 与令牌。"""
    copy: dict[str, Any] = {}
    for key, val in node.items():
        if key == "headers":
            copy[key] = _transform_task_headers(val, decrypt=decrypt)
        elif key == "passcode":
            copy[key] = _transform_secret_value(val, decrypt=decrypt)
        elif key in ("share_url", "url", "download_url"):
            if decrypt:
                copy[key] = _transform_secret_value(val, decrypt=True)
            elif _url_needs_protection(val):
                copy[key] = _transform_secret_value(val, decrypt=False)
            else:
                copy[key] = val
        elif key == "extra":
            copy[key] = _transform_extra_dict(val, decrypt=decrypt)
        elif isinstance(val, dict):
            copy[key] = _transform_task_node(val, decrypt=decrypt)
        else:
            copy[key] = val
    return copy


def _transform_task_payload(payload: dict[str, Any], *, decrypt: bool) -> dict[str, Any]:
    """在不修改原字典的情况下保护任务参数内的敏感请求头、提取码与动态令牌。"""
    copy = _transform_task_node(payload, decrypt=decrypt)
    for list_key in ("files", "file_tree"):
        nodes = copy.get(list_key)
        if isinstance(nodes, list):
            copy[list_key] = [
                _transform_task_node(node, decrypt=decrypt) if isinstance(node, dict) else node
                for node in nodes
            ]
    return copy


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
        """将 SQLite 布尔标记与加密凭证转换为内存账号记录。"""
        data = dict(row)
        raw_cred = data.get("credential", "")
        try:
            credential = decrypt_secret(raw_cred)
        except VaultError:
            logger.warning("网盘账号 %s 的本地凭证无法解密", data.get("id"))
            credential = ""
        return cls(**{**data, "credential": credential, "is_default": bool(data["is_default"])})


class Database:
    """管理一个异步连接及任务、设置、订阅、缓存的读写。"""

    def __init__(self, path: Path) -> None:
        from app.core.game_library import GameLibrary
        self.games = GameLibrary(self)
        self.path = path
        self._connection: aiosqlite.Connection | None = None
        self._rss_lock = asyncio.Lock()
        self._cache_writes = 0
        self.music_nickname = ""
        self.music_session: SecretStr | None = None
        self.music_expired = False
        self.music_revision = ""
        self.music_nicknames: dict[str, str] = {}
        self.music_sessions: dict[str, SecretStr] = {}
        self.music_expired_map: dict[str, bool] = {}
        self.music_revisions: dict[str, str] = {}

    @property
    def connection(self) -> aiosqlite.Connection:
        """返回已打开的连接。"""
        if self._connection is None:
            raise RuntimeError("数据库尚未打开")
        return self._connection

    async def open(self) -> None:
        """初始化数据库，并在首次启动时写入默认设置、执行表迁移和敏感信息加固。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = await aiosqlite.connect(self.path, isolation_level=None)
        self.connection.row_factory = aiosqlite.Row
        try:
            async with self.connection.executescript(
                "PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000; PRAGMA synchronous=NORMAL;"
                + _SCHEMA
            ):
                pass
            await self._migrate_tasks_columns()
            await self._migrate_task_artifacts_table()
            await self._execute(
                "INSERT OR IGNORE INTO settings (id, settings_json) VALUES (1, ?)",
                (self._serialize_settings(AppSettings()),),
            )
            await self._migrate_settings_secrets()
            await self._migrate_cloud_secrets()
            await self._migrate_task_payload_secrets()
            await self._migrate_rss_seen_cache()
            await self.purge_expired_cache()
            async with self.connection.execute(
                "SELECT provider, nickname, credential FROM music_accounts"
            ) as cursor:
                records = await cursor.fetchall()
            if PERSISTENT:
                for record in records:
                    provider = str(record["provider"])
                    nickname = str(record["nickname"] or "")
                    self.music_nicknames[provider] = nickname
                    try:
                        secret = SecretStr(crypt_bytes(record["credential"], decrypt=True).decode())
                        self.music_sessions[provider] = secret
                        self.music_revisions[provider] = uuid4().hex
                    except (OSError, UnicodeError, VaultError):
                        self.music_expired_map[provider] = True
                self.music_nickname = self.music_nicknames.get("netease", "")
                self.music_session = self.music_sessions.get("netease")
                self.music_expired = self.music_expired_map.get("netease", False)
                self.music_revision = self.music_revisions.get("netease", "")
        except BaseException:
            await self.close()
            raise

    async def _migrate_task_artifacts_table(self) -> None:
        """升级旧版 task_artifacts 表约束并将历史未跟踪任务的 archived 降级为 referenced，防止误删既有库文件。"""
        row = await self._fetchone(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'task_artifacts'"
        )
        if row is None:
            return
        if "'referenced'" not in (row["sql"] or ""):
            async with self.connection.executescript(
                """
                CREATE TABLE task_artifacts_new (
                    task_id TEXT NOT NULL,
                    path TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK (kind IN ('staging', 'archived', 'referenced')),
                    PRIMARY KEY (task_id, path, kind),
                    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
                );
                INSERT OR IGNORE INTO task_artifacts_new (task_id, path, kind)
                SELECT
                    ta.task_id,
                    ta.path,
                    CASE
                        WHEN ta.kind = 'archived'
                         AND COALESCE(json_extract(t.options_json, '$._artifacts_tracked'), 0) != 1
                        THEN 'referenced'
                        ELSE ta.kind
                    END
                FROM task_artifacts ta
                LEFT JOIN tasks t ON t.id = ta.task_id;
                DROP TABLE task_artifacts;
                ALTER TABLE task_artifacts_new RENAME TO task_artifacts;
                CREATE INDEX IF NOT EXISTS task_artifacts_path_idx ON task_artifacts(path);
                """
            ):
                pass
            return

        # 幂等兜底：已包含 referenced 约束时，同样将未经过新归档跟踪的历史 archived 记录降级为 referenced。
        await self._execute(
            """
            INSERT OR IGNORE INTO task_artifacts (task_id, path, kind)
            SELECT ta.task_id, ta.path, 'referenced'
            FROM task_artifacts ta
            JOIN tasks t ON t.id = ta.task_id
            WHERE ta.kind = 'archived'
              AND COALESCE(json_extract(t.options_json, '$._artifacts_tracked'), 0) != 1
            """
        )
        await self._execute(
            """
            DELETE FROM task_artifacts
            WHERE kind = 'archived'
              AND task_id IN (
                  SELECT id FROM tasks
                  WHERE COALESCE(json_extract(options_json, '$._artifacts_tracked'), 0) != 1
              )
            """
        )

    async def _migrate_tasks_columns(self) -> None:
        """为旧版数据库补充任务错误恢复和子文件进度列。"""
        async with self.connection.execute("PRAGMA table_info(tasks)") as cursor:
            existing = {row["name"] for row in await cursor.fetchall()}
        migrations = (
            ("error_code", "ALTER TABLE tasks ADD COLUMN error_code TEXT"),
            ("recovery_action", "ALTER TABLE tasks ADD COLUMN recovery_action TEXT"),
            ("sub_files", "ALTER TABLE tasks ADD COLUMN sub_files TEXT NOT NULL DEFAULT '[]'"),
        )
        for column, ddl in migrations:
            if column not in existing:
                await self._execute(ddl)

    async def _migrate_settings_secrets(self) -> None:
        """将旧版明文存储的应用设置密钥自动迁移为 DPAPI 密文。"""
        row = await self._fetchone("SELECT settings_json FROM settings WHERE id = 1")
        if row is None:
            return
        try:
            raw = json.loads(row["settings_json"])
        except ValueError:
            return
        if not isinstance(raw, dict):
            return
        has_plaintext_secret = any(needs_migration(str(raw.get(field) or "")) for field in SENSITIVE_SETTING_FIELDS)
        has_plaintext_url = any(
            proxy.has_credentials(str(raw.get(field) or "")) and needs_migration(str(raw.get(field) or ""))
            for field in CREDENTIAL_URL_FIELDS
        )
        if has_plaintext_secret or has_plaintext_url:
            settings = self._deserialize_settings(row["settings_json"])
            await self.save_settings(settings)

    async def _migrate_task_payload_secrets(self) -> None:
        """迁移旧版任务表内明文存储的请求头、提取码、带密钥 URL 及网盘令牌（含 payload 与 options）。"""
        async with self.connection.execute("SELECT id, payload_json, options_json FROM tasks") as cursor:
            rows = await cursor.fetchall()
        for row in rows:
            updates: dict[str, str] = {}
            for col in ("payload_json", "options_json"):
                raw_json = row[col]
                try:
                    parsed = json.loads(raw_json)
                except ValueError:
                    continue
                if not isinstance(parsed, dict):
                    continue
                protected = _transform_task_payload(parsed, decrypt=False)
                protected_json = json.dumps(protected, ensure_ascii=False)
                if protected_json != raw_json:
                    updates[col] = protected_json
            if updates:
                assignments = ", ".join(f"{col} = ?" for col in updates)
                await self._execute(
                    f"UPDATE tasks SET {assignments} WHERE id = ?",
                    (*updates.values(), row["id"]),
                )

    async def _migrate_cloud_secrets(self) -> None:
        """将旧版明文网盘账号凭证自动迁移为 DPAPI 密文。"""
        if not PERSISTENT:
            return
        async with self.connection.execute("SELECT id, credential FROM cloud_accounts") as cursor:
            rows = await cursor.fetchall()
        for row in rows:
            raw = row["credential"]
            if needs_migration(raw):
                await self._execute(
                    "UPDATE cloud_accounts SET credential = ? WHERE id = ?",
                    (encrypt_secret(raw), row["id"]),
                )

    async def _migrate_rss_seen_cache(self) -> None:
        """将混存在 media_cache 中的 Mikan RSS 去重标记迁出到独立表。"""
        async with self.connection.execute(
            "SELECT key, value_json FROM media_cache WHERE key LIKE 'mikan:rss:%'"
        ) as cursor:
            rows = await cursor.fetchall()
        now = time()
        for row in rows:
            try:
                value = json.loads(row["value_json"])
            except ValueError:
                value = True
            state = "pending" if value == "pending" else "done"
            await self._execute(
                """
                INSERT INTO rss_seen_entries (entry_key, state, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(entry_key) DO UPDATE SET state = excluded.state, updated_at = excluded.updated_at
                """,
                (row["key"], state, now),
            )
        if rows:
            await self._execute("DELETE FROM media_cache WHERE key LIKE 'mikan:rss:%'")

    async def close(self) -> None:
        """关闭 SQLite 连接。"""
        if self._connection is not None:
            await self.games.close()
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

    @staticmethod
    def _task_column_values(task: DownloadTask) -> dict[str, Any]:
        """将任务模型序列化为适配 SQLite 列类型的字段映射。"""
        values = task.model_dump(mode="json")
        values["sub_files"] = json.dumps(values.get("sub_files") or [], ensure_ascii=False)
        return values

    @staticmethod
    def _task_from_row(row: aiosqlite.Row) -> DownloadTask:
        """从 SQLite 行反序列化任务模型，兼容子文件 JSON 列。"""
        data = dict(row)
        raw_sub = data.get("sub_files")
        if isinstance(raw_sub, str):
            try:
                data["sub_files"] = json.loads(raw_sub)
            except ValueError:
                data["sub_files"] = []
        elif raw_sub is None:
            data["sub_files"] = []
        return DownloadTask.model_validate(data)

    async def insert_task(
        self, task: DownloadTask, payload: dict[str, Any], options: dict[str, Any]
    ) -> None:
        """保存新任务及其下载参数（请求头中的敏感凭证以密文形式落盘）。"""
        columns = (*_TASK_COLUMNS, "payload_json", "options_json")
        values = self._task_column_values(task)
        placeholders = ", ".join("?" for _ in columns)
        protected_payload = _transform_task_payload(payload, decrypt=False)
        protected_options = _transform_task_payload(options, decrypt=False)
        await self._execute(
            f"INSERT INTO tasks ({', '.join(columns)}) VALUES ({placeholders})",
            (
                *(values[column] for column in _TASK_COLUMNS),
                json.dumps(protected_payload, ensure_ascii=False),
                json.dumps(protected_options, ensure_ascii=False),
            ),
        )

    async def update_task(self, task: DownloadTask) -> bool:
        """保存任务进度和状态，保留创建时的下载参数；任务已不存在时返回 False。"""
        columns = _TASK_COLUMNS[1:]
        values = self._task_column_values(task)
        assignments = ", ".join(f"{column} = ?" for column in columns)
        updated = await self._execute(
            f"UPDATE tasks SET {assignments} WHERE id = ?",
            (*(values[column] for column in columns), task.id),
        )
        return updated > 0

    async def get_task(self, task_id: str) -> DownloadTask | None:
        """按 ID 读取一个任务。"""
        row = await self._fetchone(f"SELECT {', '.join(_TASK_COLUMNS)} FROM tasks WHERE id = ?", (task_id,))
        return self._task_from_row(row) if row is not None else None

    async def list_tasks(self, status: TaskStatus | None = None, *, limit: int | None = None) -> list[DownloadTask]:
        """按创建顺序读取任务，派发队列时只取可以执行的前几项。"""
        sql = f"SELECT {', '.join(_TASK_COLUMNS)} FROM tasks"
        parameters: tuple[Any, ...] = ()
        if status is not None:
            sql += " WHERE status = ?"
            parameters = (status,)
        sql += " ORDER BY created_at, id"
        if limit is not None:
            sql += " LIMIT ?"
            parameters += (min(limit, 2**63 - 1),)
        async with self.connection.execute(sql, parameters) as cursor:
            return [self._task_from_row(row) for row in await cursor.fetchall()]

    async def add_task_artifact(
        self, task_id: str, path: str | Path, kind: Literal["staging", "archived", "referenced"]
    ) -> None:
        """登记单条任务产物路径，避免清理时误删共享媒体库。"""
        await self._execute(
            "INSERT OR IGNORE INTO task_artifacts (task_id, path, kind) VALUES (?, ?, ?)",
            (task_id, str(path), kind),
        )

    async def add_task_artifacts(
        self, task_id: str, paths: Iterable[str | Path], kind: Literal["staging", "archived", "referenced"]
    ) -> None:
        """批量登记任务独占或引用产物路径。"""
        rows = [(task_id, str(p), kind) for p in paths]
        if not rows:
            return
        await self.connection.executemany(
            "INSERT OR IGNORE INTO task_artifacts (task_id, path, kind) VALUES (?, ?, ?)",
            rows,
        )

    async def list_task_artifacts(
        self, task_id: str, *, kind: Literal["staging", "archived", "referenced"] | None = None
    ) -> list[tuple[str, str]]:
        """查询任务登记的独占产物清单。"""
        if kind is None:
            sql = "SELECT path, kind FROM task_artifacts WHERE task_id = ?"
            params: tuple[Any, ...] = (task_id,)
        else:
            sql = "SELECT path, kind FROM task_artifacts WHERE task_id = ? AND kind = ?"
            params = (task_id, kind)
        async with self.connection.execute(sql, params) as cursor:
            return [(row["path"], row["kind"]) for row in await cursor.fetchall()]

    async def mark_task_artifacts_tracked(self, task_id: str) -> None:
        """标记任务已完成现代产物清单跟踪，避免零新增产物时退化为删除既有库文件。"""
        await self._execute(
            "UPDATE tasks SET options_json = json_set(options_json, '$._artifacts_tracked', json('true')) WHERE id = ?",
            (task_id,),
        )

    async def delete_task_artifacts(
        self, task_id: str, *, kind: Literal["staging", "archived", "referenced"] | None = None
    ) -> None:
        """清理任务产物登记记录。"""
        if kind is None:
            await self._execute("DELETE FROM task_artifacts WHERE task_id = ?", (task_id,))
        else:
            await self._execute(
                "DELETE FROM task_artifacts WHERE task_id = ? AND kind = ?", (task_id, kind)
            )

    async def has_other_task_artifact(self, path: str | Path, exclude_task_id: str) -> bool:
        """检查是否仍有其他任务引用同一磁盘路径。"""
        row = await self._fetchone(
            "SELECT 1 FROM task_artifacts WHERE path = ? AND task_id != ? LIMIT 1",
            (str(path), exclude_task_id),
        )
        return row is not None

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
        """读取任务的引擎载荷和执行选项（还原受保护请求头）。"""
        row = await self._fetchone("SELECT payload_json, options_json FROM tasks WHERE id = ?", (task_id,))
        if row is None:
            raise KeyError(task_id)
        payload = _transform_task_payload(json.loads(row["payload_json"]), decrypt=True)
        options = _transform_task_payload(json.loads(row["options_json"]), decrypt=True)
        return payload, options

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

    @staticmethod
    def _serialize_settings(settings: AppSettings) -> str:
        """加密敏感配置字段及含凭证的代理/引擎地址后生成持久化 JSON。"""
        data = settings.model_dump(mode="json")
        for field_name in SENSITIVE_SETTING_FIELDS:
            plain = str(data.get(field_name) or "")
            data[f"has_{field_name}"] = bool(plain)
            data[field_name] = encrypt_secret(plain)
        proxy_url = str(data.get("proxy_url") or "")
        data["has_proxy_credentials"] = proxy.has_credentials(proxy_url)
        for url_field in CREDENTIAL_URL_FIELDS:
            url_val = str(data.get(url_field) or "")
            if proxy.has_credentials(url_val):
                data[url_field] = encrypt_secret(url_val)
        return json.dumps(data, ensure_ascii=False)

    @staticmethod
    def _deserialize_settings(raw_json: str) -> AppSettings:
        """读取持久化 JSON 并解密敏感字段与带凭证 URL 供控制面内部使用。"""
        data = json.loads(raw_json)
        if isinstance(data, dict):
            for field_name in SENSITIVE_SETTING_FIELDS:
                stored = str(data.get(field_name) or "")
                try:
                    plain = decrypt_secret(stored)
                except VaultError:
                    logger.warning("应用设置字段 %s 无法解密，已按空值处理", field_name)
                    plain = ""
                data[field_name] = plain
                data[f"has_{field_name}"] = bool(plain)
            for url_field in CREDENTIAL_URL_FIELDS:
                stored_url = str(data.get(url_field) or "")
                if stored_url.startswith(("dpapi:v1:", "plain:v1:")):
                    try:
                        data[url_field] = decrypt_secret(stored_url)
                    except VaultError:
                        logger.warning("应用设置字段 %s 无法解密，已按空值处理", url_field)
                        data[url_field] = ""
            data["has_proxy_credentials"] = proxy.has_credentials(str(data.get("proxy_url") or ""))
        return AppSettings.model_validate(data)

    async def get_settings(self) -> AppSettings:
        """读取持久化的应用设置（敏感字段在内存中保持可用明文）。"""
        row = await self._fetchone("SELECT settings_json FROM settings WHERE id = 1")
        if row is None:
            raise RuntimeError("应用设置尚未初始化")
        settings = self._deserialize_settings(row["settings_json"])
        settings._netease_session = self.music_session
        settings._qqmusic_session = self.music_sessions.get("qqmusic")
        settings._youtube_music_session = self.music_sessions.get("youtube_music")
        settings._music_revision = "|".join(
            f"{provider}:{rev}" for provider, rev in sorted(self.music_revisions.items())
        ) or self.music_revision
        return settings

    async def save_music_account(
        self, provider: str, credential: str = "", nickname: str = "", *, expired: bool = False
    ) -> None:
        """原子替换指定音乐平台账号凭据，并刷新权限缓存版本。"""
        if credential and PERSISTENT:
            encrypted = crypt_bytes(credential.encode())
            await self._execute(
                "INSERT OR REPLACE INTO music_accounts VALUES (?, ?, ?)", (provider, nickname, encrypted)
            )
        else:
            await self._execute("DELETE FROM music_accounts WHERE provider=?", (provider,))
        self.music_nicknames[provider] = nickname
        if credential:
            self.music_sessions[provider] = SecretStr(credential)
        else:
            self.music_sessions.pop(provider, None)
        self.music_expired_map[provider] = expired
        rev = uuid4().hex
        self.music_revisions[provider] = rev
        if provider == "netease":
            self.music_nickname = nickname
            self.music_session = self.music_sessions.get("netease")
            self.music_expired = expired
            self.music_revision = rev

    async def save_music_session(self, cookie: str = "", nickname: str = "", *, expired: bool = False) -> None:
        """兼容网易云账号会话保存接口。"""
        await self.save_music_account("netease", cookie, nickname, expired=expired)

    async def save_settings(self, settings: AppSettings) -> None:
        """加密敏感凭证并保存应用设置。"""
        await self._execute(
            "UPDATE settings SET settings_json = ? WHERE id = 1", (self._serialize_settings(settings),)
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

    async def create_or_get_subscription(self, subscription: RssSubscription) -> RssSubscription:
        """在锁保护下原子去重并新增 RSS 订阅，消除并发 TOCTOU。"""
        normalized_url = subscription.feed_url.strip()
        async with self._rss_lock:
            for existing in await self.list_subscriptions():
                if existing.feed_url.strip() == normalized_url:
                    return existing
            await self.insert_subscription(subscription)
            return subscription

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
        """原子插入加密后的网盘账号。重试同一登录时跳过插入及其默认账号触发器。"""
        encrypted = encrypt_secret(account.credential)
        return bool(await self._execute(
            """
            INSERT INTO cloud_accounts (id, platform, name, credential, is_default, created_at, updated_at)
            SELECT ?, ?, ?, ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM cloud_accounts WHERE id = ?)
            """,
            (
                account.id, account.platform, account.name, encrypted,
                account.is_default, account.created_at, account.updated_at, account.id,
            ),
        ))

    async def update_cloud_account(
        self, account_id: str, *, name: str | None, credential: str | None, is_default: bool | None,
    ) -> CloudAccountRecord | None:
        """原子更新指定字段并加密保存新凭证，保留未提交的名称、凭证或默认标记。"""
        encrypted = encrypt_secret(credential) if credential is not None else None
        row = await self._fetchone(
            """
            UPDATE cloud_accounts SET name = COALESCE(?, name), credential = COALESCE(?, credential),
                is_default = COALESCE(?, is_default), updated_at = ?
            WHERE id = ? RETURNING *
            """,
            (name, encrypted, is_default, datetime.now(UTC).isoformat(), account_id),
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

    async def set_rss_seen(self, entry_key: str, state: bool | str) -> None:
        """写入或更新 RSS 条目去重状态（独立表，不受接口缓存清理影响）。"""
        stored = "pending" if state == "pending" else "done"
        await self._execute(
            """
            INSERT INTO rss_seen_entries (entry_key, state, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(entry_key) DO UPDATE SET state=excluded.state, updated_at=excluded.updated_at
            """,
            (entry_key, stored, time()),
        )

    async def get_rss_seen(self, entry_key: str) -> bool | str | None:
        """读取 RSS 条目去重状态（兼容尚未清理的旧 media_cache 记录）。"""
        row = await self._fetchone(
            "SELECT state FROM rss_seen_entries WHERE entry_key = ?", (entry_key,)
        )
        if row is not None:
            return "pending" if row["state"] == "pending" else True
        legacy = await self.get_cache(entry_key)
        if legacy is not None:
            await self.set_rss_seen(entry_key, legacy)
            await self._execute("DELETE FROM media_cache WHERE key = ?", (entry_key,))
        return legacy

    async def purge_expired_cache(self) -> int:
        """清理已过期的 media_cache 记录，防止缓存表无限膨胀。"""
        return await self._execute("DELETE FROM media_cache WHERE expires_at <= ?", (time(),))

    async def set_cache(self, key: str, value: Any, ttl_seconds: float) -> None:
        """缓存 JSON 值并设置保留时长，定期回收过期条目。"""
        await self._execute(
            """
            INSERT INTO media_cache (key, value_json, expires_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, expires_at=excluded.expires_at
            """,
            (key, json.dumps(value, ensure_ascii=False), time() + ttl_seconds),
        )
        self._cache_writes += 1
        if self._cache_writes % 32 == 0:
            await self.purge_expired_cache()

    async def get_cache(self, key: str) -> Any:
        """读取未过期的缓存值。"""
        row = await self._fetchone(
            "SELECT value_json FROM media_cache WHERE key = ? AND expires_at > ?", (key, time())
        )
        return json.loads(row[0]) if row is not None else None

    async def clear_cache_prefix(self, prefix: str) -> None:
        """清理指定接口的缓存，保留 RSS 等其他服务的持久记录。"""
        await self._execute("DELETE FROM media_cache WHERE substr(key, 1, length(?)) = ?", (prefix, prefix))
