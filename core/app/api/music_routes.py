"""管理本机音乐账号及一次性扫码登录会话。"""

from base64 import b64encode
from contextlib import asynccontextmanager
from time import monotonic
from typing import Literal
from urllib.parse import urlencode
from uuid import uuid4

import httpx
import qrcode
from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from qrcode.image.svg import SvgPathImage

from app.api.router import ApiError, Services, require_token
from app.core.music_credentials import PERSISTENT
from app.providers.base import build_http_client
from app.providers.audio.netease_login import netease_request, nickname_for


def _no_store(response: Response) -> None:
    """避免本地浏览器复用过期的二维码或账号状态。"""
    response.headers["Cache-Control"] = "no-store"


music_router = APIRouter(prefix="/api/music/accounts", dependencies=[Depends(require_token), Depends(_no_store)])


class MusicAccount(BaseModel):
    status: Literal["signed_out", "connected", "expired"]
    nickname: str
    persistent: bool


class LoginCode(BaseModel):
    id: str
    qr_image: str
    expires_in: int


class LoginProgress(BaseModel):
    status: Literal["waiting", "scanned", "connected", "expired"]


@asynccontextmanager
async def _client(db):
    """网络故障保留已有账号，并向设置页返回可重试的原因。"""
    try:
        async with build_http_client(await db.get_settings()) as client:
            yield client
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise ApiError(502, "MUSIC_LOGIN_UNAVAILABLE", "网易云暂时无法确认登录，请检查网络或代理后重试") from exc


@music_router.get("/netease")
async def music_account(services: Services) -> MusicAccount:
    """只返回可展示的账号状态。"""
    db = services.db
    return MusicAccount(status="connected" if db.music_session else "expired" if db.music_expired else "signed_out",
                        nickname=db.music_nickname, persistent=PERSISTENT)


@music_router.post("/netease/verify")
async def verify_account(services: Services) -> MusicAccount:
    """重新核对当前会话，避免持锁进行网络请求，官方明确返回未登录时才失效。"""
    db = services.db
    async with services.music_login_lock:
        session = db.music_session
        prev_nickname = db.music_nickname
    if session:
        async with _client(db) as client:
            nickname = await nickname_for(client, session.get_secret_value())
        async with services.music_login_lock:
            if db.music_session is session:
                if nickname is None:
                    await db.save_music_session(expired=True)
                elif nickname != prev_nickname:
                    await db.save_music_session(session.get_secret_value(), nickname)
    return await music_account(services)


@music_router.post("/netease/login")
async def start_login(services: Services) -> LoginCode:
    """申请官方二维码，在锁外完成网络请求后再原子替换挑战会话。"""
    async with _client(services.db) as client:
        result = (await netease_request(client, "login/qrcode/unikey", {"type": 1})).json()
    key = result.get("unikey")
    if result.get("code") != 200 or not isinstance(key, str) or not 0 < len(key) <= 512:
        raise ApiError(502, "MUSIC_QR_UNAVAILABLE", "网易云暂未签发登录二维码，请稍后重试")
    svg = qrcode.make("https://music.163.com/login?" + urlencode({"codekey": key}), image_factory=SvgPathImage)
    login_id = uuid4().hex
    async with services.music_login_lock:
        services.music_challenge = (login_id, key, monotonic() + 180)
    return LoginCode(id=login_id, expires_in=180, qr_image="data:image/svg+xml;base64," + b64encode(svg.to_string()).decode())


@music_router.get("/netease/login/{login_id}")
async def check_login(login_id: str, services: Services) -> LoginProgress:
    """仅在扫码确认和账号验证均通过后保存登录状态，网络轮询不阻塞取消或登出。"""
    async with services.music_login_lock:
        pending = services.music_challenge
    if not pending or pending[0] != login_id or monotonic() >= pending[2]:
        return LoginProgress(status="expired")
    async with _client(services.db) as client:
        result = await netease_request(client, "login/qrcode/client/login", {"key": pending[1], "type": 1})
        code = result.json().get("code")
        if code in (801, 802):
            return LoginProgress(status="waiting" if code == 801 else "scanned")
        if code == 800:
            async with services.music_login_lock:
                if services.music_challenge == pending:
                    services.music_challenge = None
            return LoginProgress(status="expired")
        if code != 803:
            raise ApiError(502, "MUSIC_LOGIN_UNAVAILABLE", "网易云暂未确认扫码状态，可重试或重新扫码")
        cookie = result.cookies.get("MUSIC_U")
        nickname = await nickname_for(client, cookie) if cookie else None
    async with services.music_login_lock:
        if services.music_challenge != pending:
            return LoginProgress(status="expired")
        if not nickname:
            services.music_challenge = None
            raise ApiError(409, "MUSIC_LOGIN_INCOMPLETE", "网易云未返回有效账号，请重新扫码")
        await services.db.save_music_session(cookie, nickname)
        services.music_challenge = None
        return LoginProgress(status="connected")


@music_router.delete("/netease/login/{login_id}")
async def cancel_login(login_id: str, services: Services) -> dict:
    """只取消当前界面打开的扫码会话。"""
    async with services.music_login_lock:
        if services.music_challenge and services.music_challenge[0] == login_id:
            services.music_challenge = None
    return {"ok": True}


@music_router.delete("/netease")
async def disconnect_account(services: Services) -> MusicAccount:
    """清除本机授权与待处理的二维码。"""
    async with services.music_login_lock:
        services.music_challenge = None
        await services.db.save_music_session()
        return await music_account(services)
