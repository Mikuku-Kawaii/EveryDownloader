"""公开馆藏与数据集的发现、目录和文件解析。"""

import re
from urllib.parse import quote, urlsplit

from app.core.models import CloudResourceHit, CloudSearchResponse
from app.providers import build_http_client
from app.providers.cloud.platforms import PLATFORMS
from app.providers.cloud.transport import CloudError, CloudListing, check_http, download_result, file_entry, flag

LIBRARIES = ("internet_archive", "huggingface")
_ARCHIVE = "https://archive.org"
_HUB = "https://huggingface.co"
_ARCHIVE_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")
_DATASET = re.compile(r"[\w-]+/[\w-][\w.-]*", re.ASCII)


def _safe_path(value):
    """只接受由文件库返回的普通相对路径。"""
    return isinstance(value, str) and bool(value) and "\\" not in value and not any(
        part in ("", ".", "..") for part in value.split("/")
    ) and not any(ord(char) < 32 for char in value)


async def search_library(settings, platform, query):
    """返回可由分享解析直接打开的真实馆藏或数据集。"""
    label = PLATFORMS[platform].label
    hits = []
    async with build_http_client(settings, timeout=8) as client:
        if platform == "internet_archive":
            term = query.replace("\\", "\\\\").replace('"', '\\"')
            scope = f'title:"{term}"' if term else "(collection:feature_films OR collection:netlabels)"
            response = await client.get(_ARCHIVE + "/advancedsearch.php", params={
                "q": scope + " AND (mediatype:movies OR mediatype:audio OR mediatype:texts) AND NOT access-restricted-item:true",
                "fl[]": "identifier,title", "sort[]": "downloads desc", "rows": 10, "output": "json",
            })
            check_http(response)
            rows = response.json().get("response", {}).get("docs")
            if not isinstance(rows, list):
                raise CloudError("Internet Archive 暂未提供有效的馆藏目录。")
            for row in rows:
                key = row.get("identifier", "")
                if _ARCHIVE_ID.fullmatch(key) and row.get("title"):
                    hits.append(CloudResourceHit(id=platform + ":" + key, title=row["title"], platform=platform,
                                                 platform_label=label, url=f"{_ARCHIVE}/details/{key}"))
        else:
            params = {"limit": 10, "sort": "downloads", "direction": -1}
            params.update({"search": query} if query else {"filter": "modality:audio"})
            response = await client.get(_HUB + "/api/datasets", params=params)
            check_http(response)
            rows = response.json()
            if not isinstance(rows, list):
                raise CloudError("Hugging Face 暂未提供有效的数据集目录。")
            for row in rows:
                key = row.get("id", "")
                if _DATASET.fullmatch(key) and not (row.get("gated") or row.get("private")):
                    hits.append(CloudResourceHit(id=platform + ":" + key, title=key, platform=platform,
                                                 platform_label=label, url=f"{_HUB}/datasets/{key}"))
    return CloudSearchResponse(items=hits, total=len(hits))


class PublicLibraryDriver:
    def __init__(self, client, credential=""):
        """使用公开接口浏览文件库。"""
        self.client = client

    async def _archive(self, key, folder):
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

    async def _hub(self, key, folder):
        """读取公开数据集的指定目录，并保留文件所属的提交版本。"""
        base = f"{_HUB}/api/datasets/{key}"
        response = await self.client.get(base)
        check_http(response)
        data = response.json()
        revision = data.get("sha") or ""
        if data.get("id") != key or data.get("private") or data.get("gated") or not re.fullmatch(r"[a-f0-9]{40}", revision):
            raise CloudError("该数据集不存在或需要申请访问权限。")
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
                    entries.append(file_entry(path, path.rsplit("/", 1)[-1], row["type"] == "directory",
                                              row.get("size"), extra={"revision": revision}))
            url = response.links.get("next", {}).get("url", "")
            if url and urlsplit(url)._replace(query="", fragment="") != urlsplit(tree):
                raise CloudError("Hugging Face 返回的分页地址无效。")
        return CloudListing(key, "", folder, entries)

    async def parse(self, link, folder_id):
        """按分享标识读取当前层，拒绝超出文件库的路径。"""
        if folder_id and not _safe_path(folder_id):
            raise CloudError("目录路径无效。")
        if link.platform == "internet_archive":
            return await self._archive(link.share_id, folder_id)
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
        else:
            revision = selected.extra["revision"]
            if item.extra.get("revision", revision) != revision:
                raise CloudError("数据集版本已更新，请刷新目录后下载。")
            base = f"{_HUB}/datasets/{link.share_id}/resolve/{revision}"
        return download_result(item, base + "/" + quote(selected.id, safe="/"), filename=selected.name, size=selected.size_bytes)
