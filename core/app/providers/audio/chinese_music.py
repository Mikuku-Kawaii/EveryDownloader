"""网易云音乐与 QQ 音乐的公开曲库、榜单及逐曲权限。"""

import asyncio
import json
import re
from urllib.parse import urljoin, urlsplit

from app.config import sanitize_filename
from app.core.models import AudioSubtype, EngineType, MediaCategory, MediaItem
from app.providers.audio import SourceUnavailable, duration_text, failure_message, item_id
from app.providers.audio.netease_login import netease_request
from app.providers.audio.qqmusic_login import qqmusic_headers
from app.providers.public_catalog import SOURCE_ERRORS, CatalogProvider, audio_matches, page_items
from app.providers.runtime import build_health

_NET = "https://music.163.com/api/"
_QQ_RPC = "https://u.y.qq.com/cgi-bin/musicu.fcg"
_PAGE = 20


async def _json(get, url, params, *, headers=None):
    """读取公开 JSON，识别目录服务返回的业务错误。"""
    kwargs = {"params": params}
    if headers:
        kwargs["headers"] = headers
    response = await get(url, **kwargs)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or data.get("code") not in (0, 200):
        raise SourceUnavailable("音乐平台暂未开放此请求，请检查网络或稍后重试")
    return data


def _media_url(value, domains):
    """规范平台返回的公开 CDN 地址。"""
    parts = urlsplit(value or "")
    host = parts.hostname or ""
    if parts.scheme in ("https", "http") and not parts.username and any(
        host == domain or host.endswith("." + domain) for domain in domains
    ):
        return parts._replace(scheme="https").geturl()
    return None


def _netease_cover_url(raw: object) -> str | None:
    """规范网易云专辑封面为 HTTPS 并限制缩略图尺寸，降低大图加载耗时。"""
    if not isinstance(raw, str):
        return None
    url = _media_url(raw.strip(), ("music.126.net", "music.163.com"))
    if not url:
        return None
    if "?" not in url:
        return f"{url}?param=400y400"
    return url


async def _netease_access_and_covers(get, ids):
    """同时读取逐曲下载权限、公开音频和专辑封面，排除下架曲目与试听片段。"""
    rights, media = await asyncio.gather(
        _json(get, _NET + "v3/song/detail", {"c": json.dumps([{"id": int(key)} for key in ids])}),
        _json(get, _NET + "song/enhance/player/url", {"ids": json.dumps(list(map(int, ids))), "br": 128000}),
    )
    privileges = {str(row["id"]): row for row in rights.get("privileges") or []}
    covers: dict[str, str] = {}
    for song in rights.get("songs") or []:
        if not isinstance(song, dict) or not song.get("id"):
            continue
        album_obj = song.get("al") or song.get("album") or {}
        if isinstance(album_obj, dict) and (pic := _netease_cover_url(album_obj.get("picUrl"))):
            covers[str(song["id"])] = pic
    access = {}
    for row in media.get("data") or []:
        key = str(row.get("id"))
        right = privileges.get(key, {})
        url = _media_url(row.get("url"), ("music.126.net", "music.163.com"))
        if not url or row.get("code") != 200:
            continue
        if row.get("freeTrialInfo") is not None:
            access[key] = ("preview", None, None)
        elif right.get("st") == 0 and (right.get("dl") or 0) > 0 and row.get("type") == "mp3":
            access[key] = ("download", url, "mp3")
    return access, covers


async def _netease_access(get, ids):
    """兼容原有权限查询调用，仅返回逐曲下载权限映射。"""
    access, _ = await _netease_access_and_covers(get, ids)
    return access


async def _account_bitrates(client, ids, cookie):
    """读取本账号获准下载的码率，保留每首曲目的独立权限。"""
    response = await netease_request(client, "v3/song/detail", {"c": json.dumps([{"id": int(key)} for key in ids])}, cookie)
    data = response.json()
    if data.get("code") != 200:
        raise SourceUnavailable("无法确认网易云账号权限，请在设置中验证登录")
    return {str(right["id"]): right["dl"] for right in data.get("privileges") or []
            if right.get("st") == 0 and isinstance(right.get("dl"), int) and right["dl"] > 0}


async def _account_file(client, key, cookie):
    """重新核对权益后只接受官方为本曲签发的完整、可导出的音频文件。"""
    rates = await _account_bitrates(client, [key], cookie)
    if key not in rates:
        raise SourceUnavailable("当前网易云账号没有这首歌的下载权限，请查看歌曲原页")
    response = await netease_request(client, "song/enhance/download/url", {"id": key, "br": rates[key]}, cookie)
    data = response.json()
    row = data.get("data") or {}
    if data.get("code") in (301, 401):
        raise SourceUnavailable("网易云登录已过期，请到设置重新扫码")
    url = _media_url(row.get("url"), ("music.126.net", "music.163.com"))
    ext = str(row.get("type") or "").lower()
    if (data.get("code") != 200 or row.get("code", 200) != 200 or str(row.get("id")) != key or not url
            or ext not in ("mp3", "flac", "m4a", "aac", "wav") or row.get("freeTrialInfo") is not None
            or row.get("drmType") not in (None, 0)):
        raise SourceUnavailable("网易云未为该版本签发可保存的文件，请使用官方客户端下载")
    return url, ext


