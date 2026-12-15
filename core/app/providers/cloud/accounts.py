"""用平台原生的只读接口检测账号凭证。"""

import base64
import json
import re
from datetime import datetime, timedelta, timezone
from hashlib import md5
from secrets import randbelow, token_hex
from time import time, time_ns
from urllib.parse import quote, unquote
from uuid import uuid4

import httpx

from app.providers.cloud.account_crypto import aes
from app.providers.cloud.drivers import AliyunDriver, BaiduDriver, Pan123Driver, QuarkUcDriver, TianyiDriver
from app.providers.cloud.github import GitHubDriver
from app.providers.cloud.lanzou import LanzouDriver
from app.providers.cloud.platforms import PLATFORMS
from app.providers.cloud.transport import (
    WEB_UA, CloudError, JsonObject, bearer_headers, check_http, clean_credential, cookie_headers, flag, integer,
    json_object, obj, provider_failure, string,
)


def _pairs(credential: str) -> dict[str, str]:
    """读取 Cookie 或用户复制的请求参数。"""
    value = cookie_headers(credential).get("Cookie", "")
    return {
        name.strip().lower(): content.strip() for field in value.split(";")
        for name, separator, content in [field.partition("=")] if separator
    }


def _account_name(data: JsonObject, *keys: str, identity: tuple[str, ...], fallback: str) -> str:
    """要求返回身份标识或昵称才确认账号连接。"""
    name = string(data, *keys)
    if name or string(data, *identity):
        return name or fallback
    raise CloudError("网盘未返回有效的账号信息，请检查凭证是否来自已登录的网页。")


async def _read(
    client: httpx.AsyncClient, method: str, url: str, *, headers: dict[str, str] | None = None,
    params: JsonObject | None = None, body: JsonObject | None = None, content: str | None = None,
) -> JsonObject:
    """发送只读凭证检测，禁止跟随登录或跨站跳转。"""
    response = await client.request(
        method, url, headers={"User-Agent": WEB_UA, **(headers or {})}, params=params,
        json=body, content=content, follow_redirects=False,
    )
    data = json_object(response)
    check_http(response)
    return data


async def _mobile_account(client: httpx.AsyncClient, credential: str) -> str:
    """检测中国移动云盘账号的网页授权与个人空间。"""
    cookies = _pairs(credential)
    auth = unquote(cookies.get("authorization", "")) or re.sub(r"^Authorization:\s*", "", credential, flags=re.I)
    if not auth or ";" in auth:
        raise CloudError("请复制中国移动云盘的 Authorization 或含该字段的 Cookie。")
    if not auth.startswith(("Basic ", "Bearer ")):
        auth = "Basic " + auth
    auth = clean_credential(auth)
    body = json.dumps({"userDomainId": unquote(cookies.get("ud_id", ""))}, separators=(",", ":"))
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
    nonce = token_hex(8)

    def digest(text: str) -> str:
        """计算移动云盘网页签名中的 MD5。"""
        return md5(text.encode(), usedforsecurity=False).hexdigest()

    encoded = base64.b64encode("".join(sorted(quote(body, safe="!~*'()"))).encode()).decode()
    signature = digest(digest(encoded) + digest(f"{stamp}:{nonce}")).upper()
    headers = {
        "Authorization": auth, "mcloud-sign": f"{stamp},{nonce},{signature}",
        "Origin": "https://yun.139.com", "Referer": "https://yun.139.com/",
        "Content-Type": "application/json;charset=UTF-8", "x-yun-channel-source": "10000034",
        "x-yun-app-channel": "10000034", "mcloud-version": "7.17.9", "mcloud-client": "10701",
        "mcloud-channel": "1000101", "mcloud-route": "001", "x-yun-svc-type": "1", "caller": "web",
        "x-yun-module-type": "100", "x-yun-api-version": "v1",
    }
    if "authorization" in cookies:
        headers.update(cookie_headers(credential))
    if skey := unquote(cookies.get("skey", "")):
        headers["mcloud-skey"] = clean_credential(skey)
    value = await _read(client, "POST", "https://user-njs.yun.139.com/user/disk/quota/detail",
                        headers=headers, content=body)
    data = obj(value.get("data"))
    quota = obj(data.get("diskInfo")) or data
    if value.get("success") is False or not string(quota, "diskSize"):
        raise provider_failure(value, default="移动云盘未返回有效账号信息，请检查网页授权。")
    return string(data, "nickname", "userName") or "移动云盘用户"


