"""从分享文案中识别平台、分享编号与提取码。"""

import re
from bisect import bisect_right
from dataclasses import dataclass
from urllib.parse import SplitResult, parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from app.core.models import ExtractedCloudLink
from app.providers.cloud.platforms import PLATFORMS, SHARE_HOST_PATTERN, CloudPlatform, platform_from_host

_TAIL = r"""[^\s<>"'，。；！？、【】《》「」“”‘’\u200b\x60]*"""
_URL = re.compile(rf"https?://{_TAIL}|(?<![a-z0-9./_@%:-]){SHARE_HOST_PATTERN}(?=[:/#]){_TAIL}", re.I)
_CODE_LABEL = r"(?:提取码|访问码|密码|口令|(?<![a-z0-9_])pwd)"
_CODE = re.compile(rf"{_CODE_LABEL}\s*(?:为|是)?\s*[:：=]?\s*[\[【(（]?\s*([a-z0-9]{{1,12}})(?![a-z0-9])", re.I)
_CODE_KEYS = ("pwd", "pass", "passcode", "password", "accesscode")
_TRAILING = ".,;!?)）]】}》"
_ID = r"[A-Za-z0-9_-]+"
_SHARE_PATHS = {
    "quark": r"^/s/([A-Za-z0-9]+)", "uc": r"^/s/([A-Za-z0-9]+)",
    "baidu": rf"^/s/1?({_ID})", "aliyun": r"^/(?:s|t)/([A-Za-z0-9]+)",
    "pan123": rf"^/(?:s|123pan)/({_ID})(?:\.html)?", "tianyi": r"^/t/([A-Za-z0-9]+)",
    "xunlei": rf"^/s/({_ID})", "pan115": r"^/s/([A-Za-z0-9]+)",
    "wopan": rf"^/s/({_ID})", "ctfile": rf"^/((?:f|file|d|dir|s)/{_ID})",
    "feijipan": r"^/s/([A-Za-z0-9]{4,64})", "pikpak": rf"^/s/({_ID})",
    "guangya": rf"^/s/({_ID})", "ilanzou": rf"^/s/({_ID})", "weiyun": rf"^/(?:s/)?({_ID})",
}
_MOBILE_PAGES = {"shareweb", "share", "login", "register", "account", "index", "download", "help", "w", "m", "i"}
_GITHUB_RESERVED = {
    "login", "logout", "signup", "settings", "search", "explore", "marketplace", "features", "topics",
    "collections", "sponsors", "notifications", "new", "about", "pricing", "enterprise", "security",
    "site", "apps", "organizations",
}
_MARKER = r"(?:删|%e5%88%a0)"
_OBSCURED_PREFIX = re.compile(r"(?:" + "|".join(
    (rf"{_MARKER}*").join(map(re.escape, prefix)) for prefix in ("https://", "http://")
) + rf"){_TAIL}", re.I)
_OBSCURED_HOST = re.compile(rf"(?<![a-z0-9./_@%:-])(?:[a-z0-9.-]|{_MARKER})+/{_TAIL}", re.I)
_TIANYI_COPY = re.compile("|".join(
    re.escape(prefix) for label in ("(", "（", "访问码", "提取码", "密码", "口令")
    for prefix in (label, quote(label))
), re.I)


@dataclass(frozen=True, slots=True)
class GitHubAddress:
    """保存 GitHub 仓库名、路由及分支或文件路径。"""

    owner: str
    repo: str = ""
    route: str = ""
    tail: tuple[str, ...] = ()


@dataclass(slots=True)
class _Candidate:
    """跟踪链接位置以及该链接是否已有内嵌提取码。"""

    start: int
    end: int
    link: ExtractedCloudLink | None
    embedded: bool = False


