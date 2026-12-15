"""网盘与公开资源库的平台标识、域名和账号引导。"""

import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CloudPlatform:
    """定义平台的展示信息及原生分享支持。"""

    key: str
    label: str
    short_name: str
    hosts: tuple[str, ...]
    auth_hint: str
    supports_share_parse: bool = False
    requires_account: bool = True


_PLATFORMS = (
    CloudPlatform("internet_archive", "Internet Archive", "Archive", ("archive.org",), "可匿名浏览公开馆藏文件。", True, False),
    CloudPlatform("archive_texts", "Internet Archive 电子书", "Archive 图书", (), "可匿名浏览公开电子书与文档馆藏。", False, False),
    CloudPlatform("archive_software", "Internet Archive 开源软件", "Archive 软件", (), "可匿名浏览公开软件与系统镜像。", False, False),
    CloudPlatform("huggingface", "Hugging Face 模型与数据集", "Hugging Face", ("huggingface.co",), "可匿名浏览公开数据集与 AI 模型。", True, False),
    CloudPlatform("modelscope", "ModelScope 魔搭模型", "魔搭", ("modelscope.cn", "www.modelscope.cn"), "国内高速直连，可匿名浏览与下载公开 AI 模型。", True, False),
    CloudPlatform("github_search", "GitHub 开源仓库", "GitHub 仓库", ("api.github.com",), "可匿名搜索开源仓库并打开 Releases 下载。", False, False),
    CloudPlatform("gutendex", "Project Gutenberg 电子书", "Gutenberg", ("gutendex.com", "gutenberg.org"), "公版电子书 EPUB/TXT 免登录直下。", False, False),
    CloudPlatform("openlibrary", "Open Library 图书目录", "Open Library", ("openlibrary.org",), "开源图书目录，支持联动 Internet Archive 馆藏。", False, False),
    CloudPlatform("standard_ebooks", "Standard Ebooks 精品电子书", "Standard Ebooks", ("standardebooks.org",), "精排公版电子书 Atom 订阅。", False, False),
    CloudPlatform("arxiv", "arXiv 学术论文", "arXiv", ("arxiv.org", "export.arxiv.org"), "科研论文 PDF 免登录直下。", False, False),
    CloudPlatform("wikimedia", "Wikimedia Commons 公开素材", "Wikimedia", ("commons.wikimedia.org", "upload.wikimedia.org"), "海量无版权高清图片、音视频原文件直下。", False, False),
    CloudPlatform("openverse", "Openverse CC 图库", "Openverse", ("api.openverse.org",), "Creative Commons 免版权高清图库直下。", False, False),
    CloudPlatform("fdroid", "F-Droid 开源应用", "F-Droid", ("search.f-droid.org", "f-droid.org"), "开源 Android APK 应用目录。", False, False),
    CloudPlatform("quark", "夸克网盘", "夸克", ("quark.cn",),
                  "在夸克网盘网页登录后，复制请求中的 Cookie。", True),
    CloudPlatform("uc", "UC 网盘", "UC", ("uc.cn",),
                  "在 UC 网盘网页登录后，复制请求中的 Cookie。", True),
    CloudPlatform("baidu", "百度网盘", "百度", ("pan.baidu.com", "yun.baidu.com", "baidu.com"),
                  "在百度网盘网页登录后，复制包含 BDUSS 的 Cookie。", True),
    CloudPlatform("aliyun", "阿里云盘", "阿里", ("alipan.com", "aliyundrive.com"),
                  "在阿里云盘网页请求中复制 Authorization 的访问令牌。", True),
    CloudPlatform("pan123", "123 云盘", "123", ("123pan.com", "123pan.cn"),
                  "在 123 云盘网页请求中复制 Authorization 的访问令牌。", True),
    CloudPlatform("tianyi", "天翼云盘", "天翼", ("189.cn",),
                  "在天翼云盘网页登录后，复制请求中的 Cookie。", True),
    CloudPlatform("lanzou", "蓝奏云", "蓝奏", ("lanzou.com", "lanzous.com", "lanzoux.com"),
                  "公开分享可直接解析。账号验证可使用蓝奏云管理页的 Cookie。", True, False),
    CloudPlatform("xunlei", "迅雷网盘", "迅雷", ("xunlei.com",),
                  "在迅雷网盘网页请求中复制 Authorization 的访问令牌。"),
    CloudPlatform("pan115", "115 网盘", "115", ("115.com", "115cdn.com", "115sha1.com"),
                  "在 115 网盘网页登录后，复制包含 UID、CID、SEID 的 Cookie。"),
    CloudPlatform("c139", "中国移动云盘", "139", ("yun.139.com", "caiyun.139.com"),
                  "在中国移动云盘网页登录后，复制请求中的 Authorization 凭证。"),
    CloudPlatform("wopan", "中国联通云盘", "联通", ("pan.wo.cn", "panservice.mail.wo.cn"),
                  "在中国联通云盘网页登录后，复制请求中的 Access-Token。"),
    CloudPlatform("ctfile", "城通网盘", "城通", ("ctfile.com", "ctfile.cn", "400gb.com", "545c.com", "pipipan.com"),
                  "在城通网盘网页请求中复制 session 凭证。"),
    CloudPlatform("feijipan", "小飞机网盘", "小飞机", ("feijipan.com",),
                  "在小飞机网盘网页请求中复制 token 凭证。"),
    CloudPlatform("pikpak", "PikPak 网盘", "PikPak", ("mypikpak.com",),
                  "在 PikPak 的账号信息请求中复制 Authorization 的访问令牌。"),
    CloudPlatform("guangya", "光鸭云盘", "光鸭", ("guangyapan.com",),
                  "在光鸭云盘网页请求中复制 Authorization 的访问令牌。"),
    CloudPlatform("ilanzou", "蓝奏云优享版", "蓝奏优享", ("ilanzou.com",),
                  "在蓝奏云优享版网页请求中复制账号 Token。"),
    CloudPlatform("weiyun", "腾讯微云", "微云", ("weiyun.com",),
                  "在腾讯微云网页登录后，复制请求中的 Cookie。"),
    CloudPlatform("github", "GitHub 文件源", "GitHub", (
        "github.com", "raw.githubusercontent.com", "codeload.github.com",
    ), "公开仓库可匿名访问。私有仓库可配置具备读取权限的 GitHub Token。", True, False),
)
PLATFORMS = {platform.key: platform for platform in _PLATFORMS}

