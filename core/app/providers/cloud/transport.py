"""共享网盘请求校验、目录和下载结果的转换。"""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any, Protocol

import httpx

from app.config import sanitize_filename
from app.core.models import CloudBreadcrumb, CloudFileEntry, CloudResolveResponse, ExtractedCloudLink, format_bytes
from app.providers.cloud.link_parser import http_url

JsonObject = dict[str, Any]
WEB_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)
VERIFICATION_MESSAGE = "上游要求验证码或人机校验，请在官网完成验证后重试。"
NETWORK_MESSAGE = "无法连接上游服务，请检查网络或应用代理设置后重试。"
_VERIFICATION = re.compile(r"captcha|human[_ ]verification|验证码|人机[校验验证]+|安全验证|访问验证", re.I)
_EXTENSIONS = {
    "video": "mp4 mkv avi webm mov m4v ts rmvb flv wmv mpg mpeg",
    "audio": "mp3 flac ogg wav m4a aac ape opus wma alac aiff dsf",
    "image": "jpg jpeg png gif webp avif heic bmp svg tif tiff ico",
    "archive": "zip rar 7z gz tar bz2 xz iso",
    "document": "pdf epub mobi azw3 txt md doc docx xls xlsx ppt pptx srt ass lrc csv json",
}
_FILE_TYPES = {ext: kind for kind, extensions in _EXTENSIONS.items() for ext in extensions.split()}


class CloudError(Exception):
    """供路由转换为可恢复提示的网盘错误。"""

    def __init__(self, message: str, *, requires_account: bool = False, status: int | None = None) -> None:
        """记录提示和账号需求，供调用方选择操作入口。"""
        super().__init__(message)
        self.requires_account = requires_account
        self.status = status


@dataclass(slots=True)
class CloudListing:
    """承载平台返回的分享标题、根目录、当前目录和条目。"""

    title: str
    root: str
    folder: str
    items: list[CloudFileEntry]
    breadcrumbs: list[CloudBreadcrumb] = field(default_factory=list)
    folder_name: str = ""


class CloudDriver(Protocol):
    """网盘分享驱动的目录和下载接口。"""

    async def parse(self, link: ExtractedCloudLink, folder_id: str) -> CloudListing:
        """打开分享根目录或指定子目录。"""

    async def resolve(self, link: ExtractedCloudLink, item: CloudFileEntry) -> CloudResolveResponse:
        """为指定文件获取下载 URL 和请求头。"""


def obj(value: Any) -> JsonObject:
    """读取上游 JSON 对象，非对象字段按缺失处理。"""
    return value if isinstance(value, dict) else {}


def string(data: JsonObject, *keys: str) -> str:
    """从候选字段中读取第一个非空字符串或整数。"""
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if type(value) is int:
            return str(value)
    return ""


def integer(value: Any) -> int | None:
    """读取整数或十进制整数字符串。"""
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,20}", value):
        return int(value)
    return None


def flag(value: Any) -> bool:
    """读取网盘常用的布尔、整数和字符串标志。"""
    return str(value).lower() in {"true", "1"}


def rows(value: Any) -> list[JsonObject]:
    """校验列表字段，防止上游格式变化被误报为空目录。"""
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise CloudError("网盘返回的文件列表格式异常，请刷新后重试。")
    return value


def timestamp(value: Any) -> str | None:
    """将时间戳转成 UTC，保留上游给出的日期字符串。"""
    if (seconds := integer(value)) is not None:
        if seconds >= 10**11:
            seconds /= 1000
        try:
            return datetime.fromtimestamp(seconds, UTC).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    return value.strip() or None if isinstance(value, str) else None


def file_entry(
    file_id: str, name: str, is_dir: bool, size: Any = None, updated: Any = None, *,
    size_text: str = "", download_url: str = "", headers: dict[str, str] | None = None,
    extra: JsonObject | None = None,
) -> CloudFileEntry:
    """将上游文件转换为目录条目，区分精确字节数与显示大小。"""
    if not file_id or not name:
        raise CloudError("网盘返回的文件标识或名称缺失，请刷新后重试。")
    size_bytes = integer(size)
    if is_dir or size_bytes is not None and size_bytes < 0:
        size_bytes = None
    suffix = PurePosixPath(name).suffix.lower().lstrip(".")
    address = http_url(download_url) if download_url and not is_dir else None
    return CloudFileEntry(
        id=file_id, name=name, is_dir=is_dir, size_bytes=size_bytes,
        size_text=size_text or (format_bytes(size_bytes) if size_bytes is not None else ""),
        updated_at=timestamp(updated), file_type="folder" if is_dir else _FILE_TYPES.get(suffix, "other"),
        download_url=address, headers=(headers or {}) if address else {},
        extra=extra or {},
    )


