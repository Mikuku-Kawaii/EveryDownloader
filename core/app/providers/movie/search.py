"""将同一次电影检索的译名、原片名和 IMDb 编号用于不同目录。"""

import re
from dataclasses import dataclass
from unicodedata import normalize

from app.core.models import AppSettings, MediaItem, MovieMeta, ProviderHealth
from app.providers.base import BaseProvider
from app.providers.movie.catalogs import is_movie_noise
from app.providers.movie.tmdb import (
    _title_key,
    local_movie_alias,
    movie_fallback_aliases,
    movie_query_parts,
    needs_movie_alias,
)
from app.providers.movie.tpb import _movie_title

_RELEASE_GROUP_TAIL_RE = re.compile(r"-[A-Za-z0-9]{2,20}(?=\s*(?:\[[^\]]+\])?\s*$)")
_HYPHEN_WORD_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)+")
_CJK_SPAN_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")


def _strip_release_group(title: str) -> str:
    """剥离发行标题末尾的压制组标识（如 -iNCEPTiON），避免误命中片名关键词。"""
    return _RELEASE_GROUP_TAIL_RE.sub("", title).strip()


def _word_tokens(norm_text: str) -> set[str]:
    """提取全语种整词并补充连字符复合词去连字符形式（如 Spider-Man -> spiderman）。"""
    tokens = set(re.findall(r"[^\W_]+", norm_text))
    for chunk in _HYPHEN_WORD_RE.findall(norm_text):
        tokens.add(chunk.replace("-", ""))
    return tokens


@dataclass(frozen=True)
class MovieLookup:
    title: str
    year: int | None
    alias: str
    imdb_id: str
    fallback_aliases: tuple[str, ...] = ()
    poster_url: str | None = None

    @classmethod
    def from_query(cls, query: str, meta: MovieMeta | None):
        """只采纳与指定年份及编号相容的影片资料，并为续集/中文检索准备回退别名。"""
        title, year = movie_query_parts(query)
        requested_id = title.lower() if re.fullmatch(r"tt\d+", title, re.I) else ""
        if meta and ((year and meta.year and meta.year != year) or
                     (requested_id and meta.imdb_id != requested_id)):
            meta = None
        if meta is None:
            local = local_movie_alias(title) if needs_movie_alias(title) and not requested_id else None
            alias = local[0] if local else ""
            fallbacks = movie_fallback_aliases(query, alias)
            return cls(title, year, alias, requested_id, fallback_aliases=fallbacks)
        alias = meta.original_title or ""
        fallbacks = movie_fallback_aliases(query, alias)
        return cls(
            title,
            year or (meta.year if requested_id else None),
            alias,
            requested_id or meta.imdb_id or "",
            fallback_aliases=fallbacks,
            poster_url=meta.poster_url,
        )

    def terms(self, provider: str) -> tuple[str, ...]:
        """编号目录优先精确查询，双语种子站保留原词，其他目录优先使用原片名并追加系列回退词。"""
        if provider == "yts":
            candidates = (self.imdb_id or self.alias, self.alias, self.title, *self.fallback_aliases)
        elif provider == "eztv":
            candidates = (self.imdb_id, self.alias, self.title, *self.fallback_aliases)
        elif provider in ("knaben", "nyaa_live") and self.title.lower() != self.imdb_id:
            candidates = (self.title, self.alias, *self.fallback_aliases)
        else:
            candidates = (self.alias, self.title, *self.fallback_aliases)
        return tuple(dict.fromkeys(term for term in candidates if term))

    @staticmethod
    def _matches_candidate(name: str, norm_title: str, word_tokens: set[str], full_no_group: str) -> bool:
        """按全语种整词及中日韩连续片段判定单个片名候选是否命中。"""
        norm_val = normalize("NFKC", name).casefold()
        cjk_chunks = _CJK_SPAN_RE.findall(norm_val)
        non_cjk = _CJK_SPAN_RE.sub(" ", norm_val)
        hyphen_groups = _HYPHEN_WORD_RE.findall(non_cjk)
        rest_text = _HYPHEN_WORD_RE.sub(" ", non_cjk)
        rest_words = re.findall(r"[^\W_]+", rest_text)
        if not rest_words and not hyphen_groups and not cjk_chunks:
            return False
        words_ok = all(word in word_tokens for word in rest_words) and all(
            all(part in word_tokens for part in group.split("-")) or (group.replace("-", "") in word_tokens)
            for group in hyphen_groups
        )
        cjk_ok = all(_title_key(chunk) in full_no_group for chunk in cjk_chunks)
        return words_ok and cjk_ok

    def rank(self, item: MediaItem) -> int:
        """按编号、完整片名、全语种词边界与系列回退分级，排除噪音与发布组后缀。"""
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
        word_tokens = _word_tokens(norm_title)
        full_no_group = _title_key(title_no_group)
        for value in names:
            if self._matches_candidate(value, norm_title, word_tokens, full_no_group):
                return 2 if _title_key(value) == clean else 1
        for fallback in self.fallback_aliases:
            if self._matches_candidate(fallback, norm_title, word_tokens, full_no_group):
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