async def _unicom_account(client: httpx.AsyncClient, credential: str) -> str:
    """用中国联通云盘的网页账号查询协议校验 Access-Token。"""
    access = re.sub(r"^(?:(?:X-YP-)?Access-?Token:\s*|Bearer\s+)", "", credential, flags=re.I)
    stamp, seq = time_ns() // 1_000_000, 100_000 + randbelow(8999)
    origin = "https://panservice.mail.wo.cn"
    channel, action, client_id = "api-user", "AppQueryUser", "1001000035"
    key, iv = b"iELf0UL07o6I8eRK", b"wNSOYIB1k1DjY5lA"
    request = json.dumps({"accessToken": access}, separators=(",", ":")).encode()
    body = {
        "header": {
            "key": action, "resTime": stamp, "reqSeq": seq, "channel": channel, "version": "",
            "sign": md5(f"{action}{stamp}{seq}{channel}".encode(), usedforsecurity=False).hexdigest(),
        },
        "body": {"clientId": client_id, "secret": True, "param": base64.b64encode(aes(request, key, iv=iv)).decode()},
    }
    response = await _read(client, "POST", f"{origin}/{channel}/dispatcher", body=body, headers={
        "Origin": origin, "Referer": origin + "/h5/wocloud_ai/login", "X-PATH": "/h5/wocloud_ai/login",
        "X-CM-SERVICE": "PHONE", "Client-Id": client_id, "X-YP-Client-Id": client_id, "clientId": client_id,
        "source-type": "woapi", "X-YP-Open-Version": "v1.0", "requestTime": str(stamp),
        "Accesstoken": access, "X-YP-Access-Token": access,
    })
    rsp = obj(response.get("RSP"))
    if string(response, "STATUS") != "200" or string(rsp, "RSP_CODE") != "0000":
        raise provider_failure({"message": string(rsp, "RSP_DESC")}, default="联通云盘未确认登录，请检查访问令牌。")
    data = rsp.get("DATA")
    if isinstance(data, str):
        try:
            data = json.loads(aes(base64.b64decode(data, validate=True), key, iv=iv, decrypt=True))
        except ValueError:
            raise CloudError("联通云盘账号响应格式异常，请重新登录。") from None
    return _account_name(obj(data), "userName", identity=("userId",), fallback="联通云盘用户")


