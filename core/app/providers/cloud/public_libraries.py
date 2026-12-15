"""公开馆藏、AI 模型、电子书、论文、素材与开源软件的发现、目录和文件解析。"""

from __future__ import annotations

import re
from urllib.parse import quote, urlsplit
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from app.core.models import CloudResourceHit, CloudSearchResponse
from app.providers import build_http_client
from app.providers.cloud.github import search_repositories
from app.providers.cloud.link_parser import http_url
from app.providers.cloud.platforms import PLATFORMS
from app.providers.cloud.transport import CloudError, CloudListing, check_http, download_result, file_entry, flag

LIBRARIES = (
    "internet_archive",
    "archive_texts",
    "archive_software",
    "huggingface",
    "modelscope",
    "github_search",
    "gutendex",
    "openlibrary",
    "standard_ebooks",
    "arxiv",
    "wikimedia",
    "openverse",
    "fdroid",
)
_ARCHIVE = "https://archive.org"
_HUB = "https://huggingface.co"
_MODELSCOPE = "https://modelscope.cn"
_ARCHIVE_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")
_REPO_ID = re.compile(r"[\w-]+/[\w-][\w.-]*", re.ASCII)


def _safe_path(value: object) -> bool:
    """只接受由文件库返回的普通相对路径。"""
    return isinstance(value, str) and bool(value) and "\\" not in value and not any(
        part in ("", ".", "..") for part in value.split("/")
    ) and not any(ord(char) < 32 for char in value)


async def _search_archive(client, platform: str, label: str, query: str, mediatypes: str) -> list[CloudResourceHit]:
    """按指定媒体类型分域检索 Internet Archive 公开馆藏。"""
    term = query.replace("\\", "\\\\").replace('"', '\\"')
    if term:
        scope = f'title:"{term}"'
    elif platform == "archive_texts":
        scope = "collection:opensource"
    elif platform == "archive_software":
        scope = "collection:software"
    else:
        scope = "(collection:feature_films OR collection:netlabels)"
    response = await client.get(
        _ARCHIVE + "/advancedsearch.php",
        params={
            "q": f"{scope} AND ({mediatypes}) AND NOT access-restricted-item:true",
            "fl[]": "identifier,title",
            "sort[]": "downloads desc",
            "rows": 10,
            "output": "json",
        },
    )
    check_http(response)
    rows = response.json().get("response", {}).get("docs")
    if not isinstance(rows, list):
        raise CloudError("Internet Archive 暂未提供有效的馆藏目录。")
    hits: list[CloudResourceHit] = []
    for row in rows:
        key = row.get("identifier", "")
        if _ARCHIVE_ID.fullmatch(key) and row.get("title"):
            hits.append(CloudResourceHit(
                id=f"{platform}:{key}",
                title=row["title"],
                platform=platform,
                platform_label=label,
                url=f"{_ARCHIVE}/details/{key}",
            ))
    return hits


async def _search_huggingface(client, label: str, query: str) -> list[CloudResourceHit]:
    """同时检索 Hugging Face 公开数据集与 AI 模型库。"""
    params = {"limit": 8, "sort": "downloads", "direction": -1}
    ds_params = {**params, **({"search": query} if query else {"filter": "modality:audio"})}
    model_params = {**params, **({"search": query} if query else {})}

    hits: list[CloudResourceHit] = []
    seen: set[str] = set()
    for kind, endpoint, req_params, prefix in (
        ("models", f"{_HUB}/api/models", model_params, ""),
        ("datasets", f"{_HUB}/api/datasets", ds_params, "/datasets"),
    ):
        resp = await client.get(endpoint, params=req_params)
        if kind == "datasets":
            check_http(resp)
        elif not resp.is_success:
            continue
        rows = resp.json()
        if not isinstance(rows, list):
            if kind == "datasets":
                raise CloudError("Hugging Face 暂未提供有效的数据集目录。")
            continue
        for row in rows:
            key = str(row.get("id") or "")
            if _REPO_ID.fullmatch(key) and not (row.get("gated") or row.get("private")):
                url = f"{_HUB}{prefix}/{key}"
                if url in seen:
                    continue
                seen.add(url)
                tag = row.get("pipeline_tag") or ("Dataset" if kind == "datasets" else "Model")
                hits.append(CloudResourceHit(
                    id=f"huggingface:{kind}:{key}",
                    title=f"{key} [{tag}]" if tag else key,
                    platform="huggingface",
                    platform_label=label,
                    url=url,
                    category="AI 模型" if kind == "models" else "公开数据集",
                ))
    return hits


