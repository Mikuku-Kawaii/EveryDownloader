"""夸克、UC、百度、阿里、123 和天翼的原生分享驱动。"""

import base64
import binascii
import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from secrets import randbelow
from time import time, time_ns
from urllib.parse import parse_qs, quote, unquote, urlsplit
from zlib import crc32

import httpx

from app.core.models import CloudBreadcrumb, CloudFileEntry, CloudResolveResponse, ExtractedCloudLink
from app.providers.cloud.link_parser import http_url
from app.providers.cloud.transport import (
    VERIFICATION_MESSAGE, WEB_UA, CloudError, CloudListing, JsonObject, bearer_headers, challenge, check_http,
    cookie_headers, download_result, file_entry, flag, integer, json_object, obj, provider_failure, rows, string,
)


def _append_page(items: dict[str, CloudFileEntry], page: list[CloudFileEntry]) -> None:
    """合并分页，及时报告上游不断返回同一页的情形。"""
    count = len(items)
    items.update((item.id, item) for item in page)
    if page and len(items) == count:
        raise CloudError("上游返回了重复的目录分页，请刷新后重试。")


def _cookie_for(url: str, credential: str, *domains: str) -> dict[str, str]:
    """仅向指定网盘的 HTTPS 下载域返回该网盘的 Cookie。"""
    address = http_url(url)
    if address is None:
        return {}
    parts = urlsplit(address)
    host = parts.hostname or ""
    if parts.scheme == "https" and parts.port in (None, 443) and any(
        host == domain or host.endswith("." + domain) for domain in domains
    ):
        return cookie_headers(credential)
    return {}


