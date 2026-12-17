"""检查扫码状态、账号隔离、权限变更和歌曲任务的完整交接。"""

from base64 import b64decode
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.core.music_credentials import PERSISTENT
from app.main import create_app
from app.providers.audio.netease_login import BASE
from test_core_api import open_api, set_download_settings, wait_for_task

pytestmark = pytest.mark.asyncio
ACCOUNT = "/api/music/accounts/netease"
SESSION = "test-account-session"


def login_routes(mock):
    """构造平台扫码、确认与身份验证回执。"""
    mock.get(BASE + "login/qrcode/unikey").respond(json={"code": 200, "unikey": "one-code"})
    poll = mock.get(BASE + "login/qrcode/client/login").respond(json={"code": 801})

    def identity(request):
        assert request.headers["cookie"] == "MUSIC_U=" + SESSION
        return httpx.Response(200, json={"code": 200, "account": {"id": 423}, "profile": {"nickname": "测试用户"}})

    return poll, mock.get(BASE + "nuser/account/get").mock(side_effect=identity)


async def test_qr_confirmation_storage_restart_and_revocation(tmp_path, respx_mock):
    """替换和取消二维码后回执失效，只保存经官方复核的非明文凭据。"""
    poll, identity = login_routes(respx_mock)
    config = Settings(data_dir=tmp_path, session_token="test-token")
    async with open_api(create_app(config)) as api:
        assert (await api.get(ACCOUNT)).status_code == 401
    config = Settings(data_dir=tmp_path, session_token="")
    async with open_api(create_app(config)) as api:
        first = (await api.post(ACCOUNT + "/login")).raise_for_status().json()
        assert b"<svg" in b64decode(first["qr_image"].split(",")[1])
        path = ACCOUNT + "/login/" + first["id"]
        assert (await api.get(path)).json()["status"] == "waiting"
        code = (await api.post(ACCOUNT + "/login")).json()
        assert (await api.get(path)).json()["status"] == "expired"
        path = ACCOUNT + "/login/" + code["id"]
        poll.respond(json={"code": 802})
        assert (await api.get(path)).json()["status"] == "scanned"
        poll.respond(json={"code": 803})
        assert (await api.get(path)).status_code == 409
        assert (await api.get(ACCOUNT)).json()["status"] == "signed_out"
        path = ACCOUNT + "/login/" + (await api.post(ACCOUNT + "/login")).json()["id"]
        assert (await api.delete(path)).is_success and (await api.get(path)).json()["status"] == "expired"
        path = ACCOUNT + "/login/" + (await api.post(ACCOUNT + "/login")).json()["id"]
        poll.respond(json={"code": 803}, headers={"set-cookie": f"MUSIC_U={SESSION}; Path=/; Secure"})
        confirmed = await api.get(path)
        assert confirmed.json()["status"] == "connected" and confirmed.headers["cache-control"] == "no-store"
        account = await api.get(ACCOUNT)
        assert account.json() == {"status": "connected", "nickname": "测试用户", "persistent": PERSISTENT}
        assert SESSION not in account.text + (await api.get("/api/settings")).text
    assert SESSION.encode() not in config.db_path.read_bytes()
    async with open_api(create_app(config)) as api:
        assert (await api.get(ACCOUNT)).json()["status"] == ("connected" if PERSISTENT else "signed_out")
        if PERSISTENT:
            identity.respond(503)
            assert (await api.post(ACCOUNT + "/verify")).status_code == 502
            assert (await api.get(ACCOUNT)).json()["status"] == "connected"
            identity.respond(json={"code": 200, "account": None, "profile": None})
            assert (await api.post(ACCOUNT + "/verify")).json()["status"] == "expired"
        assert (await api.delete(ACCOUNT)).json()["status"] == "signed_out"


