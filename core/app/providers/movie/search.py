"""将同一次电影检索的译名、原片名和 IMDb 编号用于不同目录。"""

import re
from dataclasses import dataclass

from app.core.models import AppSettings, MediaItem, MovieMeta, ProviderHealth
from app.providers.base import BaseProvider
from app.providers.movie.tmdb import _title_key, movie_query_parts
from app.providers.movie.tpb import _movie_title


@dataclass(frozen=True)
class MovieLookup:
    title: str
    year: int | None
    alias: str
    imdb_id: str

    @classmethod
    def from_query(cls, query: str, meta: MovieMeta | None):
        """只采纳与指定年份及编号相容的影片资料。"""
        title, year = movie_query_parts(query)
        requested_id = title.lower() if re.fullmatch(r"tt\d+", title, re.I) else ""
        if meta and ((year and meta.year and meta.year != year) or
                     (requested_id and meta.imdb_id != requested_id)):
            meta = None
        if meta is None:
            return cls(title, year, "", requested_id)
        return cls(title, year or (meta.year if requested_id else None), meta.original_title or "",
                   requested_id or meta.imdb_id or "")

    def terms(self, provider: str) -> tuple[str, ...]:
        """编号目录优先精确查询，双语种子站保留原词，其他目录优先使用原片名。"""
        if provider == "yts":
            candidates = (self.imdb_id or self.alias, self.alias, self.title)
        elif provider in ("knaben", "nyaa_live") and self.title.lower() != self.imdb_id:
            candidates = (self.title, self.alias)
        else:
            candidates = (self.alias, self.title)
        return tuple(dict.fromkeys(term for term in candidates if term))

    def rank(self, item: MediaItem) -> int:
        """按编号、完整片名和关键词匹配分级，排除热门榜回包及冲突的发行年份。"""
        identity = getattr(item.metadata, "imdb_id", None)
        name, year = _movie_title(item.title)
        if self.year and year and int(year) != self.year:
            return 0
        if self.imdb_id and identity == self.imdb_id:
            return 3
        by_id = self.title.lower() == self.imdb_id
        if by_id and (identity or not self.alias or (self.year and not year)):
            return 0
        names = [value for value in (self.alias, self.title) if value and value.lower() != self.imdb_id]
        clean, full = _title_key(name), _title_key(item.title)
        if any(_title_key(value) == clean for value in names):
            return 2
        if by_id:
            return 0
        for value in names:
            words = re.findall(r"[^\W_]+", value.casefold())
            if words and all(_title_key(word) in full for word in words):
                return 1
        return 0

    async def search(self, source: BaseProvider, filters: dict, page: int, settings: AppSettings):
        """检索当前来源，在无匹配时尝试别名，保留真实状态与跨来源排序依据。"""
        source_filters = {**filters, "movie_match": self.rank}
        status = ProviderHealth(ok=True)
        for term in self.terms(source.name):
            found, status = await source.search(term, source_filters, page, settings)
            matches = []
            for item in found:
                if rank := self.rank(item):
                    metadata = item.metadata.model_copy(update={"search_relevance": rank})
                    matches.append(item.model_copy(update={"metadata": metadata}))
            if matches or not status.ok:
                if filters.get("sort") in (None, "相关度"):
                    matches.sort(key=lambda item: item.metadata.search_relevance, reverse=True)
                return matches, status.model_copy(update={"count": len(matches)})
        return [], status.model_copy(update={"count": 0})