def http_url(value: str) -> str | None:
    """校验 HTTP 地址，保留签名路径及查询字段的原始顺序。"""
    if re.search(r"[\x00-\x20\x7f\\]", value) or re.search(r"%(?![0-9a-f]{2})", value, re.I):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None:
            return None
        parts.port
    except ValueError:
        return None
    return urlunsplit(parts._replace(netloc=parts.netloc.lower()))


def github_address(parts: SplitResult) -> GitHubAddress | None:
    """识别仓库、代码文件、归档与 Releases 等 GitHub 地址。"""
    host = (parts.hostname or "").removeprefix("www.")
    segments = unquote(parts.path).strip("/").split("/")
    if any(segment in {"", ".", ".."} or re.search(r"[\\\x00-\x1f\x7f]", segment) for segment in segments):
        return None
    owner = segments[0]
    if host == "github.com" and owner == "orgs" and len(segments) in (2, 3):
        if len(segments) == 3 and segments[-1] != "repositories":
            return None
        owner, segments = segments[1], segments[1:2]
    if owner.casefold() in _GITHUB_RESERVED or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,99}", owner):
        return None
    if len(segments) == 1:
        return GitHubAddress(owner) if host == "github.com" else None
    repo = segments[1].removesuffix(".git")
    if repo in {"", ".", ".."} or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", repo):
        return None
    if host == "raw.githubusercontent.com":
        return GitHubAddress(owner, repo, "raw", tuple(segments[2:])) if len(segments) >= 4 else None
    route, *tail = segments[2:] or [""]
    if host == "codeload.github.com":
        if route in {"zip", "tar.gz", "legacy.zip", "legacy.tar.gz"} and tail:
            return GitHubAddress(owner, repo, "archive", (route, *tail))
        return None
    if host != "github.com":
        return None
    if route == "tree" and tail or route in {"blob", "raw"} and len(tail) >= 2:
        return GitHubAddress(owner, repo, route, tuple(tail))
    if route == "archive" and tail or route == "releases" and (
        not tail or tail == ["latest"] or tail[0] == "tag" and len(tail) >= 2
        or tail[0] == "download" and len(tail) >= 3
        or len(tail) == 3 and tail[:2] == ["latest", "download"]
    ):
        return GitHubAddress(owner, repo, route, tuple(tail))
    return GitHubAddress(owner, repo) if not route else None


def _parts(parts: SplitResult) -> tuple[SplitResult, ...]:
    """获取实际路径与站点根路径下的前端路由。"""
    fragment = parts.fragment
    if fragment.startswith("/") and not fragment.startswith("//") and parts.path in {"", "/"}:
        return parts, urlsplit(fragment)
    return parts, SplitResult("", "", "", fragment.lstrip("?"), "")


def _query(parts: SplitResult) -> dict[str, str]:
    """按不区分大小写的字段名读取查询参数。"""
    return {key.casefold(): value for key, value in parse_qsl(parts.query)}


_HF_RESERVED = {"datasets", "models", "spaces", "docs", "blog", "login", "join", "settings", "organizations", "pricing", "enterprise"}