async def test_paid_album_account_entitlement_task_and_logout(tmp_path, respx_mock):
    """登录改变同一检索的可下载项，执行时只读官方导出，CDN 不接触账号凭据。"""
    poll, _ = login_routes(respx_mock)
    poll.respond(json={"code": 803}, headers={"set-cookie": f"MUSIC_U={SESSION}; Path=/; Secure"})
    allowed = [True]
    respx_mock.get(BASE + "search/get").respond(json={"code": 200, "result": {"songs": [{"id": 88, "name": "已购曲目"}]}})
    respx_mock.get(BASE + "song/enhance/player/url").respond(json={"code": 200, "data": []})

    def details(request):
        authenticated = request.headers.get("cookie") == "MUSIC_U=" + SESSION
        return httpx.Response(200, json={"code": 200, "privileges": [
            {"id": 88, "dl": 320000 if authenticated and allowed[0] else 0, "st": 0}]})

    respx_mock.get(BASE + "v3/song/detail").mock(side_effect=details)
    download = respx_mock.get(BASE + "song/enhance/download/url").respond(json={"code": 200, "data": {
        "code": 200, "id": 88, "type": "mp3", "url": "https://m1.music.126.net/entitled.mp3"}})
    cdn = respx_mock.get("https://m1.music.126.net/entitled.mp3").respond(content=b"ID3-content")
    config = Settings(data_dir=tmp_path, session_token="")
    async with open_api(create_app(config)) as api:
        await set_download_settings(api, config)
        params = {"category": "audio", "subtype": "single", "provider": "netease", "q": "已购"}

        async def song():
            return (await api.get("/api/search", params=params)).json()["items"][0]

        assert (await song())["metadata"]["access_mode"] == "platform"
        path = ACCOUNT + "/login/" + (await api.post(ACCOUNT + "/login")).json()["id"]
        assert (await api.get(path)).json()["status"] == "connected"
        hit = await song()
        assert hit["metadata"]["access_mode"] == "account_download" and not download.called
        payload = {"title": hit["title"], "provider": "netease", "category": "audio", "subtype": "single",
                   "engine": "http_tree", "payload": hit["download_payload"]}
        task = (await api.post("/api/tasks", json=payload)).raise_for_status().json()
        saved = Path((await wait_for_task(api, task["id"], "completed"))["save_path"])
        assert saved.read_bytes() == b"ID3-content" and saved.suffix == ".mp3"
        assert download.calls.last.request.headers["cookie"] == "MUSIC_U=" + SESSION
        assert "cookie" not in cdn.calls.last.request.headers
        allowed[0] = False
        denied = (await api.post("/api/tasks", json={**payload, "title": "权限已撤销"})).raise_for_status().json()
        assert "下载权限" in (await wait_for_task(api, denied["id"], "failed"))["error_message"]
        assert download.call_count == 1 and cdn.call_count == 1
        await api.delete(ACCOUNT)
        assert (await song())["metadata"]["access_mode"] == "platform"


async def test_netease_cookie_login_risk_and_direct_first(tmp_path, respx_mock):
    """网易云支持直连优先、多 Set-Cookie 提取、风控识别与手动导入 MUSIC_U。"""
    from app.providers.audio.netease_login import extract_music_u, normalize_music_u

    assert normalize_music_u(f"foo=1; MUSIC_U={SESSION}; __csrf=abc") == SESSION
    fake_resp = httpx.Response(
        200,
        headers=[
            ("set-cookie", "MUSIC_U=; Max-Age=0; Path=/"),
            ("set-cookie", f"MUSIC_U={SESSION}; Path=/; HttpOnly"),
        ],
    )
    assert extract_music_u(fake_resp) == SESSION

    respx_mock.get(BASE + "login/qrcode/unikey").respond(json={"code": 200, "unikey": "rk-1"})
    respx_mock.get(BASE + "login/qrcode/client/login").respond(json={"code": -460})
    respx_mock.get(BASE + "nuser/account/get").respond(
        json={"code": 200, "account": {"id": 99}, "profile": {"nickname": "Cookie用户"}}
    )

    config = Settings(data_dir=tmp_path, session_token="")
    async with open_api(create_app(config)) as api:
        await api.patch("/api/settings", json={"proxy_enabled": True, "proxy_url": "http://127.0.0.1:1"})
        qr = (await api.post(ACCOUNT + "/login")).raise_for_status().json()
        risk = await api.get(ACCOUNT + "/login/" + qr["id"])
        assert risk.status_code == 409 and risk.json()["code"] == "MUSIC_LOGIN_RISK"

        logged = (
            await api.post(ACCOUNT + "/cookie", json={"credential": f"MUSIC_U={SESSION}; __csrf=x"})
        ).raise_for_status().json()
        assert logged["status"] == "connected" and logged["nickname"] == "Cookie用户"