async def _app_token_account(client: httpx.AsyncClient, platform: str, credential: str) -> str:
    """用蓝奏优享或小飞机网盘的账号映射接口检测登录状态。"""
    is_feiji = platform == "feijipan"
    key = b"dingHao-disk-app" if is_feiji else b"lanZouY-disk-app"
    site = "feijipan.com" if is_feiji else "ilanzou.com"
    domain = ("api." if is_feiji else "apis.") + site
    scope = "app" if is_feiji else "proved"
    pair = _pairs(credential)
    token = pair.get("apptoken") or re.sub(r"^(?:appToken:\s*|Bearer\s+)", "", credential, flags=re.I)
    device = pair.get("uuid") or uuid4().hex
    origin = f"https://www.{site}"
    data = await _read(
        client, "GET", f"https://{domain}/{scope}/user/account/map",
        params={
            "uuid": device, "devCode": device, "devType": 6, "devModel": "chrome",
            "devVersion": 131 if is_feiji else 125, "appVersion": "",
            "timestamp": aes(str(time_ns() // 1_000_000).encode(), key).hex(), "appToken": token, "extra": 2,
        }, headers={"Origin": origin, "Referer": origin + "/", "Accept-Language": "zh-CN"},
    )
    if integer(data.get("code")) != 200:
        raise provider_failure(data, default="网盘未确认登录，请检查网页 Token 和设备标识。")
    account = obj(obj(data.get("data")).get("map")) or obj(data.get("map"))
    return _account_name(account, "userName", "nickName", "nickname", "account",
                         identity=("userId",), fallback=PLATFORMS[platform].label + "用户")


def _decode_object(value: object) -> JsonObject:
    """读取微云接口内嵌的 JSON 对象。"""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return obj(value)


async def _weiyun_account(client: httpx.AsyncClient, credential: str) -> str:
    """以网页登录 Cookie 查询腾讯微云的账号信息。"""
    cookies = _pairs(credential)
    if cookies.get("weiyun_qq_openid") or cookies.get("weiyun_wx_openid"):
        info = {"token_type": 3, "login_key_type": 1540, "qq_openid": cookies.get("weiyun_qq_openid", ""),
                "openid": cookies.get("weiyun_wx_openid", "")}
    elif cookies.get("openid") and cookies.get("access_token"):
        info = {"token_type": 1, "login_key_type": 192, "openid": cookies["openid"],
                "open_appid": cookies.get("wy_appid", ""), "access_token": cookies["access_token"],
                "login_key_value": cookies["access_token"]}
    else:
        info = {"token_type": 0, "login_key_type": 27, "login_key_value": cookies.get("p_skey", ""), "openid": ""}
    origin = "https://www.weiyun.com"
    data = await _read(
        client, "POST", origin + "/webapp/json/weiyunQdiskClient/DiskUserInfoGet",
        headers={"Origin": origin, "Referer": origin + "/disk", **cookie_headers(credential)},
        params={"g_tk": cookies.get("wyctoken", ""), "cmd": 2201},
        body={
            "req_header": json.dumps({
                "seq": int(time()), "cmd": 2201, "wx_openid": info["openid"], "qq_openid": info.get("qq_openid"),
                "user_flag": info["token_type"], "type": 1, "appid": 30013, "version": 3,
                "major_version": 3, "minor_version": 3, "fix_version": 3,
            }),
            "req_body": json.dumps({"ReqMsg_body": {
                "ext_req_head": {"token_info": info, "language_info": {"language_type": 2052}},
                ".weiyun.DiskUserInfoGetMsgReq_body": {
                    "is_get_upload_flow_flag": False, "is_get_high_speed_flow_info": False, "is_get_weiyun_flag": False,
                    "is_get_space_clean_info": False, "is_get_user_reward_info": False,
                },
            }}),
        },
    )
    envelope = _decode_object(data.get("data") or data.get("result"))
    body = _decode_object(envelope.get("rsp_body"))
    result = _decode_object(body.get("RspMsg_body"))
    info = _decode_object(result.get(".weiyun.DiskUserInfoGetMsgRsp_body") or
                          result.get("weiyun.DiskUserInfoGetMsgRsp_body")) or result
    if integer(data.get("ret")) != 0 or not info:
        raise provider_failure(data, default="微云未返回有效账号信息，请检查登录 Cookie。")
    return _account_name(info, "nick_name", identity=("uin",), fallback="微云用户")


async def verify_account(client: httpx.AsyncClient, platform: str, credential: str) -> str:
    """访问各网盘的轻量用户资料或账号空间接口。"""
    credential = clean_credential(credential)
    fallback = PLATFORMS[platform].label + "用户"
    if platform in {"quark", "uc"}:
        data = await QuarkUcDriver(client, credential, platform=platform).account()
        if integer(data.get("total_capacity")) and not string(data, "nickname", "username"):
            return fallback
        return _account_name(data, "nickname", "username", identity=("uid", "user_id"), fallback=fallback)
    if platform == "baidu":
        data = BaiduDriver.checked(await client.get(
            "https://pan.baidu.com/rest/2.0/xpan/nas", params={"method": "uinfo"},
            headers={"User-Agent": WEB_UA, "Referer": "https://pan.baidu.com/disk/main", **cookie_headers(credential)},
            follow_redirects=False,
        ))
        return _account_name(data, "netdisk_name", "baidu_name", identity=("uk",), fallback=fallback)
    if platform == "aliyun":
        return _account_name(await AliyunDriver(client, credential).account(), "nick_name", "name",
                             identity=("user_id",), fallback=fallback)
    if platform == "pan123":
        return _account_name(await Pan123Driver(client, credential).account(), "Nickname", "nickname",
                             identity=("UID", "Uid", "uid", "UserId"), fallback=fallback)
    if platform == "tianyi":
        data = await TianyiDriver(client, credential).account()
        return _account_name(obj(data.get("userInfo")) or obj(data.get("data")) or data,
                             "nickname", "nickName", identity=("userId", "loginName", "loginUser"), fallback=fallback)
    if platform == "lanzou":
        return string(await LanzouDriver(client, credential).account(), "nickname")
    if platform == "github":
        return _account_name(await GitHubDriver(client, credential).account(), "login", "name",
                             identity=("id",), fallback=fallback)
    if platform == "c139":
        return await _mobile_account(client, credential)
    if platform == "wopan":
        return await _unicom_account(client, credential)
    if platform in {"feijipan", "ilanzou"}:
        return await _app_token_account(client, platform, credential)
    if platform == "weiyun":
        return await _weiyun_account(client, credential)
    if platform == "pan115":
        data = await _read(client, "GET", "https://my.115.com/", params={"ct": "ajax", "ac": "nav"},
                           headers=cookie_headers(credential))
        if not flag(data.get("state")):
            raise provider_failure(data, default="115 网盘 Cookie 未通过验证，请重新网页登录。")
        return _account_name(obj(data.get("data")), "user_name", "nick_name",
                             identity=("user_id", "uid"), fallback=fallback)
    if platform == "ctfile":
        data = await _read(
            client, "POST", "https://rest.ctfile.com/v1/user/info/profile",
            headers={"Referer": "https://www.ctfile.com/"}, body={"session": credential},
        )
        if integer(data.get("code")) != 200:
            raise provider_failure(data, default="城通网盘未确认登录，请检查 session 凭证。")
        account = obj(data.get("data"))
        return _account_name(account, "nickname", "name", "username", "email",
                             identity=("uid", "userid", "user_id"), fallback=fallback)
    if platform == "xunlei":
        data = await _read(
            client, "GET", "https://api-pan.xunlei.com/drive/v1/about",
            headers={"Referer": "https://pan.xunlei.com/", "Origin": "https://pan.xunlei.com",
                     **bearer_headers(credential)},
        )
        if (integer(obj(data.get("quota")).get("limit")) or 0) <= 0:
            raise provider_failure(data, default="迅雷未返回有效账号空间，请检查网盘访问令牌。")
        return fallback
    endpoint = (
        "https://user.mypikpak.com/v1/user/me" if platform == "pikpak"
        else "https://account.guangyapan.com/v1/user/me"
    )
    data = await _read(client, "GET", endpoint, headers=bearer_headers(credential))
    return _account_name(obj(data.get("data")) or data, "name", "nickname", "nick_name",
                         identity=("sub", "user_id", "userId"), fallback=fallback)