_SUBDOMAINS = r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)*"
_LANZOU = r"(?:lanzou[a-z0-9-]*|lan[zs]o[ux])\.(?:com|net|org|cn)"
_PAN123 = r"123\d+\.(?:com|cn)"
SHARE_HOST_PATTERN = _SUBDOMAINS + "(?:" + "|".join((
    _LANZOU, _PAN123, *(re.escape(host) for platform in _PLATFORMS for host in platform.hosts if host),
)) + ")"
_ALIASES = {
    name.casefold().replace(" ", ""): platform.key
    for platform in _PLATFORMS
    for name in (platform.key, platform.label, platform.short_name)
}
_ALIASES.update({
    "ali": "aliyun", "alipan": "aliyun", "aliyundrive": "aliyun", "阿里云盘": "aliyun",
    "123网盘": "pan123", "123pan": "pan123", "天翼网盘": "tianyi", "蓝奏网盘": "lanzou",
    "lanzous": "lanzou", "迅雷云盘": "xunlei", "115网盘": "pan115",
    "yidong": "c139", "移动云盘": "c139", "和彩云": "c139", "联通云盘": "wopan",
    "光鸭网盘": "guangya", "腾讯微云": "weiyun", "魔搭": "modelscope",
})


def platform_from_host(host: str) -> CloudPlatform | None:
    """只按完整域名或有效子域名识别平台。"""
    host = host.lower().rstrip(".")
    if re.fullmatch(_SUBDOMAINS + _LANZOU, host):
        return PLATFORMS["lanzou"]
    if re.fullmatch(_SUBDOMAINS + _PAN123, host):
        return PLATFORMS["pan123"]
    return next((
        platform for platform in _PLATFORMS
        if any(host == domain or host.endswith("." + domain) for domain in platform.hosts)
    ), None)


def platform_key(value: str) -> str:
    """归一化上游资源标注的平台名称。"""
    return _ALIASES.get(value.casefold().replace(" ", ""), "other")