class QuarkUcDriver:
    """处理夸克和 UC 共用的分享令牌及文件下载协议。"""

    def __init__(self, client: httpx.AsyncClient, credential: str, *, platform: str) -> None:
        """根据平台选择固定 API 域和桌面客户端参数。"""
        self.client = client
        self.credential = credential
        self.quark = platform == "quark"
        self.host = "https://drive-pc.quark.cn" if self.quark else "https://pc-api.uc.cn"
        self.origin = "https://pan.quark.cn" if self.quark else "https://drive.uc.cn"
        self.product = "ucpro" if self.quark else "UCBrowser"
        self.version = "6.9.7.761" if self.quark else "1.8.8"
        self.ua = WEB_UA + (
            f" QuarkPC/{self.version} QuarkCloudDrivePC/{self.version} quark-cloud-drive/2.5.40"
            if self.quark else f" uc-cloud-drive/{self.version}"
        )

    async def _call(
        self, path: str, *, params: JsonObject | None = None, body: JsonObject | None = None,
        transfer: bool = False,
    ) -> JsonObject:
        """发送平台请求并提取文件列表、令牌或下载数据。"""
        origin = "https://fast.uc.cn" if transfer else self.origin
        response = await self.client.request(
            "GET" if body is None else "POST", f"{self.host}/1/clouddrive/{path}",
            params={"pr": self.product, "fr": "pc", **(params or {})}, json=body,
            headers={"User-Agent": self.ua, "Origin": origin, "Referer": origin + "/", **cookie_headers(self.credential)},
            follow_redirects=False,
        )
        value = json_object(response)
        code = integer(value.get("code"))
        if code in {14001, 41020}:
            raise CloudError("分享下载凭证已失效，请刷新目录后重试。", status=code)
        if code in {23018, 31001}:
            raise CloudError(
                "当前分享限制直链下载，请检查网盘账号或在官方网盘中下载。", requires_account=not self.credential,
            )
        check_http(response)
        if value.get("success") is False or code not in (None, 0) or (
            integer(value.get("status")) not in (None, 200) or code is None and "status" not in value
        ):
            raise provider_failure(value, default="网盘请求失败，请检查分享状态和提取码。")
        data = value.get("data")
        return {"list": data} if isinstance(data, list) else obj(data)

    async def _open(self, link: ExtractedCloudLink) -> JsonObject:
        """用分享编号和提取码取得新的分享令牌。"""
        data = await self._call("share/sharepage/token", body={
            "pwd_id": link.share_id, "passcode": link.passcode or "",
            "support_visit_limit_private_share" if self.quark else "share_for_transfer": True,
        })
        if not string(data, "stoken"):
            raise CloudError("网盘未返回分享凭证，请检查分享链接和提取码。")
        return data

    async def parse(self, link: ExtractedCloudLink, folder_id: str) -> CloudListing:
        """通过分享令牌获取完整的一层目录。"""
        token = await self._open(link)
        root = string(token, "first_fid") or "0"
        folder = folder_id or root
        stoken = string(token, "stoken")
        page_size = 100 if self.quark else 50
        items: dict[str, CloudFileEntry] = {}
        title = string(token, "title", "share_title")
        folder_name = ""
        for page in range(1, 101):
            data = await self._call(
                "share/sharepage/detail" if self.quark else "transfer_share/detail",
                params={
                    "pwd_id": link.share_id, "stoken": stoken, "pdir_fid": folder, "_page": page,
                    "_size": page_size, "_fetch_total": 1,
                    **({"ver": 2, "fetch_share_full_path": 1, "_sort": "file_type:asc,file_name:asc"} if self.quark else {
                        "entry": "ft", "fetch_file_list": 1, "passcode": "", "_fetch_task": 1, "_fetch_share": 1,
                    }),
                },
                transfer=not self.quark,
            )
            detail = obj(data.get("detail_info"))
            title = title or string(obj(data.get("share")) or detail, "title", "share_name") or string(data, "title")
            folder_name = folder_name or string(obj(data.get("pdir")), "file_name", "name")
            batch = rows(data.get("list", detail.get("list")))
            _append_page(items, [
                file_entry(
                    string(row, "fid"), string(row, "file_name", "fname"),
                    flag(row.get("dir", row.get("isdir"))) or row.get("file_type") in (0, "0", "folder"),
                    row.get("size", row.get("fsize")), row.get("updated_at", row.get("modify_time")),
                    extra={
                        "stoken": stoken, "fid_token": string(row, "share_fid_token", "fid_token"),
                        "parent_id": folder, "pwd_id": link.share_id,
                    },
                ) for row in batch
            ])
            if len(batch) < page_size:
                return CloudListing(title or f"{link.platform_label}分享", root, folder, list(items.values()),
                                    folder_name=folder_name)
        raise CloudError("目录页数过多，请在浏览器中打开分享。")

    async def _download(self, link: ExtractedCloudLink, item: CloudFileEntry) -> CloudResolveResponse:
        """用分享令牌和文件令牌请求原文件的直链。"""
        stoken, fid_token = string(item.extra, "stoken"), string(item.extra, "fid_token", "share_fid_token")
        if not stoken or not fid_token:
            raise CloudError("文件下载凭证缺失，请刷新目录后重试。", status=14001)
        data = await self._call("file/download", params={"sys": "win32", "ve": self.version}, body={
            "fids": [item.id], "fids_token": [fid_token], "pwd_id": link.share_id, "stoken": stoken,
            **({"speedup_session": "", "token": ""} if self.quark else {}),
        })
        choices = rows(data["list"]) if "list" in data else [data]
        match = next((row for row in choices if string(row, "fid") == item.id), {})
        if not match and len(choices) == 1 and not string(choices[0], "fid"):
            match = choices[0]
        url = string(match, "download_url", "url")
        if not url:
            raise CloudError("上游未返回该文件的下载链接，请检查网盘账号及分享权限。")
        return download_result(item, url, {
            "Referer": self.origin + "/", "User-Agent": self.ua,
            **_cookie_for(url, self.credential, "quark.cn" if self.quark else "uc.cn"),
        }, filename=string(match, "file_name"), size=match.get("size"))

    async def resolve(self, link: ExtractedCloudLink, item: CloudFileEntry) -> CloudResolveResponse:
        """取直链，分享令牌过期时刷新一次该文件的目录。"""
        try:
            return await self._download(link, item)
        except CloudError as error:
            if error.status not in {14001, 41020}:
                raise
        page = await self.parse(link, string(item.extra, "parent_id"))
        current = next((entry for entry in page.items if entry.id == item.id and not entry.is_dir), None)
        if current is None or item.size_bytes is not None and current.size_bytes != item.size_bytes:
            raise CloudError("原文件已不在分享目录中或发生变化，请重新选择文件。")
        return await self._download(link, current)

    async def account(self) -> JsonObject:
        """读取登录账号的昵称和会员信息。"""
        return await self._call("member", params={"fetch_subscribe": "true", "_ch": "home"})


