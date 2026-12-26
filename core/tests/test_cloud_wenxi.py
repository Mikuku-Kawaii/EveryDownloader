"""离线验证文析网盘分享、搜索、持久化及下载交接。"""

import asyncio
import base64
import json
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from app.config import Settings
from app.core.models import AppSettings, CloudHistoryEntry
from app.db import Database
from app.main import create_app
from app.providers.cloud.account_crypto import aes
from app.providers.cloud.link_parser import extract_links
from app.providers.cloud.platforms import PLATFORMS

_CLOUD = "/api/cloud"
_TOKEN = "cloud-test-token"
_QUARK = "https://pan.quark.cn/s/Cloud123"
_RAW = "https://raw.githubusercontent.com/octo/repo/main/track.flac"
_API_GH = "https://api.github.com"


@pytest.fixture
def config(tmp_path):
    """为每个测试分配独立的数据库与下载目录。"""
    return Settings(data_dir=tmp_path, db_path=tmp_path / "cloud.sqlite", bin_dir=tmp_path / "bin", session_token=_TOKEN)


@asynccontextmanager
async def open_api(config):
    """通过实际 FastAPI 应用和鉴权依赖调用网盘接口。"""
    app = create_app(config)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://sidecar", headers={"X-ED-Token": _TOKEN},
    ) as client:
        yield client


@pytest_asyncio.fixture
async def api(config):
    """在 Sidecar 的生命周期内提供异步接口客户端。"""
    async with open_api(config) as client:
        yield client


async def _create_account(api, platform, credential, *, name="测试账号", default=False):
    """持久化用于离线校验的模拟账号。"""
    response = await api.post(_CLOUD + "/accounts", json={
        "name": name, "platform": platform, "credential": credential, "is_default": default,
    })
    assert response.status_code == 200, response.text
    assert "credential" not in response.json() and credential not in response.text
    return response.json()


async def _parse(api, url, **options):
    """调用分享解析入口并返回契约响应。"""
    response = await api.post(_CLOUD + "/parse", json={"url": url, **options})
    assert response.status_code == 200, response.text
    return response.json()


async def _resolve(api, parsed, item=None, **options):
    """将目录条目传回直链解析入口。"""
    response = await api.post(_CLOUD + "/resolve-download", json={
        "platform": parsed["platform"], "share_url": parsed["share_url"], "passcode": parsed["passcode"],
        "item": item or parsed["items"][0], **options,
    })
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(("platform", "url", "share_id", "code"), [
    ("quark", "pan.quark.cn/s/Cloud123?pwd=Ab29", "Cloud123", "Ab29"),
    ("uc", "https://fast.uc.cn/s/UCshare#p1AB", "UCshare", "p1AB"),
    ("baidu", "https://pan.baidu.com/s/1Baidu-ID?pwd=K123", "Baidu-ID", "K123"),
    ("aliyun", "https://www.alipan.com/s/ABC/folder/dir123", "ABC", None),
    ("pan123", "https://www.123684.com/s/share-key.html?pwd=B2cd", "share-key", "B2cd"),
    ("tianyi", "https://cloud.189.cn/web/share?code=Tianyi&accessCode=A123", "Tianyi", "A123"),
    ("lanzou", "https://alice.lanzoui.com/网盘文件?pwd=abc123", "网盘文件", "abc123"),
    ("xunlei", "https://pan.xunlei.com/s/xun-lei?pwd=Xy12", "xun-lei", "Xy12"),
    ("pan115", "https://115cdn.com/s/ABCdef", "ABCdef", None),
    ("c139", "https://yun.139.com/w/i/MobileId", "MobileId", None),
    ("wopan", "https://pan.wo.cn/#/share?surl=AbCd1234&shareCode=1234", "AbCd1234", "1234"),
    ("ctfile", "https://url.400gb.com/d/123-456_ab?p=abcd123", "d/123-456_ab", "abcd123"),
    ("feijipan", "https://www.feijipan.com/#/s/OTP123?code=ab76", "OTP123", "ab76"),
    ("pikpak", "https://mypikpak.com/s/PikPak_id?pass_code=longer12", "PikPak_id", "longer12"),
    ("guangya", "https://www.guangyapan.com/s/share_id", "share_id", None),
    ("ilanzou", "https://www.ilanzou.com/s/share_id", "share_id", None),
    ("weiyun", "https://share.weiyun.com/Micro123", "Micro123", None),
    ("github", _RAW, "raw.githubusercontent.com/octo/repo/main/track.flac", None),
])
def test_extract_platform_links(platform, url, share_id, code):
    """识别 Wenxi 清单的全部来源与各平台提取码格式。"""
    (link,) = extract_links(f"分享地址 {url}。")
    assert (link.platform, link.share_id, link.passcode) == (platform, share_id, code)
    assert link.url.startswith("https://") and link.supports_parse == PLATFORMS[platform].supports_share_parse


def test_extract_text_preserves_ownership_and_signed_urls():
    """按相邻位置分配提取码，合并重复链接并保留 URL 原始签名。"""
    text = f"提取码 ab12\n{_QUARK}\nhttps://drive.uc.cn/s/UCshare?pwd=cd34提取码 zz98\n{_QUARK}\n提取码 ab12"
    links = extract_links(text)
    assert [(item.platform, item.passcode) for item in links] == [("quark", "ab12"), ("uc", "cd34")]
    signed = _RAW + "?b=%2f&a=d%2BU"
    assert extract_links(signed)[0].url == signed
    assert extract_links("https://demo.lanzoui.com/带密码的文件")[0].share_id == "带密码的文件"
    obscured = extract_links("h删ttps://pan.qu删ark.cn/s/Cloud删123 访问码 1AB2")
    assert (obscured[0].url, obscured[0].passcode) == (_QUARK, "1AB2")
    copy = "https://cloud.189.cn/web/share?code=Fake197" + quote("（访问码：a123）")
    assert extract_links(copy)[0].passcode == "a123"
    (mobile,) = extract_links("/*中国移动云盘示例:/ 提取码：ABCD")
    assert mobile.platform == "c139" and mobile.passcode == "ABCD"
    assert not extract_links(
        "https://pan.quark.cn.example.org/s/id https://evil.example/?u=https://pan.quark.cn/s/real "
        "https://github.com/octo/repo/issues/1 https://x:foo@pan.quark.cn/s/cloud",
    )


