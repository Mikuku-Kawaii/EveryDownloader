"""音频源共用的搜索状态与注册入口。"""

from abc import abstractmethod
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from app.core.models import AppSettings, AudioSubtype, MediaCategory, MediaItem, ProviderHealth
from app.providers.base import BaseProvider, ProviderRegistry


def item_id(source: str, key: str) -> str:
    """按来源和资源标识生成稳定的列表主键。"""
    return f"{source}-{sha256(key.encode()).hexdigest()[:20]}"


def duration_text(seconds: int | float | None) -> str | None:
    """将音视频时长转换为分秒或时分秒。"""
    if not isinstance(seconds, (int, float)) or seconds < 0:
        return None
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def http_url(base: str, href: str | None) -> str | None:
    """补全站点相对地址，只保留 HTTP 媒体链接。"""
    if not href:
        return None
    url = urljoin(base, href)
    parts = urlsplit(url)
    return url if parts.scheme in {"http", "https"} and parts.hostname else None


def html_page(response: httpx.Response) -> BeautifulSoup:
    """读取站点 HTML，并报告返回成功状态的人机验证页。"""
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    if soup.select_one("#challenge-form, .g-recaptcha, #cf-challenge-running") or (
        soup.title and soup.title.get_text(strip=True).casefold() in {"just a moment...", "attention required!"}
    ):
        raise ValueError("站点要求完成访问验证，请检查代理或稍后重试")
    return soup


def failure_message(exc: Exception) -> str:
    """将上游故障转换为可读状态，避免回显 URL 中的凭据。"""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return f"远端返回 HTTP {status}，请检查访问权限、代理或稍后重试"
    if isinstance(exc, (httpx.RequestError, TimeoutError)):
        return "暂时无法连接数据源，请检查网络或代理"
    if isinstance(exc, SourceUnavailable):
        return str(exc)
    return "数据源响应无效或要求访问验证，请检查代理或稍后重试"


class SourceUnavailable(ValueError):
    """可以直接展示给用户的数据源状态。"""


class AlbumProvider(BaseProvider):
    """统一处理专辑子频道、网络异常和离线条目。"""

    supported_categories = [MediaCategory.AUDIO]
    subtype = AudioSubtype.ALBUM
    sample_title: str
    sample_formats: tuple[str, ...] = ()

    async def search(
        self, query: str, filters: dict[str, Any], page: int, settings: AppSettings
    ) -> tuple[list[MediaItem], ProviderHealth]:
        """获取当前页专辑，区分空结果与不可用数据源。"""
        if filters.get("subtype") == AudioSubtype.ASMR:
            return [], ProviderHealth(ok=True)
        try:
            items = await self.fetch_albums(query.strip(), filters, page, settings)
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, TimeoutError) as exc:
            sample = MediaItem(
                id=f"{self.name}-sample", provider=self.name, category=MediaCategory.AUDIO,
                subtype=self.subtype, title=f"{self.sample_title}（离线示例）",
                subtitle=self.display_name, preferred_engine=self.preferred_engine,
                quality_tags=list(self.sample_formats), metadata={"formats": list(self.sample_formats)},
            )
            items = [sample] if page == 1 and query.strip().casefold() in self.sample_title.casefold() else []
            return items, ProviderHealth(ok=False, count=len(items), message=failure_message(exc))
        return items, ProviderHealth(ok=True, count=len(items))

    @abstractmethod
    async def fetch_albums(
        self, query: str, filters: dict[str, Any], page: int, settings: AppSettings
    ) -> list[MediaItem]:
        """从当前数据源读取在线专辑。"""


def register_audio_providers(registry: ProviderRegistry, bin_dir: Path | None = None, *, cache=None) -> None:
    """注册专辑、OST、ASMR、播客与有声书全部音频来源。"""
    from .asmr_one import AsmrOneProvider
    from .asmr_feeds import ASMR_FEEDS, AsmrFeedProvider
    from .japanese_asmr import JapaneseAsmrProvider
    from .bandcamp import BandcampProvider
    from .bilibili_music import BilibiliMusicProvider
    from .chinese_music import ChineseMusicProvider
    from .youtube_music import YoutubeMusicProvider
    from .game_music import OcRemixProvider, ZopharProvider
    from .khinsider import KhinsiderProvider
    from .new_sources import (
        DeezerProvider,
        HearthisProvider,
        KnabenAudioProvider,
        LibriVoxProvider,
        OpenverseAudioProvider,
    )
    from .nyaa_audio import NyaaAudioProvider
    from .slskd_search import SlskdSearchProvider
    from app.providers.archive import ArchiveProvider
    from app.providers.torrent_feeds import AnimeFeedProvider

    asmr = AsmrOneProvider(bin_dir)
    for provider in (
        BilibiliMusicProvider(cache),
        NyaaAudioProvider(cache),
        KhinsiderProvider(),
        BandcampProvider(cache),
        SlskdSearchProvider(),
        asmr,
        asmr.youtube,
        JapaneseAsmrProvider(cache),
        *(AsmrFeedProvider(name, cache) for name in ASMR_FEEDS),
        AnimeFeedProvider(
            "dmhy_music",
            "动漫花园音乐",
            (
                "https://share.dmhy.org/topics/rss/sort_id/43/rss.xml",
                "https://dmhy.anoneko.com/topics/rss/sort_id/43/rss.xml",
            ),
            MediaCategory.AUDIO,
            cache,
        ),
        ZopharProvider(cache),
        OcRemixProvider(cache),
        ArchiveProvider(MediaCategory.AUDIO, cache),
        ChineseMusicProvider("netease", cache),
        ChineseMusicProvider("qqmusic", cache),
        YoutubeMusicProvider(cache),
        AsmrFeedProvider("youtube_channels", cache),
        AsmrFeedProvider("podcasts", cache),
        LibriVoxProvider(cache),
        DeezerProvider(cache),
        OpenverseAudioProvider(cache),
        HearthisProvider(cache),
        KnabenAudioProvider(cache),
    ):
        registry.register(provider)
    registry.asmr_provider = asmr