class BaiduDriver:
    """使用百度网盘的分享验证、文件列表及下载接口。"""

    origin = "https://pan.baidu.com"

    def __init__(self, client: httpx.AsyncClient, credential: str) -> None:
        """保存本次操作选中的账号凭证。"""
        self.client = client
        self.credential = credential

    def _headers(self, link: ExtractedCloudLink, sekey: str = "") -> dict[str, str]:
        """合并选中账号的 Cookie 与本分享的访问凭证。"""
        cookies = cookie_headers(self.credential).get("Cookie", "").split(";")
        cookies = [cookie.strip() for cookie in cookies if cookie.strip() and
                   cookie.strip().partition("=")[0].lower() != "bdclnd"]
        if sekey:
            cookies.append("BDCLND=" + quote(sekey, safe=""))
        return {
            "Referer": f"{self.origin}/s/1{link.share_id}", "User-Agent": WEB_UA,
            **({"Cookie": "; ".join(cookies)} if cookies else {}),
        }

    @staticmethod
    def checked(response: httpx.Response, *, needs_code: bool = False) -> JsonObject:
        """区分百度的提取码、账号与验证码错误。"""
        value = json_object(response)
        check_http(response)
        code = integer(value.get("errno", value.get("error_code")))
        if code in {-20, -62}:
            raise CloudError(VERIFICATION_MESSAGE)
        if code == -12 or needs_code and code in {2, -9}:
            raise CloudError("百度分享需要正确的提取码，请核对后重试。")
        if code in {-9, 31066}:
            raise CloudError("百度分享或文件已失效，请检查分享链接。")
        if code != 0:
            raise provider_failure(
                value, default="百度网盘请求失败，请确认分享链接与文件状态。", requires_account=code == -6,
            )
        return value

    async def _verify(self, link: ExtractedCloudLink) -> str:
        """验证用户提供的提取码并取得分享会话凭证。"""
        if not link.passcode:
            return ""
        response = await self.client.post(
            self.origin + "/share/verify", params={"surl": link.share_id},
            data={"pwd": link.passcode, "vcode": "", "vcode_str": ""},
            headers=self._headers(link), follow_redirects=False,
        )
        key = unquote(string(self.checked(response, needs_code=True), "randsk", "sekey"))
        if not key:
            raise CloudError("百度未返回分享凭证，请检查提取码。")
        return key

    async def _list(self, link: ExtractedCloudLink, folder: str, key: str, page: int) -> JsonObject:
        """读取百度分享一页目录及分享编号。"""
        value = self.checked(await self.client.get(
            self.origin + "/rest/2.0/xpan/share",
            params={
                "method": "list", "shorturl": link.share_id, "page": page, "num": 100, "dir": folder,
                "root": int(folder == "/"), **({"sekey": key} if key else {}),
            }, headers=self._headers(link, key), follow_redirects=False,
        ), needs_code=not key)
        return {**value, **obj(value.get("data"))}

    async def parse(self, link: ExtractedCloudLink, folder_id: str) -> CloudListing:
        """浏览百度目录，并按完整目录路径生成面包屑。"""
        folder = folder_id or "/"
        if not folder.startswith("/") or "\\" in folder or ".." in folder.split("/"):
            raise CloudError("百度分享目录无效，请重新打开分享。")
        key = await self._verify(link)
        root = await self._list(link, "/", key, 1)
        title = string(root, "title", "share_title") or "百度网盘分享"
        meta = {
            "uk": string(root, "uk", "share_uk"), "shareid": string(root, "share_id", "shareid"),
            "sign": string(root, "sign"), "timestamp": string(root, "timestamp"),
        }
        items: dict[str, CloudFileEntry] = {}
        for page in range(1, 101):
            data = root if folder == "/" and page == 1 else await self._list(link, folder, key, page)
            batch = rows(data.get("list"))
            entries = []
            for row in batch:
                is_dir = flag(row.get("isdir", row.get("is_dir")))
                entry = file_entry(
                    string(row, "path") if is_dir else string(row, "fs_id", "fsid"),
                    string(row, "server_filename", "filename", "name"), is_dir, row.get("size"),
                    row.get("server_mtime", row.get("local_mtime")),
                    extra={**meta, "parent_id": folder},
                )
                entries.append(entry)
            _append_page(items, entries)
            if not batch or not flag(data.get("has_more", len(batch) == 100)):
                crumbs = [CloudBreadcrumb(id="/", name=title)]
                for name in folder.strip("/").split("/") if folder != "/" else []:
                    crumbs.append(CloudBreadcrumb(id=crumbs[-1].id.rstrip("/") + "/" + name, name=name))
                return CloudListing(title, "/", folder, list(items.values()), crumbs)
        raise CloudError("百度目录页数过多，请分目录打开。")

    async def _share_page(self, link: ExtractedCloudLink, key: str) -> JsonObject:
        """读取百度分享网页公开的下载签名和分享元数据。"""
        response = await self.client.get(
            f"{self.origin}/s/1{link.share_id}", headers=self._headers(link, key), follow_redirects=False,
        )
        check_http(response)
        page = response.text
        if re.search(r"<title>[^<]*(?:验证码|安全验证|人机验证)", page, re.I):
            raise CloudError(VERIFICATION_MESSAGE)
        result = {}
        for field in ("sign", "timestamp", "bdstoken", "shareid", "uk"):
            match = re.search(
                rf"""(?:["']{field}["']\s*:|\b(?:yunData|FileUtils)\.(?:share_)?{field}\s*=)\s*"""
                r"""(?:"([^"]+)"|'([^']+)'|([0-9]+))""", page, re.I,
            )
            if match:
                result[field] = next(value for value in match.groups() if value is not None)
        return result

    async def _signature(self, link: ExtractedCloudLink, key: str) -> JsonObject:
        """通过百度网页的配置接口获取短期下载签名。"""
        try:
            response = await self.client.get(
                self.origin + "/share/tplconfig",
                params={"surl": link.share_id, "fields": "sign,timestamp", "channel": "chunlei",
                        "web": 1, "app_id": 250528, "clienttype": 0},
                headers=self._headers(link, key), follow_redirects=False,
            )
            value = self.checked(response)
            return obj(value.get("data")) or value
        except CloudError as error:
            if error.status not in {404, 405}:
                raise
            return await self._share_page(link, key)

    async def resolve(self, link: ExtractedCloudLink, item: CloudFileEntry) -> CloudResolveResponse:
        """用分享文件编号和网页签名实时获取原文件地址。"""
        if not re.fullmatch(r"[0-9]+", item.id):
            raise CloudError("百度分享文件编号无效，请重新解析。")
        key = await self._verify(link)
        meta = {**item.extra, **await self._signature(link, key)}
        if not all(string(meta, field) for field in ("uk", "shareid")):
            root = await self._list(link, "/", key, 1)
            meta = {**meta, "uk": string(root, "uk", "share_uk"), "shareid": string(root, "share_id", "shareid")}
        if not all(string(meta, field) for field in ("sign", "timestamp", "uk", "shareid")):
            raise CloudError(
                "百度网盘未提供下载签名，请登录网盘账号或在官方分享页确认下载权限。",
                requires_account=not self.credential,
            )
        form = {
            "encrypt": 0, "product": "share", "uk": string(meta, "uk"), "primaryid": string(meta, "shareid"),
            "fid_list": json.dumps([int(item.id)]),
            **({"extra": json.dumps({"sekey": key})} if key else {}),
        }
        data = self.checked(await self.client.post(
            self.origin + "/api/sharedownload",
            params={
                "sign": string(meta, "sign"), "timestamp": string(meta, "timestamp"),
                "bdstoken": string(meta, "bdstoken"), "channel": "chunlei",
                "web": 1, "app_id": 250528, "clienttype": 0,
            }, data=form, headers=self._headers(link, key), follow_redirects=False,
        ))
        files = rows(data["list"]) if "list" in data else [data]
        row = next((entry for entry in files if string(entry, "fs_id", "fsid") == item.id), {})
        if not row and len(files) == 1 and not string(files[0], "fs_id", "fsid"):
            row = files[0]
        url = string(row, "dlink", "download_url")
        headers = self._headers(link, key)
        cookie = headers.pop("Cookie", "")
        return download_result(item, url, {**headers, **_cookie_for(url, cookie, "baidu.com", "baidupcs.com")},
                               size=row.get("size"))


