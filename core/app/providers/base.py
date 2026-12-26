"""数据源插件接口、注册表和共享 HTTP 客户端。"""

from abc import ABC, abstractmethod
from typing import Any, Protocol

import httpx

from app import __version__
from app.core.models import (
    AppSettings,
    AsmrTag,
    AsmrWorkDetail,
    EngineType,
    MediaCategory,
    MediaItem,
    MovieMeta,
    ProviderHealth,
    SniffResponse,
    StreamParseRequest,
    StreamParseResult,
    SubtitleItem,
)


class BaseProvider(ABC):
    """可参与聚合搜索的媒体数据源。"""

    name: str
    display_name: str
    supported_categories: list[MediaCategory]
    preferred_engine: EngineType

    @abstractmethod
    async def search(
        self, query: str, filters: dict[str, Any], page: int, settings: AppSettings
    ) -> tuple[list[MediaItem], ProviderHealth]:
        """返回当前页的真实条目及数据源状态。"""


class MovieMetaProvider(Protocol):
    async def get_meta(self, query: str, settings: AppSettings) -> MovieMeta:
        """按名称查找电影元数据。"""


class SubtitleProvider(Protocol):
    name: str
    display_name: str

    async def search(
        self, query: str, imdb_id: str | None, lang: str | None, settings: AppSettings
    ) -> tuple[list[SubtitleItem], ProviderHealth]:
        """查找配套字幕并报告数据源状态。"""


class AsmrProvider(Protocol):
    async def list_tags(self, settings: AppSettings) -> list[AsmrTag]:
        """读取站点提供的标签目录。"""

    async def get_tracks(self, work_id: str, settings: AppSettings) -> AsmrWorkDetail:
        """读取作品详情及其文件树。"""


class StreamSniffer(Protocol):
    async def sniff(self, text: str, settings: AppSettings) -> SniffResponse:
        """识别文本中的媒体链接或资源编号。"""

    async def parse(self, request: StreamParseRequest, settings: AppSettings) -> StreamParseResult:
        """解析流媒体链接的分集和可选画质。"""


class ProviderRegistry:
    """统一注册聚合搜索源和专用解析插件。"""

    def __init__(self) -> None:
        from app.providers.runtime import ProviderRuntime

        self._providers: dict[str, BaseProvider] = {}
        self.movie_meta_provider: MovieMetaProvider | None = None
        self.subtitle_providers: dict[str, SubtitleProvider] = {}
        self.asmr_provider: AsmrProvider | None = None
        self.stream_sniffer: StreamSniffer | None = None
        self.bangumi_provider: Any = None
        self.anilist_provider: Any = None
        self.runtime = ProviderRuntime()

    def register(self, provider: BaseProvider) -> None:
        """按内部名称注册或替换数据源。"""
        self._providers[provider.name.casefold()] = provider

    def get(self, name: str) -> BaseProvider | None:
        """按内部名称查找数据源。"""
        return self._providers.get(name.casefold())

    def for_category(self, category: MediaCategory) -> list[BaseProvider]:
        """列出支持指定媒体分类的数据源。"""
        return [
            provider for provider in self._providers.values() if category in provider.supported_categories
        ]

    def register_subtitle(self, provider: SubtitleProvider) -> None:
        """按内部名称注册或替换字幕数据源。"""
        self.subtitle_providers[provider.name.casefold()] = provider

    async def health_snapshot(self, settings: AppSettings) -> dict[str, Any]:
        """返回全部数据源的健康诊断快照与分类汇总。"""
        return self.runtime.health_snapshot(self, settings)

    async def probe_provider(self, provider_id: str, settings: AppSettings) -> dict[str, Any]:
        """重置指定数据源熔断器并执行单源实时探测。"""
        return await self.runtime.probe_provider(self, provider_id, settings)


def build_http_client(settings: AppSettings, timeout: float = 12.0) -> httpx.AsyncClient:
    """按应用设置创建支持 HTTP 和 SOCKS5 代理的异步客户端。"""
    return httpx.AsyncClient(
        proxy=settings.active_proxy_url or None,
        trust_env=False,
        timeout=httpx.Timeout(timeout),
        follow_redirects=True,
        headers={"User-Agent": f"EveryDownloader/{__version__}"},
    )
