"""通过用户配置的 slskd 实例检索 Soulseek 专辑。"""

import asyncio
from pathlib import PureWindowsPath
from uuid import uuid4

import httpx

from app.core.models import AppSettings, EngineType, MediaCategory, MediaItem, format_bytes
from . import AlbumProvider, SourceUnavailable, item_id


class SlskdSearchProvider(AlbumProvider):
    name = "slskd"
    display_name = "Soulseek · slskd"
    preferred_engine = EngineType.SLSKD
    sample_title = "现场录音精选"
    sample_formats = ("FLAC",)

    async def fetch_albums(self, query, filters, page, settings: AppSettings) -> list[MediaItem]:
        """创建限时搜索，将对端返回的 FLAC 按用户和目录归为专辑。"""
        if not settings.slskd_url.strip() or not settings.slskd_api_key.strip():
            raise SourceUnavailable("请在设置中填写 slskd 地址与 API 密钥")
        search_url = settings.slskd_url.strip().rstrip("/") + "/api/v0/searches"
        search_id = str(uuid4())
        headers = {"X-API-Key": settings.slskd_api_key.strip()}
        async with httpx.AsyncClient(headers=headers, trust_env=False, timeout=4) as client:
            async with asyncio.timeout(9):
                created = await client.post(search_url, json={
                    "id": search_id, "searchText": (query + " flac").strip(), "searchTimeout": 4000,
                })
                created.raise_for_status()
                state_url = f"{search_url}/{search_id}"
                while True:
                    state = (await client.get(state_url)).raise_for_status().json()
                    if not isinstance(state, dict):
                        raise ValueError("搜索状态无效")
                    if state.get("isComplete"):
                        break
                    await asyncio.sleep(0.35)
                peers = (await client.get(state_url + "/responses")).raise_for_status().json()
        if not isinstance(peers, list):
            raise ValueError("搜索结果无效")
        albums = {}
        for peer in peers:
            user = peer.get("username")
            if not user:
                continue
            for file in peer.get("files") or []:
                filename = file.get("filename") or ""
                path = PureWindowsPath(filename)
                if path.suffix.lower() != ".flac":
                    continue
                files = albums.setdefault((user, str(path.parent)), {})
                files[filename] = {"filename": filename, "size": int(file.get("size") or 0)}
        items = []
        for (user, directory), files in sorted(albums.items()):
            total = sum(file["size"] for file in files.values())
            title = PureWindowsPath(directory).name or PureWindowsPath(next(iter(files))).stem
            items.append(MediaItem(
                id=item_id(self.name, f"{user}\0{directory}"), provider=self.name,
                category=MediaCategory.AUDIO, subtype=self.subtype, title=title,
                subtitle=f"{user} · {len(files)} 首曲目", size_bytes=total, size_text=format_bytes(total),
                preferred_engine=self.preferred_engine, quality_tags=["FLAC"], metadata={"formats": ["FLAC"]},
                download_payload={"username": user, "files": list(files.values())},
            ))
        return items[(page - 1) * 30:page * 30]