class AliyunDriver:
    """处理阿里云盘匿名目录和账号授权下的分享直链。"""

    api = "https://api.aliyundrive.com"
    origin = "https://www.alipan.com"
    download_headers = {"Referer": "https://www.aliyundrive.com/", "User-Agent": WEB_UA}

    def __init__(self, client: httpx.AsyncClient, credential: str) -> None:
        """保存访问令牌，匿名浏览时使用独立的分享凭证。"""
        self.client = client
        self.credential = credential

    async def _post(
        self, path: str, body: JsonObject, *, share_token: str = "", authenticated: bool = False,
    ) -> JsonObject:
        """向固定的阿里云盘 API 发送请求。"""
        response = await self.client.post(
            path if path.startswith("https://") else self.api + path, json=body,
            headers={
                "Referer": self.origin + "/", "Origin": self.origin, "User-Agent": WEB_UA,
                "X-Canary": "client=web,app=adrive,version=v6.8.12",
                **({"X-Share-Token": share_token} if share_token else {}),
                **(bearer_headers(self.credential) if authenticated else {}),
            }, follow_redirects=False,
        )
        result = json_object(response)
        if string(result, "code") not in {"", "0", "200"} or result.get("success") is False:
            raise provider_failure(result, default="阿里云盘请求失败，请检查分享状态或账号权限。")
        check_http(response)
        return result

    @staticmethod
    def _fast_transfer(link: ExtractedCloudLink) -> bool:
        """识别需要整包转存的阿里快传。"""
        parts = urlsplit(link.url)
        return parts.path.startswith("/t/") or parts.fragment.startswith("/t/")

    async def _token(self, link: ExtractedCloudLink) -> str:
        """获取可用于目录和下载接口的分享令牌。"""
        data = await self._post("/v2/share_link/get_share_token", {
            "share_id": link.share_id, "share_pwd": link.passcode or "",
        })
        token = string(data, "share_token")
        if not token:
            raise CloudError("阿里云盘未返回分享凭证，请核对提取码。")
        return token

    async def parse(self, link: ExtractedCloudLink, folder_id: str) -> CloudListing:
        """浏览阿里分享根目录、链接内指定的目录或子目录。"""
        if self._fast_transfer(link):
            raise CloudError("阿里快传需要在官方网盘转存整包，请打开原分享链接。")
        share = await self._post("/adrive/v3/share_link/get_share_by_anonymous", {"share_id": link.share_id})
        token = await self._token(link)
        tail = re.search(r"/folder/([A-Za-z0-9_-]+)(?=[/?#]|$)", urlsplit(link.url).path)
        folder = folder_id or (tail[1] if tail else "root")
        items: dict[str, CloudFileEntry] = {}
        marker = ""
        seen_markers: set[str] = set()
        for _ in range(100):
            data = await self._post("/adrive/v2/file/list_by_share", {
                "share_id": link.share_id, "parent_file_id": folder, "limit": 200, "marker": marker, "fields": "*",
                "order_by": "name", "order_direction": "ASC",
            }, share_token=token)
            _append_page(items, [
                file_entry(
                    string(row, "file_id"), string(row, "name", "file_name"), row.get("type") == "folder",
                    row.get("size"), row.get("updated_at", row.get("created_at")),
                    download_url=string(row, "download_url"), headers=self.download_headers,
                ) for row in rows(data.get("items"))
            ])
            marker = string(data, "next_marker")
            if not marker:
                return CloudListing(string(share, "share_name") or "阿里云盘分享", "root", folder, list(items.values()))
            if marker in seen_markers:
                raise CloudError("阿里云盘返回了重复分页，请刷新目录后重试。")
            seen_markers.add(marker)
        raise CloudError("阿里云盘目录页数过多，请分目录打开。")

    async def resolve(self, link: ExtractedCloudLink, item: CloudFileEntry) -> CloudResolveResponse:
        """用选择的账号和分享令牌实时请求原始下载地址。"""
        if self._fast_transfer(link):
            raise CloudError("阿里快传需要先在官方网盘转存整包。")
        if not self.credential:
            raise CloudError("阿里云盘下载需要有效的访问令牌，请先配置账号。", requires_account=True)
        token = await self._token(link)
        result = await self._post("/v2/file/get_share_link_download_url", {
            "share_id": link.share_id, "file_id": item.id, "expire_sec": 900,
        }, share_token=token, authenticated=True)
        return download_result(item, string(result, "download_url", "url"), self.download_headers,
                               size=result.get("size"))

    async def account(self) -> JsonObject:
        """从阿里云盘账号接口读取当前访问令牌对应的用户。"""
        return await self._post("https://user.aliyundrive.com/v2/user/get", {}, authenticated=True)