async def _search_modelscope(client, label: str, query: str) -> list[CloudResourceHit]:
    """检索 ModelScope 魔搭社区国内高速模型库。"""
    payload = {"PageSize": 10, "PageNumber": 1, "Name": query or "Qwen"}
    resp = await client.put(f"{_MODELSCOPE}/api/v1/dolphin/models", json=payload)
    check_http(resp)
    models = (((resp.json().get("Data") or {}).get("Model") or {}).get("Models"))
    if not isinstance(models, list):
        raise CloudError("ModelScope 返回了无效的模型列表。")
    hits: list[CloudResourceHit] = []
    for row in models:
        if not isinstance(row, dict):
            continue
        owner = str(row.get("Path") or "").strip()
        name = str(row.get("Name") or "").strip()
        if not owner or not name:
            continue
        repo_id = f"{owner}/{name}"
        if not _REPO_ID.fullmatch(repo_id):
            continue
        display = str(row.get("ChineseName") or "").strip()
        title = f"{repo_id} · {display}" if display else repo_id
        hits.append(CloudResourceHit(
            id=f"modelscope:{repo_id}",
            title=title,
            platform="modelscope",
            platform_label=label,
            url=f"{_MODELSCOPE}/models/{repo_id}",
            category="AI 模型",
            cover_url=http_url(str(row.get("Avatar") or "")),
        ))
    return hits


