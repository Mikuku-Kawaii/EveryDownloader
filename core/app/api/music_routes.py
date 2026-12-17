"""管理本机多平台音乐账号（网易云音乐 / QQ 音乐 / YouTube Music）登录与校验。"""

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
from app.providers.audio.netease_login import extract_music_u, netease_request, nickname_for, normalize_music_u
from app.providers.audio.qqmusic_login import parse_qqmusic_cookie, verify_qqmusic_cookie
from app.providers.audio.youtube_login import (
    parse_youtube_session,
    serialize_youtube_session,
    verify_youtube_auth,
    youtube_display_label,
)
from app.providers.base import build_http_client


def _no_store(response: Response) -> None:
    """避免本地浏览器复用过期的二维码或账号状态。"""
    response.headers["Cache-Control"] = "no-store"


music_router = APIRouter(prefix="/api/music/accounts", dependencies=[Depends(require_token), Depends(_no_store)])


class MusicAccount(BaseModel):
    status: Literal["signed_out", "connected", "expired"]
    nickname: str
    persistent: bool


class MusicPlatformStatus(MusicAccount):
    auth_mode: str = ""
    detail: str = ""


class MusicAccountsSnapshot(BaseModel):
    netease: MusicPlatformStatus
    qqmusic: MusicPlatformStatus
    youtube_music: MusicPlatformStatus


class LoginCode(BaseModel):
    id: str
    qr_image: str
    expires_in: int


class LoginProgress(BaseModel):
    status: Literal["waiting", "scanned", "connected", "expired"]


class MusicCookieRequest(BaseModel):
    credential: str = ""


class YouTubeMusicConfigRequest(BaseModel):
    mode: Literal["browser", "cookies_txt"]
    browser: str = "edge"
    cookies_txt: str = ""
    verify: bool = True


def _account_status(db, provider: str) -> MusicAccount:
    """返回标准三字段账号状态，保持网易云既有契约兼容。"""
    has_session = provider in db.music_sessions
    is_expired = db.music_expired_map.get(provider, False)
    if provider == "netease":
        has_session = bool(db.music_session)
        is_expired = bool(db.music_expired)
        nickname = db.music_nickname
    else:
        nickname = db.music_nicknames.get(provider, "")
    return MusicAccount(
        status="connected" if has_session else "expired" if is_expired else "signed_out",
        nickname=nickname,
        persistent=PERSISTENT,
    )


def _platform_detail(db, provider: str) -> MusicPlatformStatus:
    """生成含认证方式与说明的多平台统一状态视图。"""
    base = _account_status(db, provider)
    auth_mode = ""
    detail = ""
    if provider == "youtube_music":
        secret = db.music_sessions.get("youtube_music")
        cfg = parse_youtube_session(secret.get_secret_value()) if secret else None
        if cfg:
            auth_mode = cfg["mode"]
            detail = f"认证方式：{youtube_display_label(cfg)}"
    elif provider == "netease" and base.status == "connected":
        auth_mode = "cookie"
    elif provider == "qqmusic" and base.status == "connected":
        auth_mode = "cookie"
    return MusicPlatformStatus(**base.model_dump(), auth_mode=auth_mode, detail=detail)


@asynccontextmanager
async def _client(db, *, direct_first: bool = True, platform_label: str = "网易云"):
    """国内音乐站优先直连避免海外代理触发风控，直连异常时若已配代理再自动回退。"""
    settings = await db.get_settings()
    try:
        if direct_first and settings.active_proxy_url:
            direct_settings = settings.model_copy(update={"proxy_enabled": False})
            try:
                async with build_http_client(direct_settings) as direct_client:
                    yield direct_client
                return
            except httpx.TransportError:
                pass
        async with build_http_client(settings) as client:
            yield client
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        detail = str(exc) if isinstance(exc, ValueError) else ""
        if not detail or len(detail) > 120:
            detail = f"{platform_label}暂时无法确认登录，请检查网络或代理后重试"
        raise ApiError(502, "MUSIC_LOGIN_UNAVAILABLE", detail) from exc


@music_router.get("")
async def list_music_accounts(services: Services) -> MusicAccountsSnapshot:
    """一次返回网易云、QQ 音乐与 YouTube Music 三个音乐平台的连接状态。"""
    db = services.db
    return MusicAccountsSnapshot(
        netease=_platform_detail(db, "netease"),
        qqmusic=_platform_detail(db, "qqmusic"),
        youtube_music=_platform_detail(db, "youtube_music"),
    )


@music_router.get("/netease")
async def music_account(services: Services) -> MusicAccount:
    """只返回网易云可展示的账号状态。"""
    return _account_status(services.db, "netease")


