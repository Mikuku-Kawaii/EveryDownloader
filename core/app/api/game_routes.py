"""游戏资源库的目录、下载入口与本地管理。"""

import asyncio
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path as PathParam, Query, Response
from pydantic import BaseModel, Field

from app.api.deps import ApiError, Services, require_token
from app.core.games import GAME_KEY, Game, GamePage, GameRecord
from app.core.system_setup import SystemPickRequest, pick_path
from app.providers.base import build_http_client
from app.providers.game_catalog import NAMES, error_text
from app.providers.game_sources import ERRORS, catalog, details, resolve

game_router = APIRouter(prefix="/api/games", tags=["games"], dependencies=[Depends(require_token)])
GameKey = Annotated[str, PathParam(pattern=GAME_KEY)]


class GameDetail(BaseModel):
    game: Game
    adult: bool = False


class Resource(BaseModel):
    resource_id: str = Field(pattern=r"^[0-9]{1,24}$")
    adult: bool = False


class GameSave(BaseModel):
    game: Game
    favorite: bool | None = None
    password: str | None = Field(default=None, max_length=512)


class GameAccess(BaseModel):
    nextmoe: str | None = Field(None, max_length=512, pattern=r"^[!-~]*$")
    touchgal: str | None = Field(None, max_length=512, pattern=r"^[!-~]*$")


@game_router.get("")
async def games(services: Services, q: str = Query("", max_length=120),
                section: Literal["all", "updates", "hot", "new", "translated", "domestic", "free", "demo", "patches"] = "all",
                month: str = Query("", pattern=r"^(?:[1-9][0-9]{3}-(?:0[1-9]|1[0-2]))?$"),
                source: str = "all", adult: bool = False, cursor: str = Query("", max_length=2048),
                platform: str = "", sort: str = "") -> GamePage:
    if source != "all" and source not in NAMES:
        raise ApiError(422, "GAME_SOURCE", "未知游戏来源")
    async with build_http_client(await services.db.get_settings(), 9) as client:
        return await catalog(client, services.db.games, q=q.strip(), section=section, source=source, adult=adult,
                             cursor=cursor, platform=platform, sort=sort, month=month)


@game_router.post("/detail")
async def game_detail(body: GameDetail, services: Services) -> dict:
    async with build_http_client(await services.db.get_settings(), 9) as client:
        return await details(client, services.db.games, body.game, body.adult)


@game_router.post("/resolve")
async def game_mirrors(body: Resource, services: Services, response: Response) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    if not await services.db.games.secret("nextmoe"):
        raise ApiError(409, "GAME_ACCESS", "请先配置 NextMoe 密钥")
    async with build_http_client(await services.db.get_settings()) as client:
        try:
            return {"mirrors": await resolve(client, services.db.games, body.resource_id, body.adult)}
        except ERRORS as exc:
            raise ApiError(502, "GAME_LINK", error_text("letmoe", exc)) from exc


@game_router.get("/access")
async def access(services: Services, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return {k: bool(await services.db.games.secret(k)) for k in ("nextmoe", "touchgal")}


@game_router.patch("/access")
async def update_access(body: GameAccess, services: Services, response: Response) -> dict:
    for name, value in body.model_dump(exclude_none=True).items():
        await services.db.games.save_secret(name, value)
    return await access(services, response)


@game_router.get("/library")
async def local_library(services: Services) -> dict:
    return {"items": await services.db.games.records()}


async def _entry(services: Services, key: str) -> GameRecord:
    rows = await services.db.games.records(key)
    if not rows:
        raise ApiError(404, "GAME_NOT_FOUND", "本地游戏记录已移除")
    return rows[0]


@game_router.post("/library")
async def save_game(body: GameSave, services: Services) -> GameRecord:
    await services.db.games.put(body.game, body.favorite, body.password)
    return await _entry(services, body.game.key)


@game_router.post("/library/{key}/password")
async def view_password(key: GameKey, services: Services, response: Response) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    await _entry(services, key)
    return {"password": await services.db.games.secret(key)}


@game_router.post("/library/{key}/pick")
async def pick_game(key: GameKey, services: Services) -> GameRecord:
    game = await _entry(services, key)
    picked = await pick_path(SystemPickRequest(mode="executable", title="选择受信任的本地游戏程序",
                                               initial_dir=game.folder or None))
    if picked.cancelled:
        return game
    if not picked.ok or not picked.path:
        raise ApiError(400, "GAME_PICK", picked.message)
    try:
        await services.db.games.bind(key, Path(picked.path))
    except (OSError, ValueError) as exc:
        raise ApiError(400, "GAME_PICK", "无法绑定程序，请退出游戏并选择本地有效的 .exe 文件") from exc
    return await _entry(services, key)


@game_router.post("/library/{key}/launch")
async def launch_game(key: GameKey, services: Services) -> GameRecord:
    try:
        await services.db.games.launch(key)
    except ValueError as exc:
        raise ApiError(409, "GAME_LAUNCH", str(exc)) from exc
    except OSError as exc:
        raise ApiError(400, "GAME_LAUNCH", "无法启动游戏，请重新选择文件并检查运行权限") from exc
    return await _entry(services, key)


@game_router.delete("/library/{key}")
async def forget_game(key: GameKey, services: Services) -> dict:
    try:
        await services.db.games.forget(key)
    except ValueError as exc:
        raise ApiError(409, "GAME_RUNNING", str(exc)) from exc
    return {"ok": True}