async def test_qqmusic_and_youtube_music_accounts_and_cleanup(tmp_path, respx_mock):
    """QQ 音乐 Cookie 核验可解锁曲目下载，YouTube Music 会话持久化且临时文件用后即删。"""
    from app.core.models import AppSettings
    from app.providers.audio.youtube_login import ytdlp_cookie_args
    from pydantic import SecretStr

    qq_cookie = "uin=o0123456; qqmusic_key=Q_H_L_TESTKEY; p_uin=o0123456"
    respx_mock.get("https://c.y.qq.com/rsc/fcgi-bin/fcg_get_profile_homepage.fcg").respond(
        json={"code": 0, "data": {"creator": {"nick": "QQ测试用户"}}}
    )
    respx_mock.get("https://c.y.qq.com/soso/fcgi-bin/client_search_cp").respond(
        json={"code": 0, "data": {"song": {"list": [
            {"songmid": "QQMID1", "songname": "会员歌曲", "singer": [{"name": "歌手"}], "albumname": "专辑",
             "albummid": "ALB1", "pay": {"pay_down": 1, "pay_play": 1}}
        ]}}}
    )

    def vkey(request):
        has_cookie = "qqmusic_key=Q_H_L_TESTKEY" in request.headers.get("cookie", "")
        if has_cookie:
            return httpx.Response(200, json={
                "code": 0,
                "request": {"code": 0, "data": {
                    "sip": ["https://dl.stream.qqmusic.qq.com/"],
                    "midurlinfo": [{"songmid": "QQMID1", "result": 0, "purl": "M500QQMID1.mp3?vkey=1"}],
                }},
            })
        return httpx.Response(200, json={"code": 0, "request": {"code": 0, "data": {"sip": [], "midurlinfo": []}}})

    respx_mock.get("https://u.y.qq.com/cgi-bin/musicu.fcg").mock(side_effect=vkey)
    respx_mock.get("https://dl.stream.qqmusic.qq.com/M500QQMID1.mp3").respond(content=b"QQ-MP3")

    cookies_txt = "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t1900000000\tSAPISID\tabc123\n"
    config = Settings(data_dir=tmp_path, session_token="")
    async with open_api(create_app(config)) as api:
        await set_download_settings(api, config)
        qq_res = (await api.post("/api/music/accounts/qqmusic/cookie", json={"credential": qq_cookie})).raise_for_status().json()
        assert qq_res["status"] == "connected" and qq_res["nickname"] == "QQ测试用户"

        search = (await api.get("/api/search", params={
            "category": "audio", "subtype": "single", "provider": "qqmusic", "q": "会员", "direct_only": True
        })).raise_for_status().json()
        assert search["items"][0]["metadata"]["access_mode"] == "account_download"

        task = (await api.post("/api/tasks", json={
            "title": "QQ会员曲", "provider": "qqmusic", "category": "audio", "subtype": "single",
            "engine": "http_tree", "payload": search["items"][0]["download_payload"],
        })).raise_for_status().json()
        done = await wait_for_task(api, task["id"], "completed")
        assert Path(done["save_path"]).read_bytes() == b"QQ-MP3"

        yt_res = (await api.post("/api/music/accounts/youtube_music/config", json={
            "mode": "cookies_txt", "cookies_txt": cookies_txt, "verify": False,
        })).raise_for_status().json()
        assert yt_res["status"] == "connected" and yt_res["auth_mode"] == "cookies_txt"

        snap = (await api.get("/api/music/accounts")).raise_for_status().json()
        assert snap["qqmusic"]["status"] == "connected" and snap["youtube_music"]["status"] == "connected"

        assert (await api.delete("/api/music/accounts/qqmusic")).json()["status"] == "signed_out"
        assert (await api.delete("/api/music/accounts/youtube_music")).json()["status"] == "signed_out"

    # 验证临时 cookies.txt 用完立即销毁
    import json

    temp_settings = AppSettings()
    temp_settings._youtube_music_session = SecretStr(
        json.dumps({"mode": "cookies_txt", "cookies_txt": cookies_txt})
    )
    with ytdlp_cookie_args(temp_settings) as args:
        assert args[0] == "--cookies"
        temp_file = Path(args[1])
        assert temp_file.is_file()
    assert not temp_file.exists()
