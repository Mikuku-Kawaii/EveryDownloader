"""通过网易云官方扫码和账号接口确认当前会话，补齐 PC 客户端环境头并支持 Cookie 提取。"""

import re
from http.cookies import SimpleCookie

import httpx

BASE = "https://music.163.com/api/"
_COOKIES = re.compile(r"[A-Za-z0-9%._~+/=:-]{1,8192}")
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_ANON_COOKIE = "os=pc; appver=3.0.18.203152; channel=netease"


def normalize_music_u(raw: str) -> str:
    """从纯 token 或完整 Cookie 串中提取并校验有效的 MUSIC_U 凭据。"""
    text = (raw or "").strip()
    if text.casefold().startswith("cookie:"):
        text = text.split(":", 1)[1].strip()
    if "=" in text or ";" in text:
        parsed = ""
        for part in text.replace("\n", ";").split(";"):
            part = part.strip()
            if "=" not in part:
                continue
            key, val = part.split("=", 1)
            if key.strip().upper() == "MUSIC_U":
                parsed = val.strip().strip('"').strip("'")
                break
        if not parsed:
            raise ValueError("未在粘贴内容中找到 MUSIC_U Cookie 字段")
        text = parsed
    if not _COOKIES.fullmatch(text):
        raise ValueError("网易云 MUSIC_U 凭据格式无效，请重新检查")
    return text


def extract_music_u(response: httpx.Response, client: httpx.AsyncClient | None = None) -> str | None:
    """从多段 Set-Cookie 响应头及客户端 Cookie 罐中提取最新的非空 MUSIC_U。"""
    candidates: list[str] = []
    for header in response.headers.get_list("set-cookie"):
        jar = SimpleCookie()
        try:
            jar.load(header)
        except Exception:
            continue
        morsel = jar.get("MUSIC_U")
        if morsel is not None:
            max_age = str(morsel.get("max-age") or "").strip()
            val = (morsel.value or "").strip()
            if val and val.lower() not in {"deleted", "null", "none"} and max_age != "0":
                candidates.append(val)
    if candidates:
        return candidates[-1]
    direct = response.cookies.get("MUSIC_U")
    if direct:
        return direct
    if client is not None:
        jar_val = client.cookies.get("MUSIC_U")
        if jar_val:
            return jar_val
    return None


async def netease_request(client, path: str, params=None, cookie: str = "") -> httpx.Response:
    """将登录凭据仅发送至固定的网易云 API 地址。"""
    headers = {
        "Referer": "https://music.163.com/",
        "Origin": "https://music.163.com",
        "User-Agent": _BROWSER_UA,
    }
    if cookie:
        clean = normalize_music_u(cookie)
        headers["Cookie"] = f"MUSIC_U={clean}"
    else:
        headers["Cookie"] = _ANON_COOKIE
    response = await client.get(BASE + path, params=params, headers=headers, follow_redirects=False)
    response.raise_for_status()
    return response


async def nickname_for(client, cookie: str) -> str | None:
    """向官方核对身份，准确区分登录失效、风控拦截与临时服务异常。"""
    clean = normalize_music_u(cookie)
    data = (await netease_request(client, "nuser/account/get", cookie=clean)).json()
    code = data.get("code")
    if code in (301, 401) or (code == 200 and not data.get("account")):
        return None
    if code in (-460, -462, 8821):
        raise ValueError(f"网易云触发风控校验（代码 {code}），请改用「网页一键登录」或「导入 Cookie」")
    if code != 200 or not (data.get("account") or {}).get("id"):
        raise ValueError("网易云暂时无法确认账号")
    return str((data.get("profile") or {}).get("nickname") or "网易云用户")
