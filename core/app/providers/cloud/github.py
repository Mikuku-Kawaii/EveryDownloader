"""通过 GitHub REST API 浏览仓库、文件和 Releases。"""

import re
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

import httpx

from app.core.models import (
    AppSettings, CloudBreadcrumb, CloudFileEntry, CloudResolveResponse, CloudResourceHit, ExtractedCloudLink,
)
from app.providers import build_http_client
from app.providers.cloud.link_parser import GitHubAddress, github_address, http_url
from app.providers.cloud.platforms import PLATFORMS
from app.providers.cloud.transport import (
    CloudError, CloudListing, JsonObject, bearer_headers, check_http, download_result, file_entry, obj, rows, string,
)

_API = "https://api.github.com"
_PUBLIC_FILE_HOSTS = {"github.com", "www.github.com", "raw.githubusercontent.com", "codeload.github.com"}
_DOWNLOAD_HOSTS = _PUBLIC_FILE_HOSTS | {"release-assets.githubusercontent.com", "objects.githubusercontent.com",
                                      "github-releases.githubusercontent.com", "api.github.com"}
_SIGNED_QUERY_KEYS = {"token", "signature", "x-amz-signature", "x-amz-credential"}


def github_download_url(url: str, mirror: str, headers: dict[str, str]) -> str:
    """只对无登录头及签名的 GitHub 文件地址应用用户配置的镜像。"""
    address = http_url(mirror.strip())
    if not address:
        return url
    parts, mirror_parts = urlsplit(url), urlsplit(address)
    if (
        parts.hostname not in _PUBLIC_FILE_HOSTS or mirror_parts.query or mirror_parts.fragment
        or any(name.lower() in {"authorization", "cookie"} for name in headers)
        or _SIGNED_QUERY_KEYS.intersection(key.lower() for key in parse_qs(parts.query))
    ):
        return url
    return address.rstrip("/") + "/" + url


def _valid_path(value: str) -> bool:
    """校验仓库中的相对路径，允许文件名中的空格和 Unicode。"""
    return not value or not re.search(r"[\\\x00-\x1f\x7f]", value) and all(
        part not in {"", ".", ".."} for part in value.split("/")
    )


