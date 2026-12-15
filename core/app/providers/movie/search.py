"""将同一次电影检索的译名、原片名和 IMDb 编号用于不同目录。"""

import re
from dataclasses import dataclass
from unicodedata import normalize

from app.core.models import AppSettings, MediaItem, MovieMeta, ProviderHealth
from app.providers.base import BaseProvider
from app.providers.movie.catalogs import is_movie_noise
from app.providers.movie.tmdb import _title_key, movie_query_parts
from app.providers.movie.tpb import _movie_title

_RELEASE_GROUP_TAIL_RE = re.compile(r"-[A-Za-z0-9]{2,20}(?=\s*(?:\[[^\]]+\])?\s*$)")
_CJK_SPAN_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")


def _strip_release_group(title: str) -> str:
    """剥离发行标题末尾的压制组标识（如 -iNCEPTiON），避免误命中片名关键词。"""
    return _RELEASE_GROUP_TAIL_RE.sub("", title).strip()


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
        """按编号、完整片名和全语种词边界匹配分级，保留非中日韩语种关键词并排除噪音与发布组后缀。"""
        identity = getattr(item.metadata, "imdb_id", None)
        name, year = _movie_title(item.title)
        if self.year and year and int(year) != self.year:
            return 0
        if self.imdb_id and identity == self.imdb_id:
            return 3
        if is_movie_noise(item.title, has_imdb=bool(identity)):
            return 0
        by_id = self.title.lower() == self.imdb_id
        if by_id and (identity or not self.alias or (self.year and not year)):
            return 0
        names = [value for value in (self.alias, self.title) if value and value.lower() != self.imdb_id]
        clean = _title_key(name)
        if any(_title_key(value) == clean for value in names):
            return 2
        if by_id:
            return 0
        title_no_group = _strip_release_group(item.title)
        norm_title = normalize("NFKC", title_no_group).casefold()
        # 提取全语种整词（覆盖拉丁字母、西里尔文等），避免遗漏非 CJK 非 ASCII 片名
        word_tokens = set(re.findall(r"[^\W_]+", norm_title))
        full_no_group = _title_key(title_no_group)
        for value in names:
            norm_val = normalize("NFKC", value).casefold()
            cjk_chunks = _CJK_SPAN_RE.findall(norm_val)
            non_cjk_words = re.findall(r"[^\W_]+", _CJK_SPAN_RE.sub(" ", norm_val))
            if not non_cjk_words and not cjk_chunks:
                continue
            words_ok = all(word in word_tokens for word in non_cjk_words)
            cjk_ok = all(_title_key(chunk) in full_no_group for chunk in cjk_chunks)
            if words_ok and cjk_ok:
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
