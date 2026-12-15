"""解析蓝奏云网页公开的分享目录与下载表单。"""

import re
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from app.core.models import CloudFileEntry, CloudResolveResponse, ExtractedCloudLink
from app.providers.cloud.link_parser import extract_links, http_url
from app.providers.cloud.platforms import platform_from_host
from app.providers.cloud.transport import (
    VERIFICATION_MESSAGE, WEB_UA, CloudError, CloudListing, JsonObject, challenge, check_http, cookie_headers,
    download_result, file_entry, integer, json_object, provider_failure, rows, string,
)

_LITERAL = r"""(?:"[^"\r\n]*"|'[^'\r\n]*'|[A-Za-z_$][\w$]*|[0-9]+)"""
_ASSIGN = re.compile(rf"\b([A-Za-z_$][\w$]*)\s*=\s*({_LITERAL})\s*[;,]")
_PROPERTY = re.compile(rf"""["']?([A-Za-z_$][\w$]*)["']?\s*:\s*({_LITERAL})""")
_DATA = re.compile(r"""(?:\bdata|["']data["'])\s*:\s*\{([^{}]*)\}""")
_AJAX = {"ajaxm.php", "ajaxfile.php"}


def _value(token: str, variables: dict[str, str]) -> str:
    """读取表单中写明的字符串、数字或已定义的变量。"""
    if token[:1] in ("'", '"'):
        return token[1:-1].replace(r"\/", "/")
    return token if token.isdecimal() else variables.get(token, "")


def _lanzou_url(value: str, *, download: bool = False) -> str:
    """校验分享或蓝奏云文件节点地址。"""
    url = http_url(value)
    if not url:
        raise CloudError("蓝奏云返回了无效的分享或下载地址。")
    parts = urlsplit(url)
    hostname = parts.hostname or ""
    platform = platform_from_host(hostname)
    allowed = platform is not None and platform.key == "lanzou"
    if download:
        allowed = allowed or hostname == "woozooo.com" or hostname.endswith(".woozooo.com")
    if not allowed or parts.port not in (None, 443 if parts.scheme == "https" else 80):
        raise CloudError("蓝奏云返回了无法访问的分享或下载域名。")
    return parts._replace(scheme="https", netloc=hostname, fragment="").geturl()


class _SharePage:
    """读取页面的文件信息和静态表单字段。"""

    def __init__(self, html: str) -> None:
        """解析 HTML，读取页面中已写明的参数并识别验证页。"""
        self.soup = BeautifulSoup(html, "html.parser")
        title = self.soup.title.get_text(strip=True) if self.soup.title else ""
        if challenge(title) or re.search(r"\barg1\s*=.*|acw_sc__v2", html[:16384], re.I):
            raise CloudError(VERIFICATION_MESSAGE)
        if re.search(r"(?:文件|文件夹).{0,5}(?:取消分享|不存在|已删除)", self.soup.get_text(" ", strip=True)):
            raise CloudError("蓝奏云分享已取消、失效或文件已删除。")
        script = "\n".join(tag.get_text() for tag in self.soup.find_all("script"))
        self.script = re.sub(r"/\*[\s\S]*?\*/|^[ \t]*//[^\r\n]*", "", script, flags=re.M)
        self.variables: dict[str, str] = {}
        for name, token in _ASSIGN.findall(self.script):
            value = _value(token, self.variables)
            if value:
                self.variables[name] = value
        self.forms = [
            {key: _value(token, self.variables) for key, token in _PROPERTY.findall(raw)}
            for raw in _DATA.findall(self.script)
        ]

    @property
    def name(self) -> str:
        """读取分享文件或文件夹名称。"""
        title = self.soup.select_one(".n_box_3fn, .user-title, div.b > span") or self.soup.title
        value = self.variables.get("filename", "") or (title.get_text(strip=True) if title else "")
        return re.sub(r"\s*[-—|]\s*蓝奏(?:云|网盘).*$", "", value).strip()

    @property
    def is_folder(self) -> bool:
        """识别带文件列表 AJAX 请求的文件夹页面。"""
        return "filemoreajax.php" in self.script

    @property
    def needs_password(self) -> bool:
        """识别提取码输入框和下载表单。"""
        return self.soup.select_one('#pwdload, #passwddiv, input[type="password"]') is not None or bool(
            re.search(r"\bfunction\s+down_p\s*\(", self.script),
        )

    @property
    def size_text(self) -> str:
        """提取页面上的文件大小显示值。"""
        match = re.search(
            r"(?:文件大小|大小)\s*[:：]\s*([0-9]+(?:\.[0-9]+)?\s*[KMGT]?(?:i?B)?)",
            self.soup.get_text(" ", strip=True), re.I,
        )
        return match[1].strip() if match else ""

    def ajax_endpoint(self) -> str:
        """读取下载表单中指定的 AJAX 地址。"""
        for key, token in _PROPERTY.findall(self.script):
            if key == "url":
                value = _value(token, self.variables)
                if re.search(r"(?:^|/)ajax(?:m|file)\.php(?:\?|$)", value):
                    return value
        raise CloudError("蓝奏云分享页面缺少下载接口，请刷新分享后重试。")