@pytest.mark.asyncio
async def test_cloud_routes_token_platforms_and_auto_sniff(api):
    """所有网盘接口拒绝无效 Token，开关只控制剪贴板自动识别。"""
    operations = {
        "GET": ["/platforms", "/resources/catalog", "/resources/search?q=资料", "/accounts", "/favorites", "/history"],
        "POST": ["/extract", "/parse", "/resolve-download", "/accounts", "/accounts/login", "/accounts/missing/test", "/favorites"],
        "PATCH": ["/accounts/missing"],
        "DELETE": ["/accounts/missing", "/favorites/missing", "/history"],
    }
    for method, paths in operations.items():
        for path in paths:
            denied = await api.request(method, _CLOUD + path, headers={"X-ED-Token": "wrong"})
            assert denied.status_code == 401 and denied.json()["code"] == "UNAUTHORIZED", path
    data = (await api.get(_CLOUD + "/platforms")).json()["platforms"]
    assert {row["key"] for row in data} == set(PLATFORMS)
    assert {row["key"] for row in data if row["supports_share_parse"]} == {
        "quark", "uc", "baidu", "aliyun", "pan123", "tianyi", "lanzou", "github", "internet_archive", "huggingface", "modelscope",
    }
    assert data[0]["account_count"] == 0
    text = {"text": _QUARK + " 提取码 AB12"}
    auto = (await api.post("/api/sniff", json=text)).json()
    assert (auto["kind"], auto["action"], auto["provider"], auto["code"]) == ("cloud", "cloud", "quark", "AB12")
    settings = (await api.get("/api/settings")).json()
    assert settings["cloud_auto_sniff"] and settings["cloud_search_endpoint"] == "https://pan.dr7786.top"
    assert (await api.put("/api/settings", json={**settings, "cloud_auto_sniff": False})).status_code == 200
    assert (await api.post("/api/sniff", json=text)).json()["kind"] == "search"
    assert (await api.post(_CLOUD + "/extract", json=text)).json()["links"][0]["passcode"] == "AB12"
    unsupported = await _parse(api, "https://share.weiyun.com/Micro123")
    assert not unsupported["ok"] and unsupported["requires_account"] and "腾讯微云" in unsupported["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("platform", "share_url", "host", "list_path", "cdn"), [
    ("quark", _QUARK, "drive-pc.quark.cn", "share/sharepage/detail", "cdn.quark.cn"),
    ("uc", "https://drive.uc.cn/s/Cloud123", "pc-api.uc.cn", "transfer_share/detail", "cdn.uc.cn"),
])
async def test_quark_uc_browse_and_resolve(api, respx_mock, platform, share_url, host, list_path, cdn):
    """夸克和 UC 共用令牌流程，按各自接口浏览和下载。"""
    credential = "uid=offline-cookie-4937"
    await _create_account(api, platform, credential, default=True)
    base = f"https://{host}/1/clouddrive"

    def share_token(request):
        """验证提交的分享编号、提取码和默认账号。"""
        assert request.headers["Cookie"] == credential
        assert json.loads(request.content)["passcode"] == "F123"
        return httpx.Response(200, json={"status": 200, "code": 0, "data": {"stoken": "st1", "title": "样例分享"}})

    def listing(request):
        """根目录包含文件夹，子目录包含文件和二次下载凭证。"""
        folder = request.url.params["pdir_fid"]
        assert request.url.params["stoken"] == "st1"
        entries = [{"fid": "child", "file_name": "曲目", "dir": True}] if folder == "0" else [
            {"fid": "audio", "file_name": "音乐.flac", "dir": False, "size": 6, "share_fid_token": "fid-auth"},
        ]
        data = {"list": entries} if platform == "quark" else {"detail_info": {"list": entries}}
        return httpx.Response(200, json={"status": 200, "code": 0, "data": data})

    def direct(request):
        """确认用分享令牌取链，账号 Cookie 只交给本平台下载节点。"""
        body = json.loads(request.content)
        assert body["pwd_id"] == "Cloud123" and body["fids_token"] == ["fid-auth"]
        assert body["fids"] == ["audio"] and body["stoken"] == "st1"
        return httpx.Response(200, json={
            "status": 200, "code": 0, "data": [{"fid": "audio", "download_url": f"https://{cdn}/track", "size": 6}],
        })

    respx_mock.post(base + "/share/sharepage/token").mock(side_effect=share_token)
    respx_mock.get(base + "/" + list_path).mock(side_effect=listing)
    respx_mock.post(base + "/file/download").mock(side_effect=direct)
    parent = await _parse(api, share_url + "?pwd=WRNG", passcode="F123")
    assert parent["ok"] and parent["items"][0]["is_dir"] and parent["folder_id"] == "0", parent
    child = await _parse(api, share_url + "?pwd=WRNG", passcode="F123", folder_id="child", save_history=False)
    assert [crumb["name"] for crumb in child["breadcrumbs"]] == ["样例分享", "曲目"]
    assert child["items"][0]["file_type"] == "audio" and child["items"][0]["headers"] == {}
    result = await _resolve(api, child)
    assert result["ok"] and result["headers"]["Cookie"] == credential and result["size_bytes"] == 6, result
    assert len((await api.get(_CLOUD + "/history")).json()["items"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_page", [False, True])
async def test_baidu_share_path_and_download(api, respx_mock, legacy_page):
    """通过百度短链提取码验证、目录 API 和带签名的原文件下载。"""
    base = "https://pan.baidu.com"

    def verify(request):
        """校验短链接 ID 和用户提交的提取码。"""
        assert request.url.params["surl"] == "NativeID"
        assert parse_qs(request.content.decode())["pwd"] == ["ab34"]
        return httpx.Response(200, json={"errno": 0, "randsk": "session%2Fkey"})

    def listing(request):
        """返回不同目录的文件，并保证分享会话正确编码。"""
        assert request.url.params["sekey"] == "session/key"
        assert request.headers["Cookie"] == "BDCLND=session%2Fkey"
        rows = [{"fs_id": "2", "path": "/目录", "server_filename": "目录", "isdir": 1}] if (
            request.url.params["dir"] == "/"
        ) else [{"fs_id": "3", "path": "/目录/样例.mp4", "server_filename": "样例.mp4", "size": 55, "isdir": 0}]
        return httpx.Response(200, json={"errno": 0, "title": "百度样例", "uk": "11", "share_id": "22", "list": rows})

    def download(request):
        """确认下载接口使用网页签名、原文件编号和正确的会话。"""
        assert request.url.params["sign"] == "download-sign"
        assert parse_qs(request.content.decode())["fid_list"] == ["[3]"]
        assert parse_qs(request.content.decode())["primaryid"] == ["22"]
        return httpx.Response(200, json={"errno": 0, "list": [{"fs_id": 3, "dlink": "https://cdn.baidupcs.com/asset"}]})

    respx_mock.post(base + "/share/verify").mock(side_effect=verify)
    respx_mock.get(base + "/rest/2.0/xpan/share").mock(side_effect=listing)
    signature = respx_mock.get(base + "/share/tplconfig")
    if legacy_page:
        signature.respond(404)
        respx_mock.get(base + "/s/1NativeID").respond(
            200, text='<script>locals.mset({"sign":"download-sign","timestamp":1712929,"bdstoken":"web"});</script>',
        )
    else:
        signature.respond(200, json={"errno": 0, "data": {"sign": "download-sign", "timestamp": 1712929}})
    respx_mock.post(base + "/api/sharedownload").mock(side_effect=download)
    root = await _parse(api, base + "/s/1NativeID?pwd=ab34")
    assert root["ok"] and root["items"][0]["id"] == "/目录", root
    child = await _parse(api, root["share_url"], folder_id="/目录", save_history=False)
    assert child["ok"] and child["breadcrumbs"][-1] == {"id": "/目录", "name": "目录"}, child
    assert child["items"][0]["extra"]["uk"] == "11"
    result = await _resolve(api, child)
    assert result["ok"] and result["headers"]["Cookie"] == "BDCLND=session%2Fkey", result
    assert signature.calls.last.request.url.params["fields"] == "sign,timestamp"


@pytest.mark.asyncio
async def test_aliyun_markers_and_authorized_download(api, respx_mock):
    """匿名遍历阿里云盘标记分页，取链时才读取指定账号 Token。"""
    base = "https://api.aliyundrive.com"
    credential = "offline-aliyun-access-334"
    account = await _create_account(api, "aliyun", credential)
    respx_mock.post(base + "/adrive/v3/share_link/get_share_by_anonymous").respond(200, json={"share_name": "阿里分享"})
    respx_mock.post(base + "/v2/share_link/get_share_token").respond(200, json={"share_token": "share-aliyun"})

    def listing(request):
        """检查匿名分享请求和下一页标记。"""
        assert request.headers["x-share-token"] == "share-aliyun"
        assert "authorization" not in request.headers
        body = json.loads(request.content)
        assert body["parent_file_id"] == "root"
        if not body["marker"]:
            return httpx.Response(200, json={"items": [{"file_id": "folder", "name": "资料", "type": "folder"}],
                                             "next_marker": "page2"})
        assert body["marker"] == "page2"
        return httpx.Response(200, json={"items": [{"file_id": "image", "name": "封面.jpg", "type": "file", "size": 7}]})

    def download(request):
        """下载调用携带用户 Token 与分享 Token。"""
        assert request.headers["Authorization"] == f"Bearer {credential}"
        assert request.headers["x-share-token"] == "share-aliyun"
        assert json.loads(request.content)["file_id"] == "image"
        return httpx.Response(200, json={"download_url": "https://aliyun-cdn.example/file"})

    respx_mock.post(base + "/adrive/v2/file/list_by_share").mock(side_effect=listing)
    respx_mock.post(base + "/v2/file/get_share_link_download_url").mock(side_effect=download)
    parsed = await _parse(api, "https://www.alipan.com/s/AShare", save_history=False)
    assert parsed["ok"] and len(parsed["items"]) == 2, parsed
    item = parsed["items"][1]
    assert item["file_type"] == "image"
    result = await _resolve(api, parsed, item, account_id=account["id"])
    assert result["ok"] and result["headers"]["Referer"] == "https://www.aliyundrive.com/", result
    assert "Authorization" not in result["headers"]


@pytest.mark.asyncio
async def test_pan123_share_download_wrapper(api, respx_mock):
    """读取 123 分享文件元数据并解开上游下载包装地址。"""
    base = "https://yun.123pan.cn"
    respx_mock.get(base + "/b/api/share/get").respond(200, json={"code": 0, "data": {
        "ShareName": "离线文件", "InfoList": {"list": [
            {"FileId": 421, "FileName": "文档.pdf", "Type": 0, "Size": 30, "Etag": "etag-1", "S3KeyFlag": "slot"},
        ]},
    }})
    url = "https://download.123pan.cn/file?sig=abc%2F1"

    def download(request):
        """从 API 拿到文件的原始编号及存储标签。"""
        body = json.loads(request.content)
        assert body["FileID"] == 421 and body["S3keyFlag"] == "slot" and body["Etag"] == "etag-1"
        encoded = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        return httpx.Response(200, json={"code": 0, "data": {"DownloadURL": base + "/download-v2?params=" + encoded}})

    respx_mock.post(base + "/b/api/share/download/info").mock(side_effect=download)
    parsed = await _parse(api, "https://www.123pan.com/s/AaBb-Native")
    assert parsed["ok"] and parsed["items"][0]["file_type"] == "document", parsed
    result = await _resolve(api, parsed)
    assert result["ok"] and result["download_url"] == url, result


@pytest.mark.asyncio
async def test_tianyi_protected_share_and_direct_download(api, respx_mock):
    """按天翼访问码验证、文件夹列表和原文件下载协议接入。"""
    base = "https://cloud.189.cn/api/open/"
    respx_mock.get(base + "share/getShareInfoByCodeV2.action").respond(200, json={
        "res_code": 0, "isFolder": True, "fileId": 11, "fileName": "天翼文件", "shareType": 3,
    })
    respx_mock.get(base + "share/checkAccessCode.action").respond(200, json={"res_code": 0, "shareId": 398})

    def listing(request):
        """验证访问码对应的 Cookie 和共享文件夹编号。"""
        assert request.headers["Cookie"] == "share_398=abcd"
        assert request.url.params["shareDirFileId"] == "11"
        return httpx.Response(200, json={"res_code": 0, "fileListAO": {
            "count": 2, "folderList": [{"id": 12, "name": "子目录"}],
            "fileList": [{"id": 13, "name": "压缩包.zip", "size": 2}],
        }})

    respx_mock.get(base + "share/listShareDir.action").mock(side_effect=listing)
    download = respx_mock.get(base + "file/getFileDownloadUrl.action").respond(
        200, json={"res_code": 0, "fileDownloadUrl": "//cdn.example.net/nfile"},
    )
    denied = await _parse(api, "https://cloud.189.cn/t/Native123")
    assert not denied["ok"] and "访问码" in denied["message"]
    parsed = await _parse(api, "https://cloud.189.cn/t/Native123", passcode="abcd")
    assert parsed["ok"] and parsed["items"][1]["file_type"] == "archive", parsed
    result = await _resolve(api, parsed, parsed["items"][1])
    assert result["ok"] and result["download_url"] == "https://cdn.example.net/nfile", result
    assert download.calls.last.request.url.params["fileId"] == "13"


@pytest.mark.asyncio
async def test_lanzou_folder_static_download_form(api, respx_mock):
    """读取蓝奏目录分页和文件 iframe 表单，再交付文件节点重定向。"""
    base = "https://demo.lanzoux.com"
    respx_mock.get(base + "/b1234").respond(200, text="""
        <title>蓝奏目录</title><div class="mbxfolder"><a href="/bchild">子目录</a></div>
        <script>var t = '1'; var k = 'abc';
          $.ajax({url: '/filemoreajax.php', data: {lx:2, fid:1234, t:t, k:k}});
        </script>
    """)
    respx_mock.post(base + "/filemoreajax.php").mock(side_effect=[
        httpx.Response(200, json={"zt": 1, "text": [{"id": "iFILE?f=1", "name_all": "分享.txt", "size": "1.2 MB"}]}),
        httpx.Response(200, json={"zt": 2}),
    ])
    respx_mock.get(base + "/iFILE").respond(200, text='<title>分享.txt</title><iframe src="/fn123"></iframe>')
    respx_mock.get(base + "/fn123").respond(200, text="""
        <script>var sign = 'file-sign'; var ajaxdata = 'public-key';
        $.ajax({url: '/ajaxm.php?file=1', data: {action:'downprocess', sign:sign}});</script>
    """)

    def download_form(request):
        """表单使用静态页面数据和正确的 Referer。"""
        assert request.headers["Referer"] == base + "/fn123"
        assert parse_qs(request.content.decode())["sign"] == ["file-sign"]
        return httpx.Response(200, json={"zt": 1, "dom": "https://down.woozooo.com", "url": "gw1"})

    respx_mock.post(base + "/ajaxm.php").mock(side_effect=download_form)
    respx_mock.get("https://down.woozooo.com/file/gw1").respond(302, headers={"Location": "https://cdn.example.net/public"})
    parsed = await _parse(api, base + "/b1234")
    assert parsed["ok"] and parsed["items"][0]["id"] == base + "/bchild", parsed
    assert parsed["items"][1]["size_text"] == "1.2 MB" and parsed["items"][1]["size_bytes"] is None
    result = await _resolve(api, parsed, parsed["items"][1])
    assert result["ok"] and result["download_url"] == "https://cdn.example.net/public", result


@pytest.mark.asyncio
async def test_challenges_are_reported_without_followup_requests(api, respx_mock):
    """检测结构化人机验证、天翼验证码和蓝奏挑战页面。"""
    respx_mock.post("https://drive-pc.quark.cn/1/clouddrive/share/sharepage/token").respond(
        403, json={"code": "HUMAN_VERIFICATION_REQUIRED", "message": "verify"},
    )
    respx_mock.get("https://demo.lanzoui.com/a123").respond(200, html='<script>var arg1="verification";</script>')
    respx_mock.get("https://cloud.189.cn/api/open/share/getShareInfoByCodeV2.action").respond(
        200, json={"errorCode": "InvalidVerifyCode"},
    )
    for url in (_QUARK, "https://demo.lanzoui.com/a123", "https://cloud.189.cn/t/ALink"):
        result = await _parse(api, url)
        assert not result["ok"] and "验证码" in result["message"] and not result["requires_account"], result
    assert len(respx_mock.calls) == 3
    assert (await api.get(_CLOUD + "/history")).json() == {"items": []}


@pytest.mark.asyncio
async def test_github_contents_releases_and_mirror(api, respx_mock):
    """浏览 GitHub 默认分支和 Releases，并只镜像公开文件地址。"""
    repo = "https://github.com/octo/repo"
    base = _API_GH + "/repos/octo/repo"
    data = (await api.get("/api/settings")).json()
    assert (await api.put("/api/settings", json={**data, "cloud_github_mirror": "https://mirror.example/github/"})).is_success
    respx_mock.get(base).respond(200, json={"default_branch": "main", "full_name": "octo/repo", "private": False})
    respx_mock.get(base + "/contents").respond(
        200, json=[{"name": "音频", "path": "音频", "type": "dir"}],
    )
    respx_mock.get(base + "/contents/" + quote("音频")).respond(200, json=[
        {"name": "track.flac", "path": "音频/track.flac", "type": "file", "size": 4, "download_url": _RAW},
    ])
    respx_mock.get(base + "/releases").respond(200, json=[{"id": 10, "name": "首个版本", "tag_name": "v1"}])
    respx_mock.get(base + "/releases/10").respond(200, json={"id": 10, "name": "首个版本", "assets": [
        {"id": 22, "name": "bundle.zip", "size": 8, "browser_download_url": repo + "/releases/download/v1/bundle.zip"},
    ]})
    root = await _parse(api, repo)
    assert root["ok"], root
    contents = await _parse(api, repo, folder_id=root["items"][1]["id"], save_history=False)
    result = await _resolve(api, contents)
    assert result["download_url"] == "https://mirror.example/github/" + _RAW, result
    releases = await _parse(api, repo, folder_id=root["items"][0]["id"], save_history=False)
    assert releases["ok"] and releases["items"][0]["name"] == "首个版本", releases
    assets = await _parse(api, repo, folder_id=releases["items"][0]["id"], save_history=False)
    assert assets["ok"] and assets["breadcrumbs"][-1]["name"] == "首个版本", assets
    assert (await _resolve(api, assets))["download_url"].endswith("/releases/download/v1/bundle.zip")
    signed = _RAW + "?token=temporary"
    raw = await _parse(api, signed, save_history=False)
    assert (await _resolve(api, raw))["download_url"] == signed


@pytest.mark.asyncio
async def test_github_private_release_keeps_token_on_api(api, respx_mock):
    """GitHub 私有附件通过授权 API 换取直链，Token 留在 API 请求内。"""
    token = "fake-private-pat-48562"
    account = await _create_account(api, "github", token)
    base = _API_GH + "/repos/octo/private"
    repo = "https://github.com/octo/private/releases/tag/v2"
    respx_mock.get(base).respond(200, json={"full_name": "octo/private", "default_branch": "main", "private": True})
    respx_mock.get(base + "/releases/tags/v2").respond(200, json={
        "id": 3, "tag_name": "v2", "assets": [{"id": 4, "name": "file.txt", "size": 6}],
    })
    direct = "https://release-assets.githubusercontent.com/file?sig=short"
    request = respx_mock.get(base + "/releases/assets/4").respond(302, headers={"Location": direct})
    parsed = await _parse(api, repo, account_id=account["id"])
    assert parsed["ok"] and parsed["items"][0]["download_url"] is None, parsed
    result = await _resolve(api, parsed, account_id=account["id"])
    assert result["ok"] and result["download_url"] == direct and result["headers"] == {}, result
    assert request.calls.last.request.headers["Authorization"] == f"Bearer {token}"
    assert request.calls.last.request.headers["Accept"] == "application/octet-stream"


@pytest.mark.asyncio
async def test_github_branch_with_slashes(api, respx_mock):
    """仓库页面可定位带斜杠的分支并按分支读取文件内容。"""
    base = _API_GH + "/repos/octo/repo"
    respx_mock.get(base).respond(200, json={"default_branch": "main"})
    respx_mock.get(base + "/contents/export/report.txt").respond(404)
    contents = respx_mock.get(base + "/contents/report.txt").respond(200, json={
        "name": "report.txt", "path": "report.txt", "size": 14, "type": "file", "download_url": _RAW,
    })
    parsed = await _parse(api, "https://github.com/octo/repo/blob/feat/export/report.txt")
    assert parsed["ok"] and parsed["items"][0]["extra"]["ref"] == "feat/export", parsed
    assert contents.call_count == 1 and contents.calls.last.request.url.params["ref"] == "feat/export"


def _mock_empty_libraries(respx_mock):
    """为聚合公开资源接口的测试屏蔽其他免登录公开库的外部请求。"""
    respx_mock.get("https://archive.org/advancedsearch.php").respond(json={"response": {"docs": []}})
    respx_mock.get("https://huggingface.co/api/datasets").respond(json=[])
    respx_mock.get("https://huggingface.co/api/models").respond(json=[])
    respx_mock.put("https://modelscope.cn/api/v1/dolphin/models").respond(json={"Code": 200, "Data": {"Model": {"Models": []}}})
    respx_mock.get("https://api.github.com/search/repositories").respond(json={"items": []})
    respx_mock.get("https://gutendex.com/books/").respond(json={"results": []})
    respx_mock.get("https://openlibrary.org/search.json").respond(json={"docs": []})
    respx_mock.get("https://standardebooks.org/feeds/atom/new-releases").respond(text='<feed xmlns="http://www.w3.org/2005/Atom"></feed>')
    respx_mock.get("https://export.arxiv.org/api/query").respond(text='<feed xmlns="http://www.w3.org/2005/Atom"></feed>')
    respx_mock.get("https://commons.wikimedia.org/w/api.php").respond(json={"query": {"pages": {}}})
    respx_mock.get("https://api.openverse.org/v1/images/").respond(json={"results": []})
    respx_mock.get("https://search.f-droid.org/api/search_apps").respond(json={"apps": []})


@pytest.mark.asyncio
async def test_cloud_catalog_search_proxy_filter_and_stale_cache(api, respx_mock):
    """验证自定义公开资源服务地址、目录和推荐、平台筛选、封面代理与缓存回退。"""
    _mock_empty_libraries(respx_mock)
    settings = (await api.get("/api/settings")).json()
    origin = "https://resources.example.org/custom"
    assert (await api.put("/api/settings", json={**settings, "cloud_search_endpoint": origin + "/"})).is_success
    endpoint = origin + "/api/v1"
    hit = {"recommendation_id": 17, "title": "离线资料", "share_link": _QUARK, "cover_url": "https://img.example.com/c.jpg"}
    catalog = respx_mock.get(endpoint + "/resources/catalog").respond(
        200, json={"categories": [{"id": 8, "name": "资料", "resources": [hit]}]},
    )
    recommendations = respx_mock.get(endpoint + "/resources/recommendations").respond(
        200, json={"results": [{"id": "recommended", "title": "原声", "url": "https://fast.uc.cn/s/Music"}]},
    )
    response = (await api.get(_CLOUD + "/resources/catalog?refresh=true")).json()
    assert response["popular"][0]["platform"] == "uc" and response["categories"][0]["id"] == "8", response
    assert catalog.calls.last.request.url.params["refresh_section"] == "popular"
    assert recommendations.calls.last.request.url.params["refresh"] == "1"
    cover = urlsplit(response["categories"][0]["items"][0]["cover_url"])
    assert cover.netloc == "sidecar" and cover.path == "/api/proxy/image"
    assert parse_qs(cover.query) == {"url": [hit["cover_url"]], "token": [_TOKEN]}
    search = respx_mock.get(endpoint + "/search").respond(200, json={"success": True, "results": [
        {"id": 27, "title": "多来源", "links": [
            {"url": _QUARK, "cloud_name": "夸克网盘"},
            {"url": "https://pan.baidu.com/s/1Baidu123?pwd=ABCD", "cloud_name": "百度"},
        ]},
        ["legacy", "旧版", "https://drive.uc.cn/s/Old1", "UC网盘", "2024-01-01"],
        {"title": "无效数据", "url": "file:///tmp/file"},
    ]})
    query = _CLOUD + "/resources/search?q=资料&platform=baidu"
    live = (await api.get(query)).json()
    assert live["total"] == 1 and live["items"][0]["passcode"] == "ABCD", live
    assert search.calls.last.request.url.params["keyword"] == "资料"
    assert (await api.get(query)).json() == live and search.call_count == 1
    search.respond(403, json={"code": "HUMAN_VERIFICATION_REQUIRED"})
    cached = (await api.get(query + "&refresh=true")).json()
    assert cached["is_fallback"] and cached["items"] == live["items"] and "人机校验" in cached["message"], cached
    assert search.call_count == 2


@pytest.mark.asyncio
async def test_cloud_resources_compatibility_endpoints(api, respx_mock):
    """分类接口缺失时用推荐，旧版搜索路径缺失时读取官方事件流。"""
    _mock_empty_libraries(respx_mock)
    base = "https://pan.dr7786.top/api/v1"
    respx_mock.get(base + "/resources/catalog").respond(404)
    respx_mock.get(base + "/resources/recommendations").respond(
        200, json={"results": [["legacy", "目录", "https://drive.uc.cn/s/Old1", "UC网盘"]]},
    )
    catalog = (await api.get(_CLOUD + "/resources/catalog")).json()
    assert catalog["is_fallback"] and catalog["popular"][0]["title"] == "目录", catalog
    respx_mock.get(base + "/search").respond(405)
    event = {"type": "complete", "results": [{"name": "流式结果", "url": _QUARK}]}
    respx_mock.get(base + "/search/stream").respond(
        200, text=f"event: complete\ndata: {json.dumps(event)}\n\n", headers={"Content-Type": "text/event-stream"},
    )
    results = (await api.get(_CLOUD + "/resources/search?q=目录")).json()
    assert results["total"] == 1 and results["items"][0]["title"] == "流式结果", results


@pytest.mark.asyncio
async def test_account_crud_and_atomic_defaults(api, respx_mock):
    """并发设置账号默认值、保留空凭证编辑并验证实际 Token。"""
    credentials = ("gh-offline-first-1234", "gh-offline-second-5678")
    first, second = await asyncio.gather(
        _create_account(api, "github", credentials[0], name="第一个", default=True),
        _create_account(api, "github", credentials[1], name="第二个", default=True),
    )
    before = (await api.get(_CLOUD + "/accounts")).json()["items"]
    assert sum(item["is_default"] for item in before) == 1
    patch = await api.patch(_CLOUD + f"/accounts/{first['id']}", json={
        "name": "新名称", "credential": "", "is_default": True,
    })
    assert patch.status_code == 200 and patch.json()["name"] == "新名称"
    after = await api.get(_CLOUD + "/accounts")
    assert all(value not in after.text for value in credentials)
    assert [item["id"] for item in after.json()["items"] if item["is_default"]] == [first["id"]]
    platforms = (await api.get(_CLOUD + "/platforms")).json()["platforms"]
    assert next(row for row in platforms if row["key"] == "github")["account_count"] == 2

    def profile(request):
        """只有数据库中保存的原始 GitHub Token 通过验证。"""
        if request.headers["Authorization"] == f"Bearer {credentials[0]}":
            return httpx.Response(200, json={"login": "offline-user", "id": 3})
        return httpx.Response(401, json={"message": "Bad credentials"})

    respx_mock.get(_API_GH + "/user").mock(side_effect=profile)
    connected = (await api.post(_CLOUD + f"/accounts/{first['id']}/test")).json()
    failed = (await api.post(_CLOUD + f"/accounts/{second['id']}/test")).json()
    assert connected["ok"] and connected["connected"] and connected["account_info"] == "offline-user"
    assert not failed["ok"] and not failed["connected"] and failed["account_info"] is None
    replacement = await api.patch(_CLOUD + f"/accounts/{second['id']}", json={"credential": credentials[0]})
    assert replacement.is_success and credentials[0] not in replacement.text
    assert (await api.post(_CLOUD + f"/accounts/{second['id']}/test")).json()["connected"]
    invalid = await _parse(api, _QUARK, account_id=first["id"])
    assert not invalid["ok"] and "匹配" in invalid["message"]
    assert (await api.delete(_CLOUD + f"/accounts/{second['id']}")).json() == {"ok": True}
    assert (await api.post(_CLOUD + f"/accounts/{second['id']}/test")).status_code == 404


@pytest.mark.asyncio
async def test_cloud_login_verifies_before_switching_default_and_reuses_receipt(api, respx_mock):
    """未登录、断网及重复点击均保留正确的默认账号，并只返回脱敏信息。"""
    original = await _create_account(api, "quark", "original-session", default=True)
    payload = {"platform": "quark", "credential": "example-session", "is_default": True, "login_id": str(uuid4())}
    login = _CLOUD + "/accounts/login"
    probe = respx_mock.get("https://drive-pc.quark.cn/1/clouddrive/member")
    probe.respond(200, json={"code": 0, "data": {}})
    assert (await api.post(login, json=payload)).status_code == 422
    probe.side_effect = httpx.ConnectError("offline")
    assert (await api.post(login, json=payload)).status_code == 502
    assert (await api.get(_CLOUD + "/accounts")).json()["items"] == [original]

    probe.respond(200, json={"code": 0, "data": {"uid": "10000", "nickname": "工作账号"}})
    first, repeat = await asyncio.gather(api.post(login, json=payload), api.post(login, json=payload))
    assert first.status_code == repeat.status_code == 200
    assert first.json() == repeat.json()
    assert first.json()["name"] == "工作账号" and first.json()["is_default"]
    assert payload["credential"] not in first.text and "credential" not in first.json()
    accounts = (await api.get(_CLOUD + "/accounts")).json()["items"]
    assert len(accounts) == 2 and [item["id"] for item in accounts if item["is_default"]] == [first.json()["id"]]

    await api.patch(_CLOUD + "/accounts/" + original["id"], json={"is_default": True})
    prior_calls = probe.call_count
    replay = await api.post(login, json=payload)
    assert replay.json()["id"] == first.json()["id"] and not replay.json()["is_default"]
    assert probe.call_count == prior_calls
    assert (await api.post(login, json={**payload, "platform": "uc"})).status_code == 409
    assert (await api.post(login, json={**payload, "platform": "huggingface"})).status_code == 422


_WIN_CRYPTO = pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows CNG")


@pytest.mark.asyncio
@pytest.mark.parametrize(("platform", "method", "endpoint", "profile"), [
    ("quark", "GET", "https://drive-pc.quark.cn/1/clouddrive/member", {"status": 200, "data": {"nickname": "测试用户"}}),
    ("uc", "GET", "https://pc-api.uc.cn/1/clouddrive/member", {"code": 0, "data": {"nickname": "测试用户"}}),
    ("baidu", "GET", "https://pan.baidu.com/rest/2.0/xpan/nas", {"errno": 0, "netdisk_name": "测试用户"}),
    ("aliyun", "POST", "https://user.aliyundrive.com/v2/user/get", {"nick_name": "测试用户"}),
    ("pan123", "GET", "https://yun.123pan.cn/b/api/user/info", {"code": 0, "data": {"Nickname": "测试用户"}}),
    ("tianyi", "GET", "https://cloud.189.cn/api/open/user/getUserInfoForPortal.action", {"nickname": "测试用户"}),
    ("lanzou", "POST", "https://pc.woozooo.com/doupload.php", {"zt": 2}),
    ("xunlei", "GET", "https://api-pan.xunlei.com/drive/v1/about", {"quota": {"limit": 912}}),
    ("pan115", "GET", "https://my.115.com/", {"state": True, "data": {"user_name": "测试用户"}}),
    ("c139", "POST", "https://user-njs.yun.139.com/user/disk/quota/detail", {"data": {"diskSize": 1024}}),
    pytest.param("wopan", "POST", "https://panservice.mail.wo.cn/api-user/dispatcher",
                 {"STATUS": 200, "RSP": {"RSP_CODE": "0000", "DATA": {"userName": "测试用户"}}}, marks=_WIN_CRYPTO),
    ("ctfile", "POST", "https://rest.ctfile.com/v1/user/info/profile", {"code": 200, "data": {"username": "测试用户"}}),
    pytest.param("feijipan", "GET", "https://api.feijipan.com/app/user/account/map",
                 {"code": 200, "data": {"map": {"account": "测试用户"}}}, marks=_WIN_CRYPTO),
    ("pikpak", "GET", "https://user.mypikpak.com/v1/user/me", {"sub": "user1", "name": "测试用户"}),
    ("guangya", "GET", "https://account.guangyapan.com/v1/user/me", {"user_id": "user1", "nickname": "测试用户"}),
    pytest.param("ilanzou", "GET", "https://apis.ilanzou.com/proved/user/account/map",
                 {"code": 200, "data": {"map": {"account": "测试用户"}}}, marks=_WIN_CRYPTO),
    ("weiyun", "POST", "https://www.weiyun.com/webapp/json/weiyunQdiskClient/DiskUserInfoGet", {
        "ret": 0, "data": {"rsp_body": {"RspMsg_body": {".weiyun.DiskUserInfoGetMsgRsp_body": {"nick_name": "测试用户"}}}},
    }),
    ("github", "GET", "https://api.github.com/user", {"login": "offline-user"}),
])
async def test_platform_account_probes(api, respx_mock, platform, method, endpoint, profile):
    """每个平台都用原生接口检测账号，纯模拟 HTTP 请求。"""
    credential = "offline-test-credential-0001"
    account = await _create_account(api, platform, credential)
    upstream = respx_mock.request(method, endpoint).respond(200, json=profile)
    result = (await api.post(_CLOUD + f"/accounts/{account['id']}/test")).json()
    assert result["ok"] and result["connected"] and result["account_info"] and upstream.called, result
    request = upstream.calls.last.request
    if platform == "wopan":
        value = json.loads(request.content)
        cipher = base64.b64decode(value["body"]["param"])
        assert json.loads(aes(cipher, b"iELf0UL07o6I8eRK", iv=b"wNSOYIB1k1DjY5lA", decrypt=True)) == {
            "accessToken": credential,
        }
    if platform in {"feijipan", "ilanzou"}:
        assert request.url.params["appToken"] == credential and len(request.url.params["timestamp"]) == 32
    assert credential not in json.dumps(result)


@_WIN_CRYPTO
def test_native_aes_matches_standard_vector():
    """校验 Windows AES 封装的分组密码输出和还原。"""
    key = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    block = bytes.fromhex("00112233445566778899aabbccddeeff")
    ciphertext = aes(block, key)
    assert ciphertext[:16].hex() == "69c4e0d86a7b0430d8cdb78070b4c55a"
    assert aes(ciphertext, key, decrypt=True) == block


@pytest.mark.asyncio
async def test_cloud_settings_favorites_history_and_restart(config):
    """旧版设置兼容，收藏与历史跨重启保留，历史物理删除超出 50 条的记录。"""
    assert AppSettings.model_validate({"theme": "light"}).cloud_auto_sniff is True
    db = Database(config.db_path)
    await db.open()
    try:
        for index in range(52):
            await db.insert_cloud_history(CloudHistoryEntry(
                id=f"old-{index}", title=f"旧解析 {index}", platform="github", url=_RAW,
                parsed_at=datetime.now(UTC),
            ))
        async with db.connection.execute("SELECT COUNT(*) FROM cloud_history") as cursor:
            assert (await cursor.fetchone())[0] == 50
    finally:
        await db.close()
    async with open_api(config) as client:
        favorite = (await client.post(_CLOUD + "/favorites", json={
            "title": "收藏样例", "platform": "quark", "url": _QUARK + "?pwd=A1BC",
        })).json()
        assert favorite["passcode"] == "A1BC"
        assert (await _parse(client, _RAW))["ok"]
        assert (await _parse(client, _RAW + " ?pwd=XY12", save_history=False))["ok"]
        await _create_account(client, "github", "offline-test-persistent-token")
    async with open_api(config) as client:
        assert (await client.get(_CLOUD + "/favorites")).json() == {"items": [favorite]}
        history = (await client.get(_CLOUD + "/history")).json()["items"]
        assert len(history) == 50 and history[0]["title"] == "track.flac" and history[-1]["id"] == "old-3"
        assert history[0]["parsed_at"]
        assert len((await client.get(_CLOUD + "/accounts")).json()["items"]) == 1
        assert (await client.delete(_CLOUD + "/favorites/" + favorite["id"])).json() == {"ok": True}
        assert (await client.delete(_CLOUD + "/history")).json() == {"ok": True}
        assert (await client.get(_CLOUD + "/history")).json() == {"items": []}


async def _wait_task(api, task_id):
    """等待现有任务接口返回最终下载状态。"""
    async with asyncio.timeout(5):
        while True:
            tasks = (await api.get("/api/tasks")).json()["tasks"]
            task = next(task for task in tasks if task["id"] == task_id)
            if task["status"] in {"completed", "failed"}:
                return task
            await asyncio.sleep(0.03)


@pytest.mark.asyncio
@pytest.mark.parametrize("tree", [False, True])
async def test_resolved_headers_reach_http_tree_tasks(api, config, respx_mock, tree):
    """经任务接口下载直链，按单文件或节点影响实际 HTTP 请求头。"""
    download_dir = config.data_dir / "downloads"
    settings = (await api.get("/api/settings")).json()
    assert (await api.put("/api/settings", json={**settings, "download_dir": str(download_dir)})).is_success
    remote = "https://cdn.example.net/signed"
    headers = {"Referer": "https://share.example/", "User-Agent": "offline-browser", "Cookie": "sess=offline"}
    resolved = (await api.post(_CLOUD + "/resolve-download", json={
        "platform": "quark", "share_url": _QUARK, "item": {
            "id": "downloadable", "name": "测试文件.bin", "is_dir": False, "size_bytes": 4,
            "download_url": remote, "headers": headers,
        },
    })).json()
    assert resolved["ok"] and resolved["headers"] == headers

    def download(request):
        """记录实际网络请求，校验节点覆盖和续传相关头。"""
        assert request.headers["Referer"] == headers["Referer"]
        assert request.headers["User-Agent"] == headers["User-Agent"]
        assert request.headers["Cookie"] == headers["Cookie"]
        assert request.headers["Accept-Encoding"] == "identity" and "Range" not in request.headers
        return httpx.Response(200, content=b"data", headers={"Content-Type": "application/octet-stream"})

    upstream = respx_mock.get(remote).mock(side_effect=download)
    payload = {"url": resolved["download_url"], "size_bytes": 4}
    if tree:
        payload["headers"] = {"referer": "https://defaults.example/", "cookie": headers["Cookie"]}
        payload["files"] = [{
            "url": remote, "path": "目录/测试文件.bin", "size_bytes": 4,
            "headers": {"referer": headers["Referer"], "User-Agent": headers["User-Agent"], "range": "bytes=33-"},
        }]
    else:
        payload["headers"] = {**headers, "accept-encoding": "gzip"}
        payload["filename"] = resolved["filename"]
    response = await api.post("/api/tasks", json={
        "title": "文析 HTTP 下载", "category": "cloud", "provider": "quark", "engine": "http_tree", "payload": payload,
    })
    assert response.is_success, response.text
    task = await _wait_task(api, response.json()["id"])
    assert task["status"] == "completed" and upstream.called, task
    output = Path(task["save_path"])
    assert output.is_relative_to(download_dir) and output.name == "测试文件.bin" and output.read_bytes() == b"data"
    if tree:
        assert output.parent.name == "目录"


@pytest.mark.asyncio
async def test_cloud_share_tree_preserves_nested_paths(api, config, respx_mock):
    """一次网盘任务归档不同目录的同名文件，保留相对路径和子文件进度。"""
    root = config.data_dir / "downloads"
    (await api.put("/api/settings", json={"download_dir": str(root)})).raise_for_status()
    paths = ["资料/第一章/说明.txt", "资料/第二章/说明.txt", "说明.txt"]
    files = []
    for index, path in enumerate(paths):
        url = f"https://cdn.example.net/docs/{index}"
        respx_mock.get(url).respond(200, content=str(index).encode())
        files.append({"id": str(index), "path": path, "url": url, "size_bytes": 1})

    response = await api.post("/api/tasks", json={
        "title": "文档合集", "category": "cloud", "provider": "quark", "engine": "http_tree",
        "payload": {"share_url": _QUARK, "files": files}, "options": {"selected_files": paths},
    })
    task = await _wait_task(api, response.raise_for_status().json()["id"])
    assert task["status"] == "completed", task.get("error_message")
    folder = Path(task["save_path"])
    assert folder.is_relative_to(root / "Cloud" / "quark")
    assert [(folder / path).read_bytes() for path in paths] == [b"0", b"1", b"2"]
    assert [item["name"] for item in task["sub_files"]] == paths


@pytest.mark.asyncio
async def test_cloud_tasks_keep_independent_files_with_the_same_name(api, config, respx_mock):
    """两个同名网盘文件来自不同分享，均能完成归档并保留各自内容。"""
    root = config.data_dir / "downloads"
    (await api.put("/api/settings", json={"download_dir": str(root)})).raise_for_status()
    paths = []
    for index, content in enumerate([b"first document", b"second document"]):
        url = f"https://cdn.example.net/share-{index}/README"
        respx_mock.get(url).respond(200, content=content)
        task = (await api.post("/api/tasks", json={
            "title": "README", "category": "cloud", "provider": "github", "engine": "http_tree",
            "payload": {"url": url, "filename": "README"},
        })).raise_for_status().json()
        done = await _wait_task(api, task["id"])
        assert done["status"] == "completed", done.get("error_message")
        paths.append(Path(done["save_path"]))
    assert [path.read_bytes() for path in paths] == [b"first document", b"second document"]
    assert all(path.is_relative_to(root / "Cloud" / "github") for path in paths)


@pytest.mark.asyncio
async def test_public_cloud_url_queues_through_aria2(api, config, respx_mock):
    """通过既有 aria2 RPC 任务入口下载公开的 GitHub 文件直链。"""
    settings = (await api.get("/api/settings")).json()
    output = config.data_dir / "aria2-downloads"
    assert (await api.put("/api/settings", json={**settings, "download_dir": str(output)})).is_success
    filename: Path | None = None

    def rpc(request):
        """模拟 aria2 接收直链、保存文件并上报完成。"""
        nonlocal filename
        value = json.loads(request.content)
        method, parameters = value["method"], value["params"]
        if method == "aria2.getVersion":
            return httpx.Response(200, json={"result": {"version": "1.37.0"}})
        if method == "aria2.tellStatus":
            if filename is None:
                return httpx.Response(200, json={"error": {"code": 1, "message": "GID not found"}})
            return httpx.Response(200, json={"result": {
                "status": "complete", "totalLength": "4", "completedLength": "4", "downloadSpeed": "0",
                "dir": str(filename.parent), "files": [{"path": str(filename)}],
            }})
        assert method == "aria2.addUri" and parameters[0] == [_RAW]
        filename = Path(parameters[1]["dir"]) / "track.flac"
        assert filename.is_relative_to(output)
        filename.write_bytes(b"data")
        return httpx.Response(200, json={"result": parameters[1]["gid"]})

    upstream = respx_mock.post(settings["aria2_rpc_url"]).mock(side_effect=rpc)
    parsed = await _parse(api, _RAW, save_history=False)
    direct = await _resolve(api, parsed)
    assert direct["ok"] and not direct["headers"]
    response = await api.post("/api/tasks", json={
        "title": direct["filename"], "category": "cloud", "provider": "github", "engine": "aria2",
        "payload": {"url": direct["download_url"]},
    })
    assert response.is_success, response.text
    task = await _wait_task(api, response.json()["id"])
    assert task["status"] == "completed" and filename is not None and filename.read_bytes() == b"data", task
    assert upstream.call_count >= 3


@pytest.mark.asyncio
async def test_cloud_task_encrypts_headers_and_resolves_runtime_auth(api, config, respx_mock, monkeypatch):
    """P1-01 & P2-02：任务敏感请求头密文落盘，且标记 requires_runtime_auth 时下载前运行时重解析。"""
    from types import SimpleNamespace

    download_dir = config.data_dir / "downloads"
    (await api.put("/api/settings", json={"download_dir": str(download_dir)})).raise_for_status()
    acc = (await api.post("/api/cloud/accounts", json={
        "platform": "quark", "name": "工作号", "credential": "secret-cookie-value", "is_default": True,
    })).raise_for_status().json()

    seen_auth: list[str] = []

    class FakeDriver:
        def __init__(self, client, cred):
            self.cred = cred

        async def resolve(self, link, item):
            return SimpleNamespace(
                ok=True, download_url="https://cdn.example.net/runtime-fresh",
                headers={"Cookie": self.cred, "Authorization": "Bearer rt-token"},
            )

    monkeypatch.setitem(
        __import__("app.engines.http_tree_engine", fromlist=["_CLOUD_DRIVERS"])._CLOUD_DRIVERS,
        "quark", FakeDriver,
    )

    def serve(request):
        seen_auth.append(request.headers.get("Cookie", "") + "|" + request.headers.get("Authorization", ""))
        return httpx.Response(200, content=b"runtime-ok")

    respx_mock.get("https://cdn.example.net/runtime-fresh").mock(side_effect=serve)
    response = await api.post("/api/tasks", json={
        "title": "运行时鉴权文件.bin",
        "category": "cloud",
        "provider": "quark",
        "engine": "http_tree",
        "payload": {
            "share_url": _QUARK,
            "account_id": acc["id"],
            "files": [{
                "id": "f-rt-1",
                "path": "运行时鉴权文件.bin",
                "url": "https://cdn.example.net/stale",
                "headers": {"Cookie": "should-be-encrypted-if-sent", "Referer": "https://share.example/"},
                "requires_runtime_auth": True,
            }],
        },
    })
    assert response.is_success, response.text
    task = await _wait_task(api, response.json()["id"])
    assert task["status"] == "completed", task
    assert seen_auth == ["secret-cookie-value|Bearer rt-token"]
    if sys.platform == "win32":
        db_bytes = config.db_path.read_bytes()
        assert b"should-be-encrypted-if-sent" not in db_bytes
        assert b"secret-cookie-value" not in db_bytes


@pytest.mark.asyncio
async def test_cloud_task_encrypts_extra_tokens_passcode_and_blocks_cross_platform(api, config, respx_mock, monkeypatch):
    """P1-01 & 跨平台隔离：extra 令牌、passcode 及嵌套 item.headers 均加密落盘；跨平台分享拒绝重解析。"""
    from types import SimpleNamespace

    download_dir = config.data_dir / "downloads"
    (await api.put("/api/settings", json={"download_dir": str(download_dir)})).raise_for_status()
    acc_quark = (await api.post("/api/cloud/accounts", json={
        "platform": "quark", "name": "夸克账号", "credential": "quark-secret-cred", "is_default": True,
    })).raise_for_status().json()

    resp = await api.post("/api/tasks", json={
        "title": "加密令牌文件.bin",
        "category": "cloud",
        "provider": "quark",
        "engine": "http_tree",
        "payload": {
            "share_url": _QUARK,
            "passcode": "9988",
            "account_id": acc_quark["id"],
            "extra": {"stoken": "stoken-plain-abc"},
            "files": [{
                "id": "f-tok-1",
                "path": "加密令牌文件.bin",
                "url": "https://cdn.example.net/ok.bin",
                "extra": {"fid_token": "fidtok-xyz"},
                "item": {"id": "f-tok-1", "name": "f", "is_dir": False, "headers": {"Cookie": "nested-ck"}},
            }],
        },
    })
    assert resp.is_success, resp.text
    tid = resp.json()["id"]
    if sys.platform == "win32":
        db_bytes = config.db_path.read_bytes()
        for leak in (b"9988", b"stoken-plain-abc", b"fidtok-xyz", b"nested-ck"):
            assert leak not in db_bytes

    # 跨平台混用（task.provider="baidu" 却提交夸克分享链接）拒绝重解析并绝不向错误 Driver 传夸克凭证
    called_driver = False

    class BadBaiduDriver:
        def __init__(self, client, cred):
            nonlocal called_driver
            called_driver = True

    monkeypatch.setitem(
        __import__("app.engines.http_tree_engine", fromlist=["_CLOUD_DRIVERS"])._CLOUD_DRIVERS,
        "baidu", BadBaiduDriver,
    )
    respx_mock.get("https://cdn.example.net/expired-cross").respond(403, headers={"Content-Type": "text/html"}, text="<html>403</html>")
    cross = await api.post("/api/tasks", json={
        "title": "跨平台测试.mp4",
        "category": "cloud",
        "provider": "baidu",
        "engine": "http_tree",
        "payload": {
            "share_url": _QUARK,
            "account_id": acc_quark["id"],
            "files": [{"id": "c1", "path": "跨平台测试.mp4", "url": "https://cdn.example.net/expired-cross", "requires_runtime_auth": True}],
        },
    })
    assert cross.is_success
    failed_cross = await _wait_task(api, cross.json()["id"])
    assert failed_cross["status"] == "failed" and not called_driver

    # 同平台 HTML 403 响应会先触发网盘重解析而非提前被 validate_download_response 阻断
    class GoodQuarkDriver:
        def __init__(self, client, cred):
            self.cred = cred

        async def resolve(self, link, item):
            return SimpleNamespace(ok=True, download_url="https://cdn.example.net/fresh-video.mp4", headers={"Cookie": self.cred})

    monkeypatch.setitem(
        __import__("app.engines.http_tree_engine", fromlist=["_CLOUD_DRIVERS"])._CLOUD_DRIVERS,
        "quark", GoodQuarkDriver,
    )
    respx_mock.get("https://cdn.example.net/html-403.mp4").respond(403, headers={"Content-Type": "text/html"}, text="<html>expired</html>")
    respx_mock.get("https://cdn.example.net/fresh-video.mp4").respond(200, content=b"mp4data")
    html403 = await api.post("/api/tasks", json={
        "title": "重解析视频.mp4",
        "category": "cloud",
        "provider": "quark",
        "engine": "http_tree",
        "payload": {
            "share_url": _QUARK,
            "account_id": acc_quark["id"],
            "files": [{"id": "q1", "path": "重解析视频.mp4", "url": "https://cdn.example.net/html-403.mp4"}],
        },
    })
    assert html403.is_success
    done_html = await _wait_task(api, html403.json()["id"])
    assert done_html["status"] == "completed", done_html
    assert tid

    # share_url 内含 ?pwd=、带签名下载链接与 options.passcode / options.subtitle.download_url 均加密落盘
    signed_resp = await api.post("/api/tasks", json={
        "title": "签名直链.bin",
        "category": "cloud",
        "provider": "quark",
        "engine": "http_tree",
        "payload": {
            "share_url": f"{_QUARK}?pwd=4321",
            "files": [{"id": "s1", "path": "签名直链.bin", "url": "https://cdn.example.net/f.bin?x-oss-signature=OSSSIG9&X-Amz-Signature=SIGSECRET9"}],
        },
        "options": {"passcode": "7788", "subtitle": {"download_url": "https://sub.example/s.ass?token=SUBTOK5"}},
    })
    assert signed_resp.is_success
    if sys.platform == "win32":
        db_bytes = config.db_path.read_bytes()
        for leak in (b"pwd=4321", b"OSSSIG9", b"SIGSECRET9", b"7788", b"SUBTOK5"):
            assert leak not in db_bytes

    # 账号平台错配（夸克任务绑定百度账号 ID）必须拒绝重解析，不得以空凭证继续调用夸克驱动
    acc_baidu = (await api.post("/api/cloud/accounts", json={
        "platform": "baidu", "name": "百度账号", "credential": "baidu-cred", "is_default": True,
    })).raise_for_status().json()
    quark_driver_called = False

    class GuardedQuarkDriver:
        def __init__(self, client, cred):
            nonlocal quark_driver_called
            quark_driver_called = True

    monkeypatch.setitem(
        __import__("app.engines.http_tree_engine", fromlist=["_CLOUD_DRIVERS"])._CLOUD_DRIVERS,
        "quark", GuardedQuarkDriver,
    )
    respx_mock.get("https://cdn.example.net/mismatch-acct.mp4").respond(403, headers={"Content-Type": "text/html"}, text="<html>403</html>")
    mismatch = await api.post("/api/tasks", json={
        "title": "账号错配.mp4",
        "category": "cloud",
        "provider": "quark",
        "engine": "http_tree",
        "payload": {
            "share_url": _QUARK,
            "account_id": acc_baidu["id"],
            "files": [{"id": "m1", "path": "账号错配.mp4", "url": "https://cdn.example.net/mismatch-acct.mp4"}],
        },
    })
    assert mismatch.is_success
    failed_mismatch = await _wait_task(api, mismatch.json()["id"])
    assert failed_mismatch["status"] == "failed" and not quark_driver_called