class Pan123Driver:
    """访问 123 云盘分享目录、下载和账号接口。"""

    api = "https://yun.123pan.cn"
    download_headers = {"Referer": api + "/", "User-Agent": WEB_UA}

    def __init__(self, client: httpx.AsyncClient, credential: str) -> None:
        """保留本次操作使用的访问令牌。"""
        self.client = client
        self.credential = credential
        self.login_uuid = sha256(credential.encode()).hexdigest()[:32]

    @staticmethod
    def _sign(path: str) -> tuple[str, str]:
        """生成 123 云盘网页接口的请求校验字段。"""
        seconds, nonce = int(time()), randbelow(10_000_000)
        minute = datetime.fromtimestamp(seconds + 57600, UTC).strftime("%Y%m%d%H%M")
        table = "adefghlmyijnopkqrstubcvwsz"
        key = format(crc32("".join(table[int(digit)] for digit in minute).encode()), "x")
        checksum = format(crc32(f"{seconds}|{nonce}|{path}|web|3|{key}".encode()), "x")
        return key, f"{seconds}-{nonce}-{checksum}"

    async def _call(
        self, path: str, *, params: JsonObject | None = None, body: JsonObject | None = None,
        authenticated: bool = False, origin: str = "",
    ) -> JsonObject:
        """读取 123 云盘数据，按需要附上账号令牌和网页请求头。"""
        headers = self.download_headers
        if authenticated:
            key, signature = self._sign(path)
            headers = {
                **headers, **bearer_headers(self.credential), "platform": "web", "app-version": "3",
                "loginuuid": self.login_uuid, "auth-key": key, "auth-value": signature,
            }
        response = await self.client.request(
            "GET" if body is None else "POST", (origin or self.api) + path,
            params=params, json=body, headers=headers, follow_redirects=False,
        )
        result = json_object(response)
        check_http(response)
        code = integer(result.get("code"))
        if code in {429, 100011}:
            raise CloudError("123 云盘请求频繁，请稍后重试。", status=429)
        if code not in (0, 200):
            raise provider_failure(result, default="123 云盘请求失败，请检查分享状态。",
                                   requires_account=code in {401, 20101})
        data = obj(result.get("data"))
        if flag(data.get("Expired", data.get("expired"))):
            raise CloudError("123 云盘分享已失效。")
        return data

    async def parse(self, link: ExtractedCloudLink, folder_id: str) -> CloudListing:
        """按父文件夹编号遍历 123 云盘的所有分页。"""
        folder = folder_id or "0"
        title = ""
        items: dict[str, CloudFileEntry] = {}
        for page in range(1, 101):
            data = await self._call("/b/api/share/get", params={
                "limit": 100, "next": 0, "orderBy": "file_name", "orderDirection": "asc",
                "shareKey": link.share_id, "ParentFileId": folder, "Page": page,
                **({"SharePwd": link.passcode} if link.passcode else {}),
            })
            if flag(data.get("HasPwd")) and not link.passcode:
                raise CloudError("123 云盘分享需要提取码，请填写后重新解析。")
            title = title or string(data, "ShareName", "ShareTitle", "shareName", "title")
            value = data.get("InfoList", data.get("infoList"))
            batch = rows(value.get("list") if isinstance(value, dict) else value)
            _append_page(items, [
                file_entry(
                    string(row, "FileId", "fileId"), string(row, "FileName", "fileName"),
                    integer(row.get("Type", row.get("type"))) == 1,
                    row.get("Size", row.get("size")), row.get("UpdateAt", row.get("CreateAt", row.get("updated_at"))),
                    extra={"etag": string(row, "Etag", "etag"), "s3key_flag": string(row, "S3KeyFlag", "s3keyFlag")},
                ) for row in batch
            ])
            count = integer(data.get("Total", data.get("total")))
            if not batch or count is not None and len(items) >= count or len(batch) < 100:
                return CloudListing(title or "123 云盘分享", "0", folder, list(items.values()))
        raise CloudError("123 云盘目录页数过多，请分目录打开。")

    async def resolve(self, link: ExtractedCloudLink, item: CloudFileEntry) -> CloudResolveResponse:
        """获取 123 云盘分享下载地址，并展开服务端返回的 URL 包装。"""
        file_id = integer(item.id)
        if file_id is None or file_id <= 0:
            raise CloudError("123 云盘文件编号无效，请刷新目录后重试。")
        body = {
            "FileID": file_id, "ShareKey": link.share_id, "Size": item.size_bytes or 0,
            "Etag": string(item.extra, "etag", "Etag"), "S3keyFlag": string(item.extra, "s3key_flag", "S3KeyFlag"),
            **({"SharePwd": link.passcode} if link.passcode else {}),
        }
        try:
            data = await self._call("/b/api/share/download/info", body=body, authenticated=bool(self.credential))
        except CloudError as error:
            if error.status not in {404, 405}:
                raise
            path = "/a/api/share/download/info"
            key, value = self._sign(path)
            data = await self._call(path, params={key: value}, body=body, authenticated=bool(self.credential),
                                    origin="https://www.123pan.com")
        url = string(data, "DownloadUrl", "DownloadURL", "downloadUrl", "download_url")
        if (address := http_url(url)) is not None:
            parts = urlsplit(address)
            wrapped = parse_qs(parts.query).get("params", [""])[0]
            if wrapped:
                try:
                    url = base64.urlsafe_b64decode(wrapped + "=" * (-len(wrapped) % 4)).decode()
                except (binascii.Error, UnicodeDecodeError, ValueError):
                    raise CloudError("123 云盘返回的下载地址无法解析，请重新获取。") from None
            elif "download-v2" in parts.path:
                raise CloudError("123 云盘返回的下载地址缺少跳转参数，请重新获取。")
        return download_result(item, url, self.download_headers)

    async def account(self) -> JsonObject:
        """获取 123 云盘当前账号资料。"""
        return await self._call("/b/api/user/info", authenticated=True)