async def search_library(settings, platform: str, query: str) -> CloudSearchResponse:
    """按指定公开库检索真实可浏览或可直下的条目。"""
    label = PLATFORMS[platform].label
    keyword = query.strip()
    if platform == "github_search":
        hits = await search_repositories(settings, keyword)
        return CloudSearchResponse(items=hits, total=len(hits))

    hits: list[CloudResourceHit] = []
    async with build_http_client(settings, timeout=8.0) as client:
        if platform == "internet_archive":
            hits = await _search_archive(
                client, platform, label, keyword, "mediatype:movies OR mediatype:audio OR mediatype:texts",
            )
        elif platform == "archive_texts":
            hits = await _search_archive(client, platform, label, keyword, "mediatype:texts")
        elif platform == "archive_software":
            hits = await _search_archive(client, platform, label, keyword, "mediatype:software")
        elif platform == "huggingface":
            hits = await _search_huggingface(client, label, keyword)
        elif platform == "modelscope":
            hits = await _search_modelscope(client, label, keyword)
        elif platform == "gutendex":
            params = {"search": keyword} if keyword else {}
            resp = await client.get("https://gutendex.com/books/", params=params)
            check_http(resp)
            for book in (resp.json().get("results") or [])[:12]:
                if not isinstance(book, dict) or not book.get("id"):
                    continue
                formats = book.get("formats") if isinstance(book.get("formats"), dict) else {}
                dl_url = (
                    formats.get("application/epub+zip")
                    or formats.get("text/plain; charset=utf-8")
                    or formats.get("text/html")
                    or f"https://www.gutenberg.org/ebooks/{book['id']}"
                )
                url = http_url(str(dl_url))
                if not url:
                    continue
                authors = ", ".join(a.get("name", "") for a in book.get("authors") or [] if isinstance(a, dict) and a.get("name"))
                title = str(book.get("title") or "").strip()
                if title:
                    hits.append(CloudResourceHit(
                        id=f"{platform}:{book['id']}",
                        title=f"{title} — {authors}" if authors else title,
                        platform=platform,
                        platform_label=label,
                        url=url,
                        category="电子书",
                        cover_url=http_url(str(formats.get("image/jpeg") or "")),
                    ))
        elif platform == "openlibrary":
            resp = await client.get(
                "https://openlibrary.org/search.json",
                params={"q": keyword or "classic literature", "limit": 10},
            )
            check_http(resp)
            for doc in resp.json().get("docs") or []:
                if not isinstance(doc, dict) or not doc.get("title"):
                    continue
                ia_list = doc.get("ia") if isinstance(doc.get("ia"), list) else []
                ia_id = next((str(x) for x in ia_list if _ARCHIVE_ID.fullmatch(str(x))), None)
                url = f"{_ARCHIVE}/details/{ia_id}" if ia_id else f"https://openlibrary.org{doc.get('key') or ''}"
                cover_i = doc.get("cover_i")
                hits.append(CloudResourceHit(
                    id=f"{platform}:{ia_id or doc.get('key')}",
                    title=str(doc["title"]),
                    platform=platform,
                    platform_label=label,
                    url=url,
                    category="电子书",
                    cover_url=f"https://covers.openlibrary.org/b/id/{cover_i}-M.jpg" if isinstance(cover_i, int) else None,
                ))
        elif platform == "standard_ebooks":
            resp = await client.get("https://standardebooks.org/feeds/atom/new-releases")
            check_http(resp)
            try:
                root = ElementTree.fromstring(resp.content)
            except (ParseError, DefusedXmlException) as exc:
                raise CloudError("Standard Ebooks 返回了无效的 Atom 订阅。") from exc
            words = keyword.casefold().split()
            for entry in root.findall("{*}entry"):
                title = (entry.findtext("{*}title") or "").strip()
                author = (entry.findtext("{*}author/{*}name") or "").strip()
                if not title or (words and not all(w in f"{title} {author}".casefold() for w in words)):
                    continue
                epub_url = None
                alt_url = None
                for link in entry.findall("{*}link"):
                    href = http_url(str(link.get("href") or ""))
                    if not href:
                        continue
                    if "epub" in str(link.get("type") or "").lower() or href.endswith(".epub"):
                        epub_url = href
                        break
                    if link.get("rel") in (None, "alternate"):
                        alt_url = href
                target_url = epub_url or alt_url or http_url(entry.findtext("{*}id") or "")
                if target_url:
                    hits.append(CloudResourceHit(
                        id=f"{platform}:{title[:24]}",
                        title=f"{title} — {author}" if author else title,
                        platform=platform,
                        platform_label=label,
                        url=target_url,
                        category="电子书",
                    ))
                    if len(hits) >= 10:
                        break
        elif platform == "arxiv":
            resp = await client.get(
                "https://export.arxiv.org/api/query",
                params={"search_query": f"all:{keyword or 'transformer'}", "max_results": 10},
            )
            check_http(resp)
            try:
                root = ElementTree.fromstring(resp.content)
            except (ParseError, DefusedXmlException) as exc:
                raise CloudError("arXiv 返回了无效的论文目录。") from exc
            for entry in root.findall("{*}entry"):
                title = " ".join((entry.findtext("{*}title") or "").split())
                raw_id = (entry.findtext("{*}id") or "").strip()
                pdf_url = None
                for link in entry.findall("{*}link"):
                    if link.get("title") == "pdf" or link.get("type") == "application/pdf":
                        pdf_url = http_url(str(link.get("href") or ""))
                        break
                if not pdf_url and "/abs/" in raw_id:
                    pdf_url = raw_id.replace("/abs/", "/pdf/")
                if title and pdf_url:
                    hits.append(CloudResourceHit(
                        id=f"{platform}:{raw_id.rsplit('/', 1)[-1]}",
                        title=title,
                        platform=platform,
                        platform_label=label,
                        url=pdf_url,
                        category="学术论文",
                        updated_at=(entry.findtext("{*}updated") or "")[:10] or None,
                    ))
        elif platform == "wikimedia":
            resp = await client.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrnamespace": 6,
                    "gsrsearch": keyword or "mountain landscape",
                    "gsrlimit": 10,
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime",
                    "format": "json",
                },
            )
            check_http(resp)
            pages = ((resp.json().get("query") or {}).get("pages")) or {}
            if isinstance(pages, dict):
                for pid, page in pages.items():
                    if not isinstance(page, dict):
                        continue
                    info = next(iter(page.get("imageinfo") or []), None)
                    url = http_url(str((info or {}).get("url") or ""))
                    title = str(page.get("title") or "").removeprefix("File:").strip()
                    if url and title:
                        hits.append(CloudResourceHit(
                            id=f"{platform}:{pid}",
                            title=title,
                            platform=platform,
                            platform_label=label,
                            url=url,
                            category="公开图库",
                            cover_url=url if str((info or {}).get("mime") or "").startswith("image/") else None,
                        ))
        elif platform == "openverse":
            resp = await client.get(
                "https://api.openverse.org/v1/images/",
                params={"q": keyword or "nature", "page_size": 10},
            )
            check_http(resp)
            for row in resp.json().get("results") or []:
                if not isinstance(row, dict):
                    continue
                url = http_url(str(row.get("url") or ""))
                title = str(row.get("title") or "").strip()
                uid = str(row.get("id") or "")
                if url and title and uid:
                    hits.append(CloudResourceHit(
                        id=f"{platform}:{uid}",
                        title=title,
                        platform=platform,
                        platform_label=label,
                        url=url,
                        category="公开图库",
                        cover_url=http_url(str(row.get("thumbnail") or "")) or url,
                    ))
        elif platform == "fdroid":
            resp = await client.get(
                "https://search.f-droid.org/api/search_apps",
                params={"q": keyword or "player"},
            )
            check_http(resp)
            for row in (resp.json().get("apps") or [])[:10]:
                if not isinstance(row, dict):
                    continue
                name = str(row.get("name") or "").strip()
                url = http_url(str(row.get("url") or ""))
                if name and url:
                    summary = str(row.get("summary") or "").strip()
                    hits.append(CloudResourceHit(
                        id=f"{platform}:{url.rsplit('/', 1)[-1]}",
                        title=f"{name} — {summary[:48]}" if summary else name,
                        platform=platform,
                        platform_label=label,
                        url=url,
                        category="开源软件",
                        cover_url=http_url(str(row.get("icon") or "")),
                    ))
    return CloudSearchResponse(items=hits, total=len(hits))