@music_router.post("/netease/verify")
async def verify_account(services: Services) -> MusicAccount:
    """重新核对网易云当前会话，官方明确返回未登录时才标记失效。"""
    db = services.db
    async with services.music_login_lock:
        session = db.music_session
        prev_nickname = db.music_nickname
    if session:
        async with _client(db, platform_label="网易云") as client:
            nickname = await nickname_for(client, session.get_secret_value())
        async with services.music_login_lock:
            if db.music_session is session:
                if nickname is None:
                    await db.save_music_session(expired=True)
                elif nickname != prev_nickname:
                    await db.save_music_session(session.get_secret_value(), nickname)
    return await music_account(services)


@music_router.post("/netease/cookie")
async def login_netease_cookie(body: MusicCookieRequest, services: Services) -> MusicAccount:
    """通过官网抓取或手动粘贴的 MUSIC_U Cookie 登录网易云并核验昵称。"""
    try:
        token = normalize_music_u(body.credential)
    except ValueError as exc:
        raise ApiError(422, "VALIDATION_ERROR", str(exc)) from exc
    async with _client(services.db, platform_label="网易云") as client:
        nickname = await nickname_for(client, token)
    if not nickname:
        raise ApiError(409, "MUSIC_LOGIN_INVALID", "网易云 Cookie 已失效或未登录，请重新登录后再试")
    async with services.music_login_lock:
        services.music_challenge = None
        await services.db.save_music_session(token, nickname)
    return await music_account(services)


@music_router.post("/netease/login")
async def start_login(services: Services) -> LoginCode:
    """优先使用新版 type=3 申请官方二维码，不可用时平滑回退 type=1。"""
    qr_type = 3
    async with _client(services.db, platform_label="网易云") as client:
        result = (await netease_request(client, "login/qrcode/unikey", {"type": 3})).json()
        key = result.get("unikey")
        if result.get("code") != 200 or not isinstance(key, str) or not 0 < len(key) <= 512:
            qr_type = 1
            result = (await netease_request(client, "login/qrcode/unikey", {"type": 1})).json()
            key = result.get("unikey")
    if result.get("code") != 200 or not isinstance(key, str) or not 0 < len(key) <= 512:
        raise ApiError(502, "MUSIC_QR_UNAVAILABLE", "网易云暂未签发登录二维码，请改用「网页一键登录」或稍后重试")
    svg = qrcode.make("https://music.163.com/login?" + urlencode({"codekey": key}), image_factory=SvgPathImage)
    login_id = uuid4().hex
    async with services.music_login_lock:
        services.music_challenge = (login_id, key, monotonic() + 180, qr_type)
    return LoginCode(id=login_id, expires_in=180, qr_image="data:image/svg+xml;base64," + b64encode(svg.to_string()).decode())


@music_router.get("/netease/login/{login_id}")
async def check_login(login_id: str, services: Services) -> LoginProgress:
    """仅在扫码确认和账号验证均通过后保存登录状态，风控时透传清晰引导。"""
    async with services.music_login_lock:
        pending = services.music_challenge
    if not pending or pending[0] != login_id or monotonic() >= pending[2]:
        return LoginProgress(status="expired")
    qr_type = pending[3] if len(pending) > 3 else 1
    async with _client(services.db, platform_label="网易云") as client:
        result = await netease_request(client, "login/qrcode/client/login", {"key": pending[1], "type": qr_type})
        payload = result.json()
        code = payload.get("code")
        if code in (801, 802):
            return LoginProgress(status="waiting" if code == 801 else "scanned")
        if code == 800:
            async with services.music_login_lock:
                if services.music_challenge == pending:
                    services.music_challenge = None
            return LoginProgress(status="expired")
        if code in (-460, -462, 8821):
            async with services.music_login_lock:
                if services.music_challenge == pending:
                    services.music_challenge = None
            raise ApiError(409, "MUSIC_LOGIN_RISK", f"网易云触发扫码风控（{code}），请改用「网页一键登录」或「导入 Cookie」")
        if code != 803:
            raise ApiError(502, "MUSIC_LOGIN_UNAVAILABLE", "网易云暂未确认扫码状态，可改用「网页一键登录」或重新扫码")
        cookie = extract_music_u(result, client)
        nickname = await nickname_for(client, cookie) if cookie else None
    async with services.music_login_lock:
        if services.music_challenge != pending:
            return LoginProgress(status="expired")
        if not cookie or not nickname:
            services.music_challenge = None
            raise ApiError(409, "MUSIC_LOGIN_INCOMPLETE", "网易云未返回有效账号票据，请改用「网页一键登录」或重试")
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
    """清除网易云本机授权与待处理的二维码。"""
    async with services.music_login_lock:
        services.music_challenge = None
        await services.db.save_music_session()
        return await music_account(services)


@music_router.get("/qqmusic")
async def qqmusic_account(services: Services) -> MusicPlatformStatus:
    """返回 QQ 音乐当前登录状态。"""
    return _platform_detail(services.db, "qqmusic")