def _share_id(platform: str, parts: SplitResult) -> str | None:
    """按平台读取分享编号，不从外部跳转参数中提取路径。"""
    routes = _parts(parts)
    if platform == "internet_archive":
        match = re.fullmatch(r"/details/([A-Za-z0-9_-][A-Za-z0-9_.-]*)/?", parts.path)
        return match[1] if match else None
    if platform == "huggingface":
        if match := re.fullmatch(r"/datasets/([\w-]+/[\w-][\w.-]*)/?", parts.path, re.ASCII):
            return match[1]
        if match := re.fullmatch(r"/([\w-]+/[\w-][\w.-]*)/?", parts.path, re.ASCII):
            owner = match[1].split("/", 1)[0].casefold()
            if owner not in _HF_RESERVED:
                return "models:" + match[1]
        return None
    if platform == "modelscope":
        if match := re.fullmatch(r"/models/([\w-]+/[\w-][\w.-]*)(?:/(?:summary|files))?/?", parts.path, re.ASCII):
            return match[1]
        return None
    if platform == "github":
        return (parts.hostname or "") + parts.path.rstrip("/") if github_address(parts) else None
    if platform == "lanzou":
        path = unquote(parts.path.rstrip("/")).rsplit("/", 1)[-1]
        return path if path and not path.endswith((".html", ".php")) and path not in {".", ".."} else None
    if platform == "c139":
        for route in routes:
            query = _query(route)
            command = query.get("linkcode", "")
            if command and len(command) <= 128 and not re.search(r"[\x00-\x1f]", command):
                return command
            match = re.fullmatch(rf"/w/(?:i/)?({_ID})/?", route.path)
            for value in (query.get("linkid"), match[1] if match else None,
                          route.query.partition("&")[0] if route.path.endswith("/m/i") else None):
                if value and re.fullmatch(_ID, value) and value.lower() not in _MOBILE_PAGES:
                    return value
        return None
    if platform == "weiyun" and parts.hostname != "share.weiyun.com":
        return None
    query_keys = {
        "baidu": ("surl",), "wopan": ("surl", "shareid"), "pan123": ("sk", "sharekey"), "tianyi": ("code",),
    }
    for route in routes:
        for key in query_keys.get(platform, ()):
            value = _query(route).get(key, "")
            if re.fullmatch(_ID, value):
                return value
        if match := re.match(_SHARE_PATHS[platform] + r"(?=/|$)", route.path):
            return match[1]
    return None


def _valid_code(platform: str, code: str, *, embedded: bool = False) -> bool:
    """检查各网盘允许的提取码长度和字符。"""
    size = "4"
    if platform == "pikpak":
        size = "4,10"
    elif platform in {"lanzou", "ctfile"} or embedded and platform != "feijipan":
        size = "1,12"
    return bool(re.fullmatch(rf"[A-Za-z0-9]{{{size}}}", code)) and code.casefold() not in {"http", "https"}


def _embedded_code(platform: str, parts: SplitResult) -> str | None:
    """识别普通查询参数、前端路由与片段中的提取码。"""
    if platform == "github":
        return None
    keys = {
        "ctfile": ("p", *_CODE_KEYS, "code"), "feijipan": ("code", *_CODE_KEYS),
        "pikpak": ("pass_code", *_CODE_KEYS), "wopan": (*_CODE_KEYS, "sharecode"),
        "tianyi": _CODE_KEYS, "c139": _CODE_KEYS,
    }.get(platform, (*_CODE_KEYS, "code"))
    for route in _parts(parts):
        params = _query(route)
        for key in keys:
            code = re.sub(r"\s", "", params.get(key, ""))
            if _valid_code(platform, code, embedded=True):
                return code
    code = unquote(parts.fragment)
    return code if _valid_code(platform, code, embedded=True) else None


def _normalize_share(raw: str) -> tuple[str, CloudPlatform, SplitResult] | None:
    """清理分享地址并校验域名和端口。"""
    url = http_url(raw if "://" in raw else "https://" + raw)
    if url is None:
        return None
    parts = urlsplit(url)
    platform = platform_from_host(parts.hostname or "")
    default_port = 443 if parts.scheme == "https" else 80
    if platform is None or parts.port not in (None, default_port):
        return None
    return url, platform, parts


