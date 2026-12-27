"""游戏库的本机记录、凭证和用户主动启动的游戏进程。"""

import asyncio
import hashlib
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING

from app.core.games import Game, GameArchive, GameRecord
from app.core.vault import decrypt_secret, encrypt_secret

if TYPE_CHECKING:
    from app.db import Database


def fingerprint(path: Path) -> str:
    """仅绑定本地选择器返回的普通 Windows 程序，拒绝网络和重定向路径。"""
    if not path.is_absolute() or str(path).startswith(("\\", "//")) or path.resolve(strict=True) != path:
        raise ValueError("请选择本机的游戏程序")
    if path.suffix.lower() != ".exe" or not path.is_file() or ":" in path.name:
        raise ValueError("请选择游戏目录中的 .exe 文件")
    with path.open("rb") as src:
        if src.read(2) != b"MZ":
            raise ValueError("所选文件不是 Windows 程序")
        src.seek(0)
        return hashlib.file_digest(src, "sha256").hexdigest()


class GameLibrary:
    """每个数据库独立维护运行状态，密钥与解压密码从不写入作品快照。"""

    def __init__(self, db: "Database"):
        self.db = db
        self.sessions: dict[str, asyncio.Task] = {}
        self.lock = asyncio.Lock()
        self.mirrors: dict[tuple[str, str, bool], tuple[float, str]] = {}

    async def secret(self, key: str) -> str:
        row = await self.db._fetchone("SELECT value FROM game_secrets WHERE key=?", (key,))
        return decrypt_secret(row[0]) if row else ""

    async def save_secret(self, key: str, value: str) -> None:
        if value:
            await self.db._execute("INSERT OR REPLACE INTO game_secrets(key,value) VALUES (?,?)",
                                   (key, encrypt_secret(value)))
        else:
            await self.db._execute("DELETE FROM game_secrets WHERE key=?", (key,))
        if key == "nextmoe":
            self.mirrors.clear()

    async def put(self, game: Game, favorite: bool | None = None, password: str | None = None) -> None:
        """更新元数据时保留安装路径和历史时长。旧版作品卡片不允许存储临时直链。"""
        snapshot = game.model_copy(update={"links": [
            link for link in game.links if link.action != "resolve" or not link.url
        ]})
        await self.db._execute(
            """INSERT INTO game_library(key,snapshot,favorite,updated) VALUES (?,?,?,unixepoch())
               ON CONFLICT(key) DO UPDATE SET snapshot=excluded.snapshot,
               favorite=COALESCE(?,game_library.favorite),updated=unixepoch()""",
            (game.key, snapshot.model_dump_json(), bool(favorite), favorite),
        )
        if password is not None:
            await self.save_secret(game.key, password)

    async def records(self, key: str = "") -> list[GameRecord]:
        archives: dict[str, list[GameArchive]] = {}
        async with self.db.connection.execute(
            "SELECT * FROM game_archives WHERE ?='' OR game_key=? ORDER BY rowid DESC", (key, key)
        ) as cur:
            for row in await cur.fetchall():
                archives.setdefault(row["game_key"], []).append(GameArchive.model_validate(dict(row)))
        async with self.db.connection.execute(
            """SELECT g.*,s.key IS NOT NULL AS has_password FROM game_library g
               LEFT JOIN game_secrets s ON g.key=s.key WHERE ?='' OR g.key=? ORDER BY updated DESC, g.rowid DESC""",
            (key, key),
        ) as cur:
            return [
                GameRecord(game=Game.model_validate_json(row["snapshot"]), favorite=bool(row["favorite"]),
                           executable=row["executable"], seconds=row["seconds"], folder=row["folder"],
                           running=row["key"] in self.sessions, has_password=bool(row["has_password"]), note=row["note"],
                           archives=archives.get(row["key"], []))
                for row in await cur.fetchall()
            ]

    async def archived(self, key: str, folder: Path, note: str, task_id: str, archive: GameArchive) -> None:
        """只关联尚在库中的游戏，移除记录不妨碍正在执行的下载完成。"""
        async with self.lock:
            await self.db._execute(
                """INSERT OR REPLACE INTO game_archives(task_id, game_key, folder, kind, method, provider)
                   SELECT ?, key, ?, ?, ?, ? FROM game_library WHERE key=?""",
                (task_id, archive.folder, archive.kind, archive.method, archive.provider, key),
            )
            await self.db._execute("UPDATE game_library SET folder=?,note=?,updated=unixepoch() WHERE key=?",
                                   (str(folder), note, key))

    async def forget(self, key: str) -> None:
        async with self.lock:
            if key in self.sessions:
                raise ValueError("请先退出游戏")
            await self.db._execute("DELETE FROM game_library WHERE key=?", (key,))
            await self.save_secret(key, "")

    async def bind(self, key: str, path: Path) -> None:
        async with self.lock:
            if key in self.sessions:
                raise ValueError("请先退出游戏")
            digest = await asyncio.to_thread(fingerprint, path)
            await self.db._execute(
                "UPDATE game_library SET executable=?,fingerprint=?,updated=unixepoch() WHERE key=?",
                (str(path), digest, key),
            )

    async def launch(self, key: str) -> None:
        """只启动用户绑定的程序，不能通过接口传入路径、参数或工作目录。"""
        async with self.lock:
            if key in self.sessions:
                raise ValueError("游戏已经在运行")
            row = await self.db._fetchone("SELECT executable,fingerprint FROM game_library WHERE key=?", (key,))
            if not row or not row[0]:
                raise ValueError("请先选择游戏启动程序")
            path = Path(row[0])
            if await asyncio.to_thread(fingerprint, path) != row[1]:
                raise ValueError("程序文件已更改，请重新选择并确认")
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("ED_", "_PYI_"))}
            process = await asyncio.create_subprocess_exec(
                str(path), cwd=path.parent, env=env, stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            self.sessions[key] = asyncio.create_task(self._watch(key, process, time.monotonic()))

    async def _watch(self, key: str, process: asyncio.subprocess.Process, started: float) -> None:
        """按实际进程存活时间记账，应用退出时只结束计时。"""
        try:
            await process.wait()
        finally:
            try:
                await self.db._execute(
                    "UPDATE game_library SET seconds=seconds+?,updated=unixepoch() WHERE key=?",
                    (max(0, round(time.monotonic() - started)), key),
                )
            finally:
                self.sessions.pop(key, None)

    async def close(self) -> None:
        watchers = list(self.sessions.values())
        for watcher in watchers:
            watcher.cancel()
        await asyncio.gather(*watchers, return_exceptions=True)
        self.mirrors.clear()