def _qq_allowed(pay):
    """只接受平台明确允许免费播放且允许下载的版本。"""
    return pay.get("paydownload", pay.get("pay_down")) == 0 and pay.get("payplay", pay.get("pay_play")) == 0


async def _qq_request(get, module, method, param, *, uin="0", headers=None):
    """调用 QQ 音乐的网页接口，分别校验外层和业务回执。"""
    uin_value: int | str = int(uin) if str(uin).isdigit() else 0
    body = {"comm": {"uin": uin_value, "format": "json", "ct": 24, "cv": 0},
            "request": {"module": module, "method": method, "param": param}}
    result = (
        await _json(get, _QQ_RPC, {"data": json.dumps(body, separators=(",", ":"))}, headers=headers)
    ).get("request", {})
    if result.get("code") != 0 or not isinstance(result.get("data"), dict):
        raise SourceUnavailable("QQ 音乐暂未返回可用的歌曲信息")
    return result["data"]


async def _qq_audio(get, mids, *, session=None):
    """为具有下载权限的歌曲获取本次有效的音频地址，接入账号会话时携带合法登录凭据。"""
    if not mids:
        return {}
    headers = None
    uin = "0"
    loginflag = 0
    if session is not None:
        headers, uin = qqmusic_headers(session.get_secret_value())
        loginflag = 1 if uin and uin != "0" else 0
    data = await _qq_request(
        get,
        "vkey.GetVkeyServer",
        "CgiGetVkey",
        {
            "guid": "10000",
            "songmid": mids,
            "songtype": [0] * len(mids),
            "uin": uin or "0",
            "loginflag": loginflag,
            "platform": "20",
        },
        uin=uin,
        headers=headers,
    )
    bases = [_media_url(value, ("qq.com",)) for value in data.get("sip") or []]
    base = next((value for value in bases if value), None)
    access = {}
    for row in data.get("midurlinfo") or []:
        path = row.get("purl")
        if not base or not path or row.get("result") != 0:
            continue
        url = _media_url(urljoin(base, path), ("qq.com",))
        ext = urlsplit(url or "").path.rsplit(".", 1)[-1].lower()
        if url and ext in ("m4a", "mp3", "flac", "ogg"):
            access[row.get("songmid")] = ("download", url, ext)
    return access


async def resolve_music_file(client, provider, music_id, title, session=None):
    """在任务开始或重试时重新确认权限和地址，不持久化签名链接。"""
    key = str(music_id)
    if provider == "netease" and re.fullmatch(r"[1-9]\d{0,17}", key):
        try:
            access = await _netease_access(client.get, [key])
        except SOURCE_ERRORS:
            if not session:
                raise
            access = {}
        if session and access.get(key, (None,))[0] != "download":
            url, ext = await _account_file(client, key, session.get_secret_value())
            access[key] = ("download", url, ext)
    elif provider == "qqmusic" and re.fullmatch(r"[A-Za-z0-9]{1,32}", key):
        detail = await _qq_request(client.get, "music.pf_song_detail_svr", "get_song_detail_yqq", {"song_mid": key})
        track = detail.get("track_info") or {}
        if track.get("mid") == key and _qq_allowed(track.get("pay") or {}):
            access = await _qq_audio(client.get, [key])
        elif session is not None:
            access = await _qq_audio(client.get, [key], session=session)
        else:
            access = {}
    else:
        raise SourceUnavailable("歌曲标识无效，请重新搜索")
    mode, url, ext = access.get(key, ("platform", None, None))
    if mode != "download" or not url:
        raise SourceUnavailable("该版本当前未提供公开下载或账号尚未解锁，请打开歌曲原页查看")
    filename = f"{sanitize_filename(title)[:140]} [{key}].{ext}"
    return {"url": url, "filename": filename}