class TianyiDriver:
    """处理天翼云盘公开分享、访问码、分页和下载。"""

    origin = "https://cloud.189.cn"
    _LOGIN_CODES = {
        "InvalidSessionKey", "CommonInvalidSessionKey", "SafeAccessLoginTimeout", "InvalidAccessToken",
        "AccessTokenHasExpired", "AccessTokenHasExired", "UserNotLogin",
    }
    _VERIFY_CODES = {"ShareAccessCodeFaildCountOver", "InvalidVerifyCode", "InvalidDeviceStatus"}

    def __init__(self, client: httpx.AsyncClient, credential: str) -> None:
        """保留本次操作使用的天翼网页 Cookie。"""
        self.client = client
        self.credential = credential

    async def _call(self, path: str, params: JsonObject | None = None, share_cookie: str = "") -> JsonObject:
        """调用天翼网页 API，识别会话过期、验证码和访问码反馈。"""
        cookies = "; ".join(filter(None, (cookie_headers(self.credential).get("Cookie", ""), share_cookie)))
        response = await self.client.get(
            f"{self.origin}/api/{path}.action", params={**(params or {}), "noCache": time_ns() // 1000},
            headers={
                "Accept": "application/json;charset=UTF-8", "Sign-Type": "1", "User-Agent": WEB_UA,
                "Referer": self.origin + "/web/", "Origin": self.origin, **cookie_headers(cookies),
            }, follow_redirects=False,
        )
        value = json_object(response)
        check_http(response)
        codes = {string(value, field) for field in ("errorCode", "res_code", "code")} - {"", "0", "200", "SUCCESS"}
        if codes & self._VERIFY_CODES:
            raise CloudError(VERIFICATION_MESSAGE)
        if codes or value.get("success") is False:
            raise provider_failure(value, default="天翼云盘请求失败，请检查分享状态和访问权限。",
                                   requires_account=bool(codes & self._LOGIN_CODES))
        return value

    async def _open(self, link: ExtractedCloudLink) -> tuple[JsonObject, str, str]:
        """读取根节点，并在分享需要访问码时完成口令验证。"""
        code = link.passcode or ""
        if code and not re.fullmatch(r"[A-Za-z0-9]{1,12}", code):
            raise CloudError("天翼分享访问码格式无效。")
        info = await self._call("open/share/getShareInfoByCodeV2", {"shareCode": link.share_id})
        if not string(info, "fileId", "id"):
            raise CloudError("天翼云盘未返回分享文件信息，请检查分享链接。")
        share_type = integer(info.get("shareType"))
        needs_code = share_type == 3 or share_type != 1 and flag(info.get("needAccessCode"))
        if needs_code and not code:
            raise CloudError("天翼分享需要访问码，请填写后重新解析。")
        share_id = string(info, "shareId")
        if code or not share_id:
            check = await self._call("open/share/checkAccessCode", {"shareCode": link.share_id, "accessCode": code})
            share_id = string(check, "shareId")
        if not re.fullmatch(r"[0-9]+", share_id):
            raise CloudError("天翼云盘未返回有效分享编号，请检查访问码。")
        return info, share_id, f"share_{share_id}={code}" if code else ""

    async def parse(self, link: ExtractedCloudLink, folder_id: str) -> CloudListing:
        """遍历天翼分享文件夹，兼容单文件分享。"""
        info, share_id, cookie = await self._open(link)
        root = string(info, "fileId", "id")
        title = string(info, "fileName", "name") or "天翼云盘分享"
        folder = folder_id or root
        is_folder = flag(info.get("isFolder"))
        if not is_folder and folder != root:
            raise CloudError("天翼单文件分享没有子目录。")
        items: dict[str, CloudFileEntry] = {}
        for page in range(1, 101):
            result = await self._call("open/share/listShareDir", {
                "pageNum": page, "pageSize": 100, "iconOption": 5, "orderBy": "lastOpTime", "descending": "true",
                "fileId": folder, "isFolder": str(is_folder).lower(), "shareId": share_id,
                "shareMode": string(info, "shareMode") or "1", "accessCode": link.passcode or "",
                **({"shareDirFileId": folder} if is_folder else {}),
            }, cookie)
            data = result.get("fileListAO")
            if not isinstance(data, dict):
                raise CloudError("天翼云盘未返回文件列表，请刷新后重试。")
            batch = [
                file_entry(
                    string(row, "id", "fileId"), string(row, "name", "fileName"), key == "folderList",
                    row.get("size", row.get("fileSize")), row.get("lastOpTime", row.get("createDate")),
                    extra={"shareid": share_id},
                ) for key in ("folderList", "fileList") for row in rows(data.get(key) or [])
            ]
            _append_page(items, batch)
            count = integer(data.get("count"))
            if count is not None and len(items) >= count or len(batch) < 100:
                return CloudListing(title, root, folder, list(items.values()))
        raise CloudError("天翼目录页数过多，请分目录打开。")

    async def resolve(self, link: ExtractedCloudLink, item: CloudFileEntry) -> CloudResolveResponse:
        """针对原分享中的文件编号取得天翼直链。"""
        _, share_id, cookie = await self._open(link)
        data = await self._call(
            "open/file/getFileDownloadUrl", {"fileId": item.id, "dt": 1, "shareId": share_id}, cookie,
        )
        direct = string(data, "fileDownloadUrl", "downloadUrl")
        if direct.startswith("//"):
            direct = "https:" + direct
        return download_result(item, direct, {
            "User-Agent": WEB_UA, "Referer": self.origin + "/web/",
            **_cookie_for(direct, self.credential, "cloud.189.cn"),
        })

    async def account(self) -> JsonObject:
        """获取天翼云盘的登录用户及昵称。"""
        return await self._call("open/user/getUserInfoForPortal")
