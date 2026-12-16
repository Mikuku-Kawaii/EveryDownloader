"""公开目录共用的限并发请求、短期缓存和来源回执。"""

import asyncio
import json
import re
from abc import abstractmethod
from collections.abc import Awaitable, Iterable
from typing import TypeVar
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml.common import DefusedXmlException
from pydantic import BaseModel

from app.core.cache import ApiResponseCache, api_cache_key
from app.core.models import AppSettings, AudioSubtype, MediaCategory, MediaItem, ProviderHealth
from app.providers.audio import SourceUnavailable, failure_message, html_page
from app.providers.base import BaseProvider, build_http_client

T = TypeVar("T")
SOURCE_ERRORS = (httpx.HTTPError, httpx.InvalidURL, ValueError, ParseError, DefusedXmlException, TimeoutError)


class SourceDocument(BaseModel):
    """保留最终地址与响应体，方便翻页或切换筛选时复用同一份目录。"""

    url: str
    content: bytes
    content_type: str


class CatalogReader:
    def __init__(self, client, cache, settings, refresh):
        """将一个来源此次检索的请求限制在四个并发以内。"""
        self.client = client
        self.cache = cache
        self.settings = settings
        self.refresh = refresh
        self.slots = asyncio.Semaphore(4)
        self.warnings: list[str] = []

    async def get(self, url: str, params: dict | None = None, *, headers: dict[str, str] | None = None) -> httpx.Response:
        """按完整 URL 和网络设置合并并发目录请求。"""
        target = httpx.URL(url).copy_merge_params(params or {})
        key = api_cache_key(self.settings, str(target))
        return await self._read(key, lambda: self.client.get(target, headers=headers))

    async def post(self, url: str, body: dict) -> httpx.Response:
        """按查询体缓存只读的音乐目录和后续页。"""
        key = api_cache_key(self.settings, "POST", url, json.dumps(body, sort_keys=True))
        return await self._read(key, lambda: self.client.post(url, json=body))

    async def _read(self, key, request) -> httpx.Response:
        """合并相同的读取请求并保留最终地址。"""
        doc = None if self.refresh else self.cache.get("public-catalog", key)
        if not isinstance(doc, SourceDocument):
            async def fetch():
                """只保留成功的公共目录，不缓存站点验证页。"""
                async with self.slots:
                    response = await request()
                    response.raise_for_status()
                    content_type = response.headers.get("content-type", "")
                    if "text/html" in content_type:
                        html_page(response)
                    return SourceDocument(url=str(response.url), content=response.content,
                                          content_type=content_type), 300

            doc = await asyncio.shield(self.cache.refresh("public-catalog", key, fetch))
        return httpx.Response(200, content=doc.content, headers={"Content-Type": doc.content_type},
                              request=httpx.Request("GET", doc.url))

    async def gather(self, jobs: Iterable[Awaitable[T]]) -> list[T]:
        """单个详情或订阅失败时保留其他结果，并记录失败原因。"""
        results = await asyncio.gather(*jobs, return_exceptions=True)
        values = []
        failures = []
        for result in results:
            if isinstance(result, SOURCE_ERRORS):
                failures.append(failure_message(result))
            elif isinstance(result, BaseException):
                raise result
            else:
                values.append(result)
        if failures:
            if not values:
                raise SourceUnavailable(failures[0])
            self.warnings.extend(failures)
        return values


class CatalogProvider(BaseProvider):
    audio_subtypes: tuple[AudioSubtype, ...] = ()

    def __init__(self, cache: ApiResponseCache | None = None):
        """复用应用的目录缓存，让不同查询、分页和来源筛选共享响应。"""
        self.cache = cache if cache is not None else ApiResponseCache()

    async def search(self, query: str, filters: dict, page: int, settings: AppSettings):
        """按频道选择目录，返回真实可操作条目及访问状态。"""
        if MediaCategory.AUDIO in self.supported_categories and (
            (filters.get("subtype") or AudioSubtype.ALBUM) not in self.audio_subtypes
            or filters.get("has_lrc_only")
        ):
            return [], ProviderHealth(ok=True)
        try:
            async with build_http_client(settings, timeout=8) as client:
                reader = CatalogReader(client, self.cache, settings, filters.get("refresh", False))
                items = await self.fetch(reader, query.strip(), filters, page)
        except SOURCE_ERRORS as exc:
            return [], ProviderHealth(ok=False, message=failure_message(exc))
        return items, ProviderHealth(ok=True, count=len(items), message=next(iter(reader.warnings), None))

    @abstractmethod
    async def fetch(self, reader: CatalogReader, query: str, filters: dict, page: int) -> list[MediaItem]:
        """读取此来源匹配的当前页条目。"""


def page_items(items: list[T], page: int, size: int = 24) -> list[T]:
    """在筛选后的完整目录里截取一页。"""
    return items[(page - 1) * size:page * size]


def audio_matches(filters: dict, text: str, *, game_music: bool = False) -> bool:
    """按来源能证实的音质、专辑标题和风格标签筛选音频。"""
    quality = str(filters.get("quality") or "").lower()
    if "24bit" in quality and not re.search(r"24[ -]?bits?|hi[ -]?res", text, re.I):
        return False
    if "flac" in quality and "flac" not in text.lower():
        return False
    if "有损" in quality and not re.search(r"mp3|ogg|aac", text, re.I):
        return False
    genre = filters.get("genre")
    if genre == "ACG / 游戏 OST":
        return game_music or bool(re.search(r"动漫|游戏|soundtrack|\bOST\b|anime|game", text, re.I))
    patterns = {"电子 / Synthwave": r"电子|electronic|synthwave", "独立 / 流行": r"独立|流行|indie|\bpop\b",
                "古典 / 爵士": r"古典|爵士|classical|jazz"}
    return genre not in patterns or bool(re.search(patterns[genre], text, re.I))