class LanzouDriver:
    """浏览蓝奏云分享，并将下载表单转换为文件直链。"""

    def __init__(self, client: httpx.AsyncClient, credential: str) -> None:
        """分享操作使用站点会话，账号凭证只用于管理页校验。"""
        self.client = client
        self.credential = credential

    async def _page(self, address: str, referer: str) -> tuple[str, _SharePage]:
        """请求分享网页，并限制跳转目的地为蓝奏云分享域名。"""
        url = _lanzou_url(address)
        for _ in range(5):
            response = await self.client.get(
                url, headers={"Referer": referer, "User-Agent": WEB_UA}, follow_redirects=False,
            )
            if not response.is_redirect:
                check_http(response)
                return url, _SharePage(response.text)
            url = _lanzou_url(urljoin(url, response.headers.get("location", "")))
        raise CloudError("蓝奏云分享跳转过多，请检查链接。")

    async def _form(self, url: str, referer: str, data: dict[str, str]) -> JsonObject:
        """提交页面中的普通表单，遇到验证页立即返回提示。"""
        response = await self.client.post(
            url, data=data, headers={"Referer": referer, "User-Agent": WEB_UA, "X-Requested-With": "XMLHttpRequest"},
            follow_redirects=False,
        )
        result = json_object(response)
        check_http(response)
        return result

    async def _ajax(self, address: str, page: _SharePage, password: str) -> JsonObject:
        """使用网页的下载表单换取原文件的下载地址。"""
        if page.needs_password and not password:
            raise CloudError("蓝奏云分享需要提取码，请填写后重新解析。")
        referer = address
        iframe = page.soup.select_one("iframe[src]")
        if iframe is not None and not page.needs_password:
            frame = _lanzou_url(urljoin(address, str(iframe["src"])))
            if urlsplit(frame).netloc != urlsplit(address).netloc:
                raise CloudError("蓝奏云返回了无效的文件页面。")
            referer, page = await self._page(frame, address)
        fields = next((form for form in reversed(page.forms) if form.get("action") == "downprocess"), {})
        sign = fields.get("sign") or page.variables.get("wp_sign", "")
        if not sign:
            raise CloudError("蓝奏云页面缺少文件下载凭证，请刷新后重试。")
        endpoint = _lanzou_url(urljoin(referer, page.ajax_endpoint()), download=True)
        target = urlsplit(endpoint)
        if (target.netloc not in {urlsplit(referer).netloc, "apifile.woozooo.com"}
                or target.path.lstrip("/") not in _AJAX):
            raise CloudError("蓝奏云下载接口地址无效，请刷新分享。")
        body = {"action": "downprocess", "sign": sign, "kd": "1"}
        if page.needs_password:
            body["p"] = password
        else:
            ajax_data = page.variables.get("ajaxdata") or fields.get("signs", "")
            body.update({"websignkey": fields.get("websignkey") or ajax_data, "websign": fields.get("websign", ""),
                         "ves": "1"})
            if ajax_data:
                body["signs"] = ajax_data
        result = await self._form(endpoint, referer, body)
        if integer(result.get("zt")) != 1:
            raise provider_failure(result, default="蓝奏云未返回下载地址，请检查分享链接和提取码。")
        return result

    async def parse(self, link: ExtractedCloudLink, folder_id: str) -> CloudListing:
        """浏览文件夹分享或将单文件分享转换为一个目录条目。"""
        root_address = _lanzou_url(link.url)
        folder = folder_id or root_address
        address, page = await self._page(folder, root_address)
        if page.needs_password and not link.passcode:
            raise CloudError("蓝奏云分享需要提取码，请填写后重新解析。")
        title = page.name or "蓝奏云分享"
        if not page.is_folder:
            entry_name = page.name
            if page.needs_password or not entry_name:
                info = await self._ajax(address, page, link.passcode or "")
                remote_name = info.get("inf")
                if isinstance(remote_name, str) and remote_name.strip() not in {"", "0", "1"}:
                    entry_name = remote_name
            item_id = urlsplit(address).path.rstrip("/").rsplit("/", 1)[-1]
            item = file_entry(item_id, entry_name or title, False, size_text=page.size_text,
                              extra={"share_url": address})
            return CloudListing(title, root_address, folder, [item], folder_name=title)
        fields = next((form for form in reversed(page.forms) if all(form.get(key) for key in ("lx", "fid", "t", "k"))), {})
        if not fields:
            raise CloudError("蓝奏云分享页面缺少文件夹参数，请刷新后重试。")
        items: dict[str, CloudFileEntry] = {}
        for anchor in page.soup.select(".mbxfolder a[href]"):
            child = _lanzou_url(urljoin(address, str(anchor["href"])))
            name = (anchor.select_one(".filename") or anchor).get_text(strip=True)
            if name and child != address:
                items[child] = file_entry(child, name, True)
        endpoint = urljoin(address, "/filemoreajax.php")
        for number in range(1, 101):
            data = await self._form(endpoint, address, {
                **{key: fields[key] for key in ("lx", "fid", "t", "k")},
                "pg": str(number), "pwd": link.passcode or "",
            })
            status = integer(data.get("zt"))
            if status == 2 or status == 1 and data.get("text") == []:
                return CloudListing(title, root_address, folder, list(items.values()), folder_name=title)
            if status == 3:
                raise CloudError("蓝奏云提取码有误，请核对后重新解析。")
            if status == 4:
                raise CloudError("蓝奏云请求过于频繁，请稍后重试。")
            if status != 1:
                raise provider_failure(data, default="蓝奏云文件夹解析失败，请检查链接和提取码。")
            count = len(items)
            for row in rows(data.get("text")):
                reference = string(row, "id")
                if not re.fullmatch(r"i[A-Za-z0-9]+(?:\?[^\s#]*)?", reference):
                    raise CloudError("蓝奏云文件标识无效，请刷新列表。")
                child = _lanzou_url(urljoin(address, "/" + reference))
                item_id = reference.partition("?")[0]
                items[item_id] = file_entry(
                    item_id, string(row, "name_all", "name"), False, updated=row.get("time"),
                    size_text=string(row, "size"), extra={"share_url": child},
                )
            if len(items) == count:
                raise CloudError("蓝奏云返回了重复分页，请刷新后重试。")
        raise CloudError("蓝奏云目录页数过多，请分目录打开。")

    async def resolve(self, link: ExtractedCloudLink, item: CloudFileEntry) -> CloudResolveResponse:
        """提交分享下载表单并读取文件节点返回的重定向。"""
        candidate = string(item.extra, "share_url") or link.url
        matches = extract_links(candidate)
        if not matches or matches[0].platform != "lanzou":
            raise CloudError("蓝奏云分享文件地址无效，请刷新目录。")
        address, page = await self._page(candidate, link.url)
        data = await self._ajax(address, page, link.passcode or "")
        url = string(data, "download_url")
        if not url:
            domain, path = string(data, "dom"), string(data, "url")
            if not domain or not path or path == "0" or re.search(r"(^/|://|[\s\\])", path):
                raise CloudError("蓝奏云未返回有效的文件地址。")
            url = _lanzou_url(domain, download=True).rstrip("/") + "/file/" + path
        url = _lanzou_url(url, download=True)
        referer = urlsplit(address)._replace(path="/", query="", fragment="").geturl()
        headers = {"Referer": referer, "User-Agent": WEB_UA}
        async with self.client.stream("GET", url, headers=headers, follow_redirects=False) as response:
            if response.headers.get("cf-mitigated") == "challenge":
                raise CloudError(VERIFICATION_MESSAGE)
            if response.is_redirect:
                direct = http_url(urljoin(url, response.headers.get("location", "")))
                if not direct or direct == url:
                    raise CloudError("蓝奏云返回了无效的下载跳转。")
                return download_result(item, direct, self._download_headers(direct, headers))
            if not response.is_success:
                await response.aread()
                check_http(response)
            if "text/html" in response.headers.get("content-type", "").lower() and "attachment" not in (
                response.headers.get("content-disposition", "").lower()
            ):
                raise CloudError(VERIFICATION_MESSAGE)
            size = response.headers.get("content-length")
        return download_result(item, url, self._download_headers(url, headers), size=size)

    def _download_headers(self, url: str, headers: dict[str, str]) -> dict[str, str]:
        """带上网页会话中与下载域名匹配的 Cookie。"""
        cookie = self.client.build_request("GET", url).headers.get("cookie")
        return {**headers, "Cookie": cookie} if cookie else headers

    async def account(self) -> JsonObject:
        """使用管理页的只读列表接口验证网页登录 Cookie。"""
        origin = "https://pc.woozooo.com"
        response = await self.client.post(
            origin + "/doupload.php", data={"task": "5", "folder_id": "-1", "pg": "1"},
            headers={"Referer": origin + "/mydisk.php", "Origin": origin, "User-Agent": WEB_UA,
                     **cookie_headers(self.credential)},
            follow_redirects=False,
        )
        data = json_object(response)
        check_http(response)
        status = integer(data.get("zt"))
        if status == 2 or status == 1 and isinstance(data.get("text"), list):
            return {"nickname": "蓝奏云用户"}
        raise provider_failure(data, default="蓝奏云未返回有效账号信息。", requires_account=status == 9)