def clean_credential(value: str) -> str:
    """校验可以安全放入 HTTP 请求头的凭证。"""
    value = value.strip()
    if re.search(r"[^\x20-\x7e]", value):
        raise CloudError("凭证包含无效字符，请复制完整的一行 Cookie 或 Token。")
    return value


def cookie_headers(credential: str) -> dict[str, str]:
    """接受带或不带 Cookie 字段名的请求凭证。"""
    value = re.sub(r"^Cookie:\s*", "", clean_credential(credential), flags=re.I)
    return {"Cookie": value} if value else {}


def bearer_headers(credential: str) -> dict[str, str]:
    """接受纯令牌或带 Authorization 字段名的访问令牌。"""
    value = re.sub(r"^(?:Authorization:\s*)?(?:Bearer\s+)?", "", clean_credential(credential), flags=re.I)
    return {"Authorization": f"Bearer {value}"} if value else {}


def challenge(*values: str) -> bool:
    """识别上游明确标记的验证码或人机校验。"""
    return any(_VERIFICATION.search(value) for value in values)


def check_http(response: httpx.Response) -> None:
    """识别验证、登录和限流响应，不输出上游原文。"""
    status = response.status_code
    if response.headers.get("cf-mitigated") == "challenge" or (
        not response.is_success and challenge(response.text[:4096])
    ):
        raise CloudError(VERIFICATION_MESSAGE, status=status)
    if status == 429:
        raise CloudError("上游请求过于频繁，请稍后重试。", status=status)
    if status in (401, 403) or response.is_redirect and re.search(
        r"login|passport|signin|auth", response.headers.get("location", ""), re.I,
    ):
        raise CloudError("当前访问需要有效的网盘账号，请检查账号凭证。", requires_account=True, status=status)
    if not response.is_success:
        raise CloudError(f"上游服务返回 HTTP {status}，请检查链接或稍后重试。", status=status)


def json_object(response: httpx.Response) -> JsonObject:
    """读取 JSON 响应并检测上游返回的显式验证提示。"""
    if response.headers.get("cf-mitigated") == "challenge":
        raise CloudError(VERIFICATION_MESSAGE, status=response.status_code)
    try:
        data = obj(response.json())
    except ValueError:
        check_http(response)
        if challenge(response.text[:4096]):
            raise CloudError(VERIFICATION_MESSAGE, status=response.status_code) from None
        raise CloudError("上游响应格式异常，请稍后重试。", status=response.status_code) from None
    if challenge(string(data, "code", "errorCode", "error")) or challenge(
        string(data, "message", "msg", "error_msg", "errorMsg", "error_description"),
    ):
        raise CloudError(VERIFICATION_MESSAGE, status=response.status_code)
    return data


def provider_failure(data: JsonObject, *, default: str, requires_account: bool = False) -> CloudError:
    """将已知上游错误转成稳定的中文提示。"""
    detail = " ".join(string(data, field) for field in (
        "code", "errno", "error", "errorCode", "message", "msg", "error_msg", "res_message", "inf",
    ))
    if challenge(detail):
        return CloudError(VERIFICATION_MESSAGE)
    if re.search(r"提取码|访问码|密码|sharepwd|passcode|password|accesscode", detail, re.I):
        return CloudError("分享提取码缺失或有误，请检查后重新解析。")
    if requires_account or re.search(r"登录|login|access.?token|unauthori[sz]ed|invalidsession", detail, re.I):
        return CloudError("网盘账号未登录或凭证已失效，请检查账号配置。", requires_account=True)
    if re.search(r"取消|过期|失效|不存在|expired|not.?found|cancelled", detail, re.I):
        return CloudError("分享已失效或已取消，请检查分享链接。")
    return CloudError(default)


def download_result(
    item: CloudFileEntry, url: str, headers: dict[str, str] | None = None, *,
    filename: str = "", size: Any = None,
) -> CloudResolveResponse:
    """校验直链和文件大小，返回可用于创建下载任务的数据。"""
    address = http_url(url)
    if address is None:
        raise CloudError("网盘未返回可用的 HTTP 下载链接，请刷新分享后重试。")
    size_bytes = integer(size)
    if item.size_bytes is not None and size_bytes is not None and item.size_bytes != size_bytes:
        raise CloudError("文件大小已变化，请刷新目录后重新解析。")
    return CloudResolveResponse(
        ok=True, download_url=address, headers=headers or {},
        filename=sanitize_filename(filename or item.name),
        size_bytes=size_bytes if size_bytes is not None and size_bytes >= 0 else item.size_bytes,
    )