@music_router.post("/qqmusic/cookie")
async def login_qqmusic_cookie(body: MusicCookieRequest, services: Services) -> MusicPlatformStatus:
    """校验 QQ 音乐 Cookie 并使用 DPAPI 加密保存。"""
    try:
        parse_qqmusic_cookie(body.credential)
    except ValueError as exc:
        raise ApiError(422, "VALIDATION_ERROR", str(exc)) from exc
    async with _client(services.db, platform_label="QQ 音乐") as client:
        verified = await verify_qqmusic_cookie(client, body.credential)
    if verified is None:
        raise ApiError(409, "MUSIC_LOGIN_INVALID", "QQ 音乐 Cookie 已失效或未登录，请重新登录后再试")
    normalized, nickname = verified
    async with services.music_login_lock:
        await services.db.save_music_account("qqmusic", normalized, nickname)
    return _platform_detail(services.db, "qqmusic")


@music_router.post("/qqmusic/verify")
async def verify_qqmusic_account(services: Services) -> MusicPlatformStatus:
    """核验本机保存的 QQ 音乐会话是否仍然有效。"""
    db = services.db
    async with services.music_login_lock:
        session = db.music_sessions.get("qqmusic")
        prev_nickname = db.music_nicknames.get("qqmusic", "")
    if session:
        async with _client(db, platform_label="QQ 音乐") as client:
            verified = await verify_qqmusic_cookie(client, session.get_secret_value())
        async with services.music_login_lock:
            if db.music_sessions.get("qqmusic") is session:
                if verified is None:
                    await db.save_music_account("qqmusic", expired=True)
                elif verified[1] != prev_nickname or verified[0] != session.get_secret_value():
                    await db.save_music_account("qqmusic", verified[0], verified[1])
    return _platform_detail(db, "qqmusic")


@music_router.delete("/qqmusic")
async def disconnect_qqmusic(services: Services) -> MusicPlatformStatus:
    """清除本机保存的 QQ 音乐授权。"""
    async with services.music_login_lock:
        await services.db.save_music_account("qqmusic")
    return _platform_detail(services.db, "qqmusic")


@music_router.get("/youtube_music")
async def youtube_music_account(services: Services) -> MusicPlatformStatus:
    """返回 YouTube Music 认证方式与状态。"""
    return _platform_detail(services.db, "youtube_music")


@music_router.post("/youtube_music/config")
async def save_youtube_music_config(
    body: YouTubeMusicConfigRequest, services: Services
) -> MusicPlatformStatus:
    """保存并可选实时校验 YouTube Music 本机浏览器或 cookies.txt 会话。"""
    try:
        serialized = serialize_youtube_session(
            body.mode, browser=body.browser, cookies_txt=body.cookies_txt
        )
    except ValueError as exc:
        raise ApiError(422, "VALIDATION_ERROR", str(exc)) from exc

    settings = await services.db.get_settings()
    if body.verify:
        ok, nickname, detail = await verify_youtube_auth(serialized, settings, services.engine_manager)
        if not ok:
            raise ApiError(409, "MUSIC_LOGIN_INVALID", detail)
    else:
        cfg = parse_youtube_session(serialized)
        nickname = youtube_display_label(cfg)
        detail = "已保存 YouTube Music 认证配置"

    async with services.music_login_lock:
        await services.db.save_music_account("youtube_music", serialized, nickname)
    result = _platform_detail(services.db, "youtube_music")
    return result.model_copy(update={"detail": detail})


@music_router.post("/youtube_music/verify")
async def verify_youtube_music_account(services: Services) -> MusicPlatformStatus:
    """通过 yt-dlp 只读模拟校验本机 YouTube Music 会话连通性。"""
    db = services.db
    async with services.music_login_lock:
        session = db.music_sessions.get("youtube_music")
    if not session:
        return _platform_detail(db, "youtube_music")
    settings = await db.get_settings()
    ok, nickname, detail = await verify_youtube_auth(
        session.get_secret_value(), settings, services.engine_manager
    )
    if not ok:
        raise ApiError(409, "MUSIC_LOGIN_INVALID", detail)
    async with services.music_login_lock:
        if db.music_sessions.get("youtube_music") is session and nickname != db.music_nicknames.get("youtube_music"):
            await db.save_music_account("youtube_music", session.get_secret_value(), nickname)
    return _platform_detail(db, "youtube_music").model_copy(update={"detail": detail})


@music_router.delete("/youtube_music")
async def disconnect_youtube_music(services: Services) -> MusicPlatformStatus:
    """清除本机保存的 YouTube Music 会话配置。"""
    async with services.music_login_lock:
        await services.db.save_music_account("youtube_music")
    return _platform_detail(services.db, "youtube_music")
