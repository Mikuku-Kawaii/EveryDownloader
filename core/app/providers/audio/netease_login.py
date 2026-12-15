"""通过网易云官方扫码和账号接口确认当前会话。"""

import re

import httpx

BASE = "https://music.163.com/api/"
_COOKIES = re.compile(r"[A-Za-z0-9%._~+/=:-]{1,8192}")


async def netease_request(client, path: str, params=None, cookie: str = "") -> httpx.Response:
    """将登录凭据仅发送至固定的网易云 API 地址。"""
    headers = {"Referer": "https://music.163.com/"}
    if cookie:
        if not _COOKIES.fullmatch(cookie):
            raise ValueError("网易云账号凭据无效，请重新登录")
        headers["Cookie"] = f"MUSIC_U={cookie}"
    response = await client.get(BASE + path, params=params, headers=headers, follow_redirects=False)
    response.raise_for_status()
    return response


async def nickname_for(client, cookie: str) -> str | None:
    """向官方核对身份，区分登录失效与临时服务异常。"""
    data = (await netease_request(client, "nuser/account/get", cookie=cookie)).json()
    if data.get("code") in (301, 401) or (data.get("code") == 200 and not data.get("account")):
        return None
    if data.get("code") != 200 or not (data.get("account") or {}).get("id"):
        raise ValueError("网易云暂时无法确认账号")
    return str((data.get("profile") or {}).get("nickname") or "网易云用户")
