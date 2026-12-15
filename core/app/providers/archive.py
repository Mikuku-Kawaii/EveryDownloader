"""Internet Archive 的公开电影与 Netlabels 无损录音。"""

import re
from pathlib import PurePosixPath
from urllib.parse import quote

from app.config import sanitize_filename
from app.core.models import AudioSubtype, EngineType, MediaCategory, MediaItem, format_bytes
from app.providers.anime.nyaa import _nonnegative_int, _quality_matches
from app.providers.audio import item_id
from app.providers.movie.tpb import _quality_tags
from app.providers.public_catalog import CatalogProvider, audio_matches


class ArchiveProvider(CatalogProvider):
    preferred_engine = EngineType.HTTP_TREE
    audio_subtypes = (AudioSubtype.ALBUM, AudioSubtype.SINGLE)

    def __init__(self, category, cache=None):
        """分开注册开放影片和 Netlabels 录音，共用文件元数据缓存。"""
        super().__init__(cache)
        self.supported_categories = [category]
        self.movies = category == MediaCategory.MOVIE
        self.name = "archive_movies" if self.movies else "archive_audio"
        self.display_name = "Internet Archive" if self.movies else "Netlabels"

    async def fetch(self, reader, query, filters, page):
        """先读取当前页条目，再并发获取公开媒体文件及真实文件名。"""
        if filters.get("min_seeders"):
            return []
        search = "mediatype:movies" if self.movies else 'collection:netlabels AND mediatype:audio AND format:"Flac"'
        if query:
            term = query.replace("\\", "\\\\").replace('"', '\\"')
            search += f' AND title:"{term}"'
        elif self.movies:
            search += " AND collection:feature_films"
        response = await reader.get("https://archive.org/advancedsearch.php", {
            "q": search + " AND NOT access-restricted-item:true", "fl[]": "identifier,title",
            "sort[]": "downloads desc", "rows": 6, "page": page, "output": "json",
        })
        rows = response.json()["response"]["docs"]
        ids = [row["identifier"] for row in rows if re.fullmatch(r"[\w-][\w.\-]*", str(row.get("identifier") or ""))]
        return [item for item in await reader.gather(self._detail(reader, key, filters) for key in ids) if item]

    async def _detail(self, reader, key, filters):
        """电影选取匹配画质的单文件，音频保留该条目的所有公开 FLAC 曲目。"""
        doc = (await reader.get("https://archive.org/metadata/" + quote(key, safe=""))).json()
        meta = doc.get("metadata") or {}
        if str(meta.get("access-restricted-item")).lower() == "true" or doc.get("is_dark"):
            return None
        title = meta.get("title")
        if not isinstance(title, str) or not title.strip():
            return None
        tracks = []
        for file in doc.get("files") or []:
            name = file.get("name") or ""
            path = PurePosixPath(name)
            if (file.get("private") in (True, "true", "1") or path.is_absolute() or ".." in path.parts
                    or path.suffix.lower() not in ((".mp4", ".webm", ".m4v") if self.movies else (".flac",))):
                continue
            url = "https://archive.org/download/" + quote(key, safe="") + "/" + quote(name, safe="/")
            tracks.append((file, {"url": url, "path": sanitize_filename(path.name), "size_bytes": _nonnegative_int(file.get("size"))}))
        if not tracks:
            return None
        artist = meta.get("creator")
        artist = ", ".join(str(v) for v in artist) if isinstance(artist, list) else str(artist or "")
        item = MediaItem(id=item_id(self.name, key), provider=self.name, category=self.supported_categories[0],
                         title=title, subtitle=artist or self.display_name, cover_word=title[:14],
                         cover_url=f"https://archive.org/services/img/{quote(key, safe='')}", preferred_engine=self.preferred_engine)
        if self.movies:
            for file, node in sorted(tracks, key=lambda pair: pair[1]["size_bytes"] or 0, reverse=True):
                item.quality_tags = _quality_tags(f"{file.get('height') or ''}p {file['name']}")
                if _quality_matches(item, filters.get("quality") or ""):
                    item.download_payload.url = node["url"]
                    item.download_payload.filename = node["path"]
                    item.size_bytes = node["size_bytes"]
                    break
            if not item.download_payload.url:
                return None
        else:
            tags = str(meta.get("subject") or "")
            details = " ".join(file.get("name", "") + " " + str(file.get("bitsperSample") or "") for file, _ in tracks)
            if not audio_matches(filters, f"{title} {tags} FLAC {details}"):
                return None
            files = [dict(node, path=f"{index:02d} - {node['path']}") for index, (_, node) in enumerate(tracks, 1)]
            item.download_payload.files = files
            item.subtype = AudioSubtype.ALBUM if len(files) > 1 else AudioSubtype.SINGLE
            item.metadata.artist = artist or None
            item.metadata.formats = item.quality_tags = ["FLAC"]
            item.size_bytes = sum(n["size_bytes"] for n in files) if all(n["size_bytes"] is not None for n in files) else None
        item.size_text = format_bytes(item.size_bytes) if item.size_bytes else ""
        return item