class ChineseMusicProvider(CatalogProvider):
    supported_categories = [MediaCategory.AUDIO]
    audio_subtypes = (AudioSubtype.ALBUM, AudioSubtype.SINGLE)
    preferred_engine = EngineType.HTTP_TREE

    def __init__(self, name, cache=None):
        """分别注册两个平台的搜索和榜单。"""
        super().__init__(cache)
        self.name = name
        self.display_name = "网易云音乐" if name == "netease" else "QQ 音乐"

    async def search(self, query: str, filters: dict, page: int, settings):
        """筛选可直下视图时排除无登录 0% 可直下的 QQ 音乐，已连接账号时保留账号可下曲目。"""
        if self.name == "qqmusic" and filters.get("direct_only") and not settings._qqmusic_session:
            return [], build_health(
                ok=True, count=0, status="degraded",
                message="QQ 音乐无登录暂不支持直下，已从默认可直下列表排除（登录后或在单源视图可浏览）",
            )
        items, health = await super().search(query, filters, page, settings)
        if health.ok and self.name == "qqmusic" and items and not any(
            getattr(it.metadata, "access_mode", None) in ("download", "account_download") for it in items
        ):
            return items, build_health(
                ok=True, count=len(items), status="degraded",
                message=health.message or "QQ 音乐当前曲目需在官网客户端收听或下载",
            )
        return items, health

    async def fetch(self, reader, query, filters, page):
        """获取当前页曲目，批量查询可操作状态。"""
        get = reader.get
        net = self.name == "netease"
        if net and query:
            data = await _json(get, _NET + "search/get", {"s": query, "type": 1, "limit": _PAGE, "offset": (page - 1) * _PAGE})
            rows = data.get("result", {}).get("songs") or []
        elif net:
            data = await _json(get, _NET + "playlist/detail", {"id": 19723756})
            rows = page_items(data["result"]["tracks"], page, _PAGE)
        elif query:
            data = await _json(get, "https://c.y.qq.com/soso/fcgi-bin/client_search_cp",
                               {"format": "json", "w": query, "n": _PAGE, "p": page})
            rows = data["data"]["song"]["list"]
        else:
            data = await _json(get, "https://c.y.qq.com/v8/fcg-bin/fcg_v8_toplist_cp.fcg", {"format": "json", "topid": 4})
            rows = [entry["data"] for entry in page_items(data["songlist"], page, _PAGE)]
        songs = {str(row["id"] if net else row["songmid"]): row for row in rows if row.get("id" if net else "songmid")}
        if not songs:
            return []
        # 权限服务单独失败时，仍可从检索结果打开准确的歌曲原页。
        netease_covers: dict[str, str] = {}
        try:
            if net:
                access, netease_covers = await _netease_access_and_covers(get, songs)
            else:
                access = await _qq_audio(
                    get, [key for key, row in songs.items() if _qq_allowed(row.get("pay") or {})],
                )
        except SOURCE_ERRORS as exc:
            reader.warnings.append(failure_message(exc))
            access = {}
        if net and reader.settings._netease_session:
            try:
                rates = await _account_bitrates(reader.client, songs, reader.settings._netease_session.get_secret_value())
                for key in rates:
                    if access.get(key, (None,))[0] != "download":
                        access[key] = ("account_download", None, None)
            except SOURCE_ERRORS as exc:
                reader.warnings.append(failure_message(exc))
        elif not net and reader.settings._qqmusic_session:
            missing = [key for key in songs if access.get(key, (None,))[0] != "download"]
            if missing:
                try:
                    acct_access = await _qq_audio(
                        reader.client.get, missing, session=reader.settings._qqmusic_session
                    )
                    for key, (_, _url, ext) in acct_access.items():
                        access[key] = ("account_download", None, ext)
                except SOURCE_ERRORS as exc:
                    reader.warnings.append(failure_message(exc))
        items = []
        for key, row in songs.items():
            title = row.get("name" if net else "songname")
            artists = "、".join(a["name"] for a in row.get("artists" if net else "singer") or [] if a.get("name"))
            album = row.get("album") or {}
            album_name = album.get("name") if net else row.get("albumname")
            mode, _, ext = access.get(key, ("platform", None, None))
            if not title or not audio_matches(filters, " ".join(filter(None, (title, artists, album_name, ext)))):
                continue
            cover = (_netease_cover_url(album.get("picUrl")) or netease_covers.get(key)) if net else None
            if not net and re.fullmatch(r"[A-Za-z0-9]+", row.get("albummid") or ""):
                cover = f"https://y.gtimg.cn/music/photo_new/T002R300x300M000{row['albummid']}.jpg"
            source = f"https://music.163.com/song?id={key}" if net else f"https://y.qq.com/n/ryqq/songDetail/{key}"
            seconds = (row.get("duration") or 0) / 1000 if net else row.get("interval")
            items.append(MediaItem(
                id=item_id(self.name, key), provider=self.name, category=MediaCategory.AUDIO, subtype=AudioSubtype.SINGLE,
                title=title, subtitle=" · ".join(filter(None, (artists, album_name))), cover_url=cover,
                quality_tags=[ext.upper() if ext else "单曲"], preferred_engine=self.preferred_engine,
                metadata={"artist": artists, "duration_text": duration_text(seconds) if seconds else None,
                          "source_url": source, "access_mode": mode},
                download_payload={"music_id": key} if mode in ("download", "account_download") else {},
            ))
        return items