class PublicLibraryDriver:
    def __init__(self, client, credential=""):
        """使用公开接口浏览文件库。"""
        self.client = client

    async def _archive(self, key: str, folder: str):
        """将馆藏的公开文件按原始相对路径展开为目录。"""
        response = await self.client.get(f"{_ARCHIVE}/metadata/{key}")
        check_http(response)
        data = response.json()
        metadata = data.get("metadata") or {}
        if not metadata or flag(metadata.get("access-restricted-item")) or flag(data.get("is_dark")):
            raise CloudError("该馆藏不存在或限制公开访问。")
        prefix = folder + "/" if folder else ""
        entries = {}
        for row in data.get("files") or []:
            path = row.get("name")
            if flag(row.get("private")) or not _safe_path(path) or not path.startswith(prefix):
                continue
            name, slash, _ = path[len(prefix):].partition("/")
            if not name:
                continue
            entry_id = prefix + name
            entries[entry_id] = file_entry(entry_id, name, bool(slash), row.get("size"), row.get("mtime"))
        if folder and not entries:
            raise CloudError("馆藏目录不存在或已经移除。")
        return CloudListing(metadata.get("title") or key, "", folder, list(entries.values()))

    async def _hub(self, key: str, folder: str):
        """读取公开数据集或 AI 模型的指定目录，并保留文件所属的提交版本。"""
        is_model = key.startswith("models:")
        repo_id = key.removeprefix("models:")
        kind_path = "models" if is_model else "datasets"
        base = f"{_HUB}/api/{kind_path}/{repo_id}"
        response = await self.client.get(base)
        check_http(response)
        data = response.json()
        revision = data.get("sha") or ""
        if data.get("id") != repo_id or data.get("private") or data.get("gated") or not re.fullmatch(r"[a-f0-9]{40}", revision):
            raise CloudError("该资源不存在或需要申请访问权限。")
        tree = f"{base}/tree/{revision}" + ("/" + quote(folder, safe="/") if folder else "")
        url, seen, entries = tree, set(), []
        while url and url not in seen:
            seen.add(url)
            response = await self.client.get(url)
            check_http(response)
            rows = response.json()
            if not isinstance(rows, list):
                raise CloudError("Hugging Face 返回的目录格式无效。")
            for row in rows:
                path = row.get("path")
                if _safe_path(path) and path.rpartition("/")[0] == folder and row.get("type") in ("file", "directory"):
                    entries.append(file_entry(
                        path, path.rsplit("/", 1)[-1], row["type"] == "directory",
                        row.get("size"), extra={"revision": revision, "is_model": is_model},
                    ))
            url = response.links.get("next", {}).get("url", "")
            if url and urlsplit(url)._replace(query="", fragment="") != urlsplit(tree):
                raise CloudError("Hugging Face 返回的分页地址无效。")
        return CloudListing(repo_id, "", folder, entries)

    async def _modelscope(self, key: str, folder: str):
        """读取 ModelScope 魔搭公开模型仓库文件树。"""
        params: dict[str, str] = {"Revision": "master"}
        if folder:
            params["Root"] = folder
        response = await self.client.get(f"{_MODELSCOPE}/api/v1/models/{key}/repo/files", params=params)
        check_http(response)
        files = ((response.json().get("Data") or {}).get("Files"))
        if not isinstance(files, list):
            raise CloudError("ModelScope 返回的仓库文件列表无效。")
        entries = []
        for row in files:
            if not isinstance(row, dict):
                continue
            path = row.get("Path")
            name = row.get("Name") or (path.rsplit("/", 1)[-1] if isinstance(path, str) else "")
            ftype = row.get("Type")
            if not _safe_path(path) or not name or ftype not in ("blob", "tree"):
                continue
            entries.append(file_entry(
                path, str(name), ftype == "tree", row.get("Size"),
                extra={"revision": "master"},
            ))
        return CloudListing(key, "", folder, entries)

    async def parse(self, link, folder_id: str):
        """按分享标识读取当前层，拒绝超出文件库的路径。"""
        if folder_id and not _safe_path(folder_id):
            raise CloudError("目录路径无效。")
        if link.platform == "internet_archive":
            return await self._archive(link.share_id, folder_id)
        if link.platform == "modelscope":
            return await self._modelscope(link.share_id, folder_id)
        return await self._hub(link.share_id, folder_id)

    async def resolve(self, link, item):
        """重新检查文件仍公开，并从所属馆藏或提交生成下载地址。"""
        if not _safe_path(item.id):
            raise CloudError("文件路径无效。")
        listing = await self.parse(link, item.id.rpartition("/")[0])
        selected = next((row for row in listing.items if row.id == item.id and not row.is_dir), None)
        if not selected:
            raise CloudError("文件已移除或不再公开。")
        if link.platform == "internet_archive":
            base = f"{_ARCHIVE}/download/{link.share_id}"
        elif link.platform == "modelscope":
            base = f"{_MODELSCOPE}/models/{link.share_id}/resolve/master"
        else:
            is_model = link.share_id.startswith("models:")
            repo_id = link.share_id.removeprefix("models:")
            revision = selected.extra["revision"]
            if item.extra.get("revision", revision) != revision:
                raise CloudError("仓库版本已更新，请刷新目录后下载。")
            prefix = f"/{repo_id}" if is_model else f"/datasets/{repo_id}"
            base = f"{_HUB}{prefix}/resolve/{revision}"
        return download_result(item, base + "/" + quote(selected.id, safe="/"), filename=selected.name, size=selected.size_bytes)