def _candidate(match: re.Match[str]) -> _Candidate:
    """截取黏在链接后的分享说明，再识别单个链接。"""
    raw = match[0].split("](", 1)[0].rstrip(_TRAILING)
    normalized = _normalize_share(raw)
    if normalized is None:
        return _Candidate(match.start(), match.end(), None)
    url, platform, parts = normalized
    copied_code = None
    if platform.key == "tianyi":
        for suffix in _TIANYI_COPY.finditer(raw):
            label = unquote(raw[suffix.start():]).strip("(（)） ")
            code = _CODE.fullmatch(label)
            prefix = _normalize_share(raw[:suffix.start()])
            if code and _valid_code("tianyi", code[1]) and prefix and _share_id("tianyi", prefix[2]):
                raw = raw[:suffix.start()]
                url, platform, parts = prefix
                copied_code = code[1]
                break
    if platform.key != "github":
        if platform.key == "lanzou":
            prose = next((code for code in _CODE.finditer(raw) if raw[code.start() - 1:code.start()] != "/"), None)
        else:
            prose = re.search(r"[\u3400-\u9fff]", raw)
        if prose:
            raw = raw[:prose.start()].rstrip(_TRAILING + "(（")
            normalized = _normalize_share(raw)
            if normalized is None:
                return _Candidate(match.start(), match.end(), None)
            url, platform, parts = normalized
    share_id = _share_id(platform.key, parts)
    if not share_id:
        return _Candidate(match.start(), match.end(), None)
    code = _embedded_code(platform.key, parts) or copied_code
    return _Candidate(
        match.start(), match.start() + len(raw),
        ExtractedCloudLink(
            platform=platform.key, platform_label=platform.label, url=url, passcode=code,
            share_id=share_id, supports_parse=platform.supports_share_parse,
        ), bool(code),
    )


def _clean_obfuscation(text: str) -> str:
    """只清除粘贴链接中独立的「删」占位符，保留中文文件名。"""
    if "删" not in text and "%e5%88%a0" not in text.lower():
        return text

    def clean(match: re.Match[str]) -> str:
        """保留相邻汉字中的「删」，并验证清理后的域名。"""
        value = match[0]
        cleaned = re.sub(rf"(?<![\u3400-\u9fff]){_MARKER}+(?![\u3400-\u9fff])", "", value, flags=re.I)
        return cleaned if _normalize_share(cleaned) else value

    return _OBSCURED_HOST.sub(clean, _OBSCURED_PREFIX.sub(clean, text))


def _mobile_command(text: str) -> list[ExtractedCloudLink]:
    """识别移动云盘独立的分享口令，并转成标准分享地址。"""
    symbolic = re.search(r"/\*([^\r\n]{1,128}?):/", text)
    code_label = _CODE.search(text)
    if symbolic:
        code = symbolic[1]
    else:
        standalone = re.fullmatch(
            r"[\s「【\"']*([\u4e00-\u9fa5]{9})[\s」】\"'。！]*",
            _CODE.sub("", text),
        )
        if not standalone:
            return []
        code = standalone[1]
    platform = PLATFORMS["c139"]
    return [ExtractedCloudLink(
        platform=platform.key, platform_label=platform.label, share_id=code, supports_parse=False,
        url="https://yun.139.com/shareweb/?" + urlencode({"linkCode": code}),
        passcode=code_label[1] if code_label else None,
    )]


def extract_links(text: str) -> list[ExtractedCloudLink]:
    """提取链接并按邻近位置配对提取码，保留原始出现顺序。"""
    text = _clean_obfuscation(text)
    candidates = [_candidate(match) for match in _URL.finditer(text)]
    starts = [candidate.start for candidate in candidates]
    leading = False
    for code in _CODE.finditer(text):
        index = bisect_right(starts, code.start())
        before = candidates[index - 1] if index else None
        after = candidates[index] if index < len(starts) else None
        if before and before.end > code.start():
            continue
        if before is None:
            leading = True
        owner = before or after
        if before and after:
            left, right = text[before.end:code.start()], text[code.end():after.start]
            if "\n" in left and ("\n" not in right or "\n\n" in left and "\n\n" not in right or leading):
                owner = after
        if owner and owner.link and not owner.embedded and owner.link.platform != "github":
            if _valid_code(owner.link.platform, code[1]):
                owner.link.passcode = code[1]

    result: dict[str, ExtractedCloudLink] = {}
    for candidate in candidates:
        link = candidate.link
        if link and (link.url not in result or not result[link.url].passcode and link.passcode):
            result[link.url] = link
    return list(result.values()) or _mobile_command(text)