class GitHubDriver:
    """浏览公开或经 Token 授权的仓库，按需获取文件或附件直链。"""

    def __init__(self, client: httpx.AsyncClient, credential: str) -> None:
        """将访问令牌限制在 GitHub 官方 REST API。"""
        self.client = client
        self.headers = {"Accept": "application/vnd.github+json", **bearer_headers(credential)}

    async def _get(self, path: str, params: JsonObject | None = None) -> httpx.Response:
        """读取 GitHub API，仅允许同一 API 主机上的仓库跳转。"""
        url = _API + path
        for _ in range(4):
            response = await self.client.get(url, params=params, headers=self.headers, follow_redirects=False)
            if not response.is_redirect:
                check_http(response)
                return response
            target = http_url(urljoin(url, response.headers.get("location", "")))
            if not target or urlsplit(target).netloc != "api.github.com" or urlsplit(target).scheme != "https":
                break
            url, params = target, None
        raise CloudError("GitHub 仓库跳转地址不可用，请重新打开链接。")

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        """读取 GitHub 返回的对象或列表。"""
        try:
            return response.json()
        except ValueError:
            raise CloudError("GitHub 返回的仓库数据格式异常，请稍后重试。") from None

    async def _pages(self, path: str) -> list[JsonObject]:
        """跟随 GitHub 的分页提示读取发布版本、附件或仓库。"""
        result: list[JsonObject] = []
        for page in range(1, 101):
            response = await self._get(path, {"per_page": 100, "page": page})
            result.extend(rows(self._json(response)))
            if "next" not in response.links:
                return result
        raise CloudError("GitHub 目录页数过多，请从具体仓库或版本链接打开。")

    @staticmethod
    def _base(location: GitHubAddress) -> str:
        """构造经过校验的仓库 API 路径。"""
        return f"/repos/{location.owner}/{location.repo}"

    async def _contents(self, base: str, ref: str, path: str) -> list[JsonObject] | JsonObject:
        """在指定分支、提交或标签下读取仓库目录和文件。"""
        if not _valid_path(path) or not _valid_path(ref):
            raise CloudError("GitHub 文件路径或分支无效，请重新打开仓库。")
        suffix = "/" + quote(path, safe="/") if path else ""
        result = self._json(await self._get(base + "/contents" + suffix, {"ref": ref} if ref else None))
        return rows(result) if isinstance(result, list) else obj(result)

    async def _find_ref(
        self, base: str, tail: tuple[str, ...],
    ) -> tuple[str, str, list[JsonObject] | JsonObject]:
        """定位含斜杠的分支或标签，匹配 GitHub 页面中的真实文件路径。"""
        if tail[:2] in (("refs", "heads"), ("refs", "tags")):
            tail = tail[2:]
        for length in range(1, len(tail) + 1):
            ref, path = "/".join(tail[:length]), "/".join(tail[length:])
            try:
                data = await self._contents(base, ref, path)
                return ref, path, data
            except CloudError as error:
                if error.status != 404 or length == len(tail):
                    raise
        raise CloudError("GitHub 链接缺少有效的分支或文件路径。")

    @staticmethod
    def _asset(row: JsonObject, private: bool, repo: str) -> CloudFileEntry:
        """转换 Release 附件，私有附件通过 API 另行取链。"""
        return file_entry(
            string(row, "id"), string(row, "name"), False, row.get("size"), row.get("updated_at"),
            download_url="" if private else string(row, "browser_download_url"),
            extra={"repo": repo, "asset": True},
        )

    async def _releases(
        self, location: GitHubAddress, folder: str, title: str, private: bool,
    ) -> CloudListing:
        """浏览发布版本、指定版本的附件或单个附件链接。"""
        base = self._base(location) + "/releases"
        tail = location.tail
        root = "releases" if location.route == "releases" else "code:"
        repo = f"{location.owner}/{location.repo}"
        if folder and folder not in {"releases", "code:"}:
            release_id = folder.removeprefix("release:")
            if not folder.startswith("release:") or not re.fullmatch(r"[1-9][0-9]*", release_id):
                raise CloudError("GitHub Releases 目录无效，请重新打开仓库。")
            release = obj(self._json(await self._get(f"{base}/{release_id}")))
        elif tail and not folder:
            tag = "/".join(tail[1:-1] if tail[0] == "download" else tail[1:])
            endpoint = "/latest" if tail[0] == "latest" else "/tags/" + quote(tag, safe="")
            release = obj(self._json(await self._get(base + endpoint)))
        else:
            items = [
                file_entry(
                    "release:" + string(row, "id"), string(row, "name", "tag_name"), True,
                    updated=row.get("published_at"),
                ) for row in await self._pages(base) if string(row, "id") and string(row, "name", "tag_name")
            ]
            return CloudListing(title, root, "releases", items, folder_name="Releases")
        release_id = string(release, "id")
        if not re.fullmatch(r"[1-9][0-9]*", release_id):
            raise CloudError("GitHub 未返回有效的 Release 编号。")
        name = string(release, "name", "tag_name") or f"Release {release_id}"
        raw = release.get("assets")
        if not isinstance(raw, list) or len(raw) >= 100:
            raw = await self._pages(f"{base}/{release_id}/assets")
        items = [self._asset(row, private, repo) for row in rows(raw)]
        if tail and not folder and (tail[0] == "download" or tail[:2] == ("latest", "download")):
            items = [item for item in items if item.name == tail[-1]]
            if not items:
                raise CloudError("GitHub 版本中找不到该附件，请检查链接。")
        crumbs = [
            CloudBreadcrumb(id="code:", name=title),
            CloudBreadcrumb(id="releases", name="Releases"),
            CloudBreadcrumb(id="release:" + release_id, name=name),
        ]
        return CloudListing(title, root, "release:" + release_id, items, crumbs if root == "code:" else crumbs[1:])

    async def _repository(self, location: GitHubAddress, folder: str) -> CloudListing:
        """打开 GitHub 代码树或仓库的 Releases。"""
        base = self._base(location)
        metadata = obj(self._json(await self._get(base)))
        title = string(metadata, "full_name") or f"{location.owner}/{location.repo}"
        private = metadata.get("private") is True
        if folder == "releases" or folder.startswith("release:") or location.route == "releases" and not folder:
            return await self._releases(location, folder, title, private)
        ref, initial, opened = string(metadata, "default_branch"), "", None
        if location.route in {"raw", "blob", "tree"}:
            ref, initial, opened = await self._find_ref(base, location.tail)
        if folder and not folder.startswith("code:"):
            raise CloudError("GitHub 仓库目录无效，请重新打开链接。")
        path = folder.removeprefix("code:") if folder else initial
        data = opened if opened is not None and path == initial else await self._contents(base, ref, path)
        entries = data if isinstance(data, list) else [data]
        items = []
        for row in entries:
            name, child = string(row, "name"), string(row, "path")
            if row.get("type") == "submodule" or not name or not child or not _valid_path(child):
                continue
            is_dir = row.get("type") in {"dir", "tree"}
            items.append(file_entry(
                "code:" + child if is_dir else child, name, is_dir, row.get("size"),
                download_url="" if private else string(row, "download_url"),
                extra={"repo": f"{location.owner}/{location.repo}", "ref": ref, "path": child},
            ))
        if not path and location.route != "tree":
            items.insert(0, file_entry("releases", "Releases", True))
        current = path if isinstance(data, list) else path.rpartition("/")[0]
        crumbs = [CloudBreadcrumb(id="code:", name=title)]
        for name in current.split("/") if current else []:
            crumbs.append(CloudBreadcrumb(id=crumbs[-1].id + ("/" if crumbs[-1].id != "code:" else "") + name, name=name))
        return CloudListing(title, "code:", "code:" + current, items, crumbs)

    async def parse(self, link: ExtractedCloudLink, folder_id: str) -> CloudListing:
        """打开 GitHub 用户、仓库、直链文件或归档。"""
        address = urlsplit(link.url)
        location = github_address(address)
        if location is None:
            raise CloudError("GitHub 文件或仓库链接无效。")
        if not folder_id and (
            location.route == "archive" or address.hostname == "raw.githubusercontent.com" and "Authorization" not in self.headers
        ):
            filename = unquote(address.path.rsplit("/", 1)[-1])
            if location.route == "archive" and address.hostname == "codeload.github.com":
                extension = ".tar.gz" if location.tail[0].endswith("tar.gz") else ".zip"
                filename = f"{location.repo}-{filename}{extension}"
            return CloudListing(filename, "", "", [file_entry(
                link.share_id or filename, filename, False, download_url=link.url,
            )])
        if location.repo:
            return await self._repository(location, folder_id)
        owner = location.owner
        if not folder_id:
            path = f"/orgs/{owner}/repos" if address.path.startswith("/orgs/") else f"/users/{owner}/repos"
            repos = await self._pages(path)
            return CloudListing(owner, "", "", [
                file_entry("repo:" + string(row, "name") + ":", string(row, "name"), True)
                for row in repos if string(row, "name")
            ])
        prefix, repo, inner = folder_id.split(":", 2) if folder_id.count(":") >= 2 else ("", "", "")
        repo_address = github_address(urlsplit(f"https://github.com/{owner}/{repo}")) if prefix == "repo" else None
        if repo_address is None or not repo_address.repo or repo_address.route:
            raise CloudError("GitHub 仓库编号无效，请重新打开链接。")
        page = await self._repository(repo_address, inner)
        scope = f"repo:{repo_address.repo}:"
        page.root, page.folder = "", scope + page.folder
        page.breadcrumbs = [CloudBreadcrumb(id="", name=owner)] + [
            crumb.model_copy(update={"id": scope + crumb.id}) for crumb in page.breadcrumbs
        ]
        for item in page.items:
            if item.is_dir:
                item.id = scope + item.id
        return page

    async def resolve(self, link: ExtractedCloudLink, item: CloudFileEntry) -> CloudResolveResponse:
        """返回公开文件或私有文件的 GitHub 下载入口。"""
        source = github_address(urlsplit(link.url))
        repo_name = string(item.extra, "repo") or (f"{source.owner}/{source.repo}" if source else "")
        repo = github_address(urlsplit("https://github.com/" + repo_name))
        if (
            not source or not repo or not repo.repo or repo.route or repo.owner.lower() != source.owner.lower()
            or source.repo and source.repo.lower() != repo.repo.lower()
        ):
            raise CloudError("GitHub 文件与当前仓库不匹配，请重新打开分享。")
        base = self._base(repo)
        if item.extra.get("asset") is True:
            if not re.fullmatch(r"[1-9][0-9]*", item.id):
                raise CloudError("GitHub 附件编号无效。")
            path = f"{base}/releases/assets/{item.id}"
            headers = {**self.headers, "Accept": "application/octet-stream"}
            async with self.client.stream("GET", _API + path, headers=headers, follow_redirects=False) as response:
                if response.is_redirect:
                    location = http_url(urljoin(_API + path, response.headers.get("location", "")))
                    if location and urlsplit(location).hostname in _DOWNLOAD_HOSTS and urlsplit(location).scheme == "https":
                        return download_result(item, location)
                    raise CloudError("GitHub 返回了无效的附件跳转。")
                if not response.is_success:
                    await response.aread()
                    check_http(response)
            return download_result(item, _API + path, headers)
        ref, path = string(item.extra, "ref"), string(item.extra, "path") or item.id
        if not path or not _valid_path(path) or not _valid_path(ref):
            raise CloudError("GitHub 文件路径无效，请刷新仓库目录。")
        result = obj(await self._contents(base, ref, path))
        if not result:
            raise CloudError("GitHub 未找到该文件，请刷新目录。")
        address = http_url(string(result, "download_url"))
        if address and urlsplit(address).hostname in _PUBLIC_FILE_HOSTS:
            return download_result(item, address, size=result.get("size"))
        url = _API + base + "/contents/" + quote(path, safe="/")
        if ref:
            url += "?ref=" + quote(ref, safe="")
        return download_result(item, url, {**self.headers, "Accept": "application/vnd.github.raw+json"},
                               size=result.get("size"))

    async def account(self) -> JsonObject:
        """读取 GitHub 当前登录用户资料。"""
        return obj(self._json(await self._get("/user")))


