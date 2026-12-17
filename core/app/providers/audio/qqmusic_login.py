"""QQ 音乐 Cookie 解析、清洗与账号身份核验。"""

from __future__ import annotations

import re

import httpx

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_PROFILE_URL = "https://c.y.qq.com/rsc/fcgi-bin/fcg_get_profile_homepage.fcg"
_ALLOWED_KEYS = (
    "uin",
    "o_cookie",
    "p_uin",
    "wxuin",
    "qqmusic_key",
    "qm_keyst",
    "psrf_qqaccess_token",
    "psrf_qqopenid",
    "psrf_qqunionid",
    "tmeLoginType",
    "euin",
    "wxrefresh_token",
    "wxunionid",
)
_ALLOWED_MAP = {key.casefold(): key for key in _ALLOWED_KEYS}
_SECRET_KEYS = frozenset({"qqmusic_key", "qm_keyst", "psrf_qqaccess_token"})
_IDENTITY_KEYS = frozenset({"uin", "o_cookie", "p_uin", "wxuin", "euin", "psrf_qqopenid"})
_COOKIE_VALUE_RE = re.compile(r"[A-Za-z0-9%._~+/=:@-]{1,4096}")


def extract_qqmusic_uin(cookies: dict[str, str]) -> str:
    """从已清洗的 Cookie 字典中提取干净的数字 QQ/微信 UIN。"""
    for field in ("uin", "p_uin", "o_cookie", "wxuin"):
        raw = cookies.get(field, "").strip()
        if not raw:
            continue
        digits = raw.lstrip("oO").lstrip("0")
        if digits.isdigit():
            return digits
    return "0"


def parse_qqmusic_cookie(raw: str) -> tuple[str, str]:
    """清洗并校验 QQ 音乐网页会话 Cookie，返回 (规范化 Cookie 串, 数字 UIN)。"""
    text = (raw or "").strip()
    if text.casefold().startswith("cookie:"):
        text = text.split(":", 1)[1].strip()
    if not text:
        raise ValueError("请粘贴 QQ 音乐登录 Cookie")

    kept: dict[str, str] = {}
    for part in text.replace("\n", ";").split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        raw_key, raw_val = part.split("=", 1)
        canonical = _ALLOWED_MAP.get(raw_key.strip().casefold())
        if not canonical:
            continue
        value = raw_val.strip().strip('"').strip("'")
        if not value or not _COOKIE_VALUE_RE.fullmatch(value):
            continue
        kept[canonical] = value

    if not any(kept.get(key) for key in _SECRET_KEYS):
        raise ValueError("Cookie 中缺少 qqmusic_key 或 qm_keyst 票据，请先登录 QQ 音乐官网")
    if not any(kept.get(key) for key in _IDENTITY_KEYS):
        raise ValueError("Cookie 中缺少 uin / wxuin 账号标识，请重新复制完整登录 Cookie")

    normalized = "; ".join(f"{key}={kept[key]}" for key in _ALLOWED_KEYS if key in kept)
    return normalized, extract_qqmusic_uin(kept)


def qqmusic_headers(raw_cookie: str) -> tuple[dict[str, str], str]:
    """构造请求 QQ 音乐接口所需的标准头与数字 UIN。"""
    normalized, uin = parse_qqmusic_cookie(raw_cookie)
    headers = {
        "Referer": "https://y.qq.com/",
        "Origin": "https://y.qq.com",
        "User-Agent": _BROWSER_UA,
        "Cookie": normalized,
    }
    return headers, uin


async def verify_qqmusic_cookie(client: httpx.AsyncClient, raw_cookie: str) -> tuple[str, str] | None:
    """向 QQ 音乐官网核验当前会话，有效返回 (规范化 Cookie, 昵称)，失效返回 None。"""
    normalized, uin = parse_qqmusic_cookie(raw_cookie)
    headers = {
        "Referer": "https://y.qq.com/",
        "Origin": "https://y.qq.com",
        "User-Agent": _BROWSER_UA,
        "Cookie": normalized,
    }
    response = await client.get(
        _PROFILE_URL,
        params={"format": "json", "cid": "205360838", "reqfrom": "1", "reqtype": "0"},
        headers=headers,
        follow_redirects=False,
    )
    response.raise_for_status()
    data = response.json()
    code = data.get("code")
    subcode = data.get("subcode")
    if code in (1000, 400001) or subcode == 1000:
        return None
    if code != 0:
        raise ValueError(f"QQ 音乐暂时无法确认登录状态（代码 {code}）")
    creator = (data.get("data") or {}).get("creator") or {}
    nick = str(creator.get("nick") or "").strip()
    if not nick:
        nick = f"QQ 音乐用户 ({uin})" if uin and uin != "0" else "QQ 音乐用户"
    return normalized, nick