async def search_repositories(settings: AppSettings, query: str, *, limit: int = 10) -> list[CloudResourceHit]:
    """按关键词或热门星标搜索 GitHub 开源仓库，直接返回可打开的仓库入口。"""
    term = query.strip() or "stars:>20000"
    label = PLATFORMS["github_search"].label
    async with build_http_client(settings, timeout=8.0) as client:
        response = await client.get(
            f"{_API}/search/repositories",
            params={"q": term, "sort": "stars", "order": "desc", "per_page": limit},
            headers={"Accept": "application/vnd.github+json"},
        )
        check_http(response)
        items = response.json().get("items")
    if not isinstance(items, list):
        raise CloudError("GitHub 仓库搜索返回了无效的列表。")
    hits: list[CloudResourceHit] = []
    for row in items:
        if not isinstance(row, dict):
            continue
        full_name = str(row.get("full_name") or "").strip()
        repo_url = http_url(str(row.get("html_url") or ""))
        if not full_name or not repo_url:
            continue
        desc = str(row.get("description") or "").strip()
        stars = row.get("stargazers_count")
        title = f"{full_name} — {desc[:60]}" if desc else full_name
        if isinstance(stars, int) and stars >= 0:
            title = f"{full_name} (★{stars})"
        owner = row.get("owner") if isinstance(row.get("owner"), dict) else {}
        hits.append(CloudResourceHit(
            id=f"github_search:{full_name}",
            title=title,
            platform="github_search",
            platform_label=label,
            url=repo_url,
            category="开源软件",
            cover_url=http_url(str(owner.get("avatar_url") or "")),
            updated_at=str(row.get("updated_at") or "") or None,
        ))
    return hits
