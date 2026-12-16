"""音频直连可下载源 BilibiliMusicProvider、direct_only 过滤与融合搜索可下载优先测试。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import httpx
import pytest
import respx

from app.api import search_routes
from app.config import Settings
from app.core.models import AppSettings, AudioSubtype, EngineType, MediaCategory, MediaItem, ProviderHealth
from app.main import create_app
from app.providers import BaseProvider, ProviderRegistry
from app.providers.audio.bilibili_music import BilibiliMusicProvider

pytestmark = pytest.mark.asyncio
SETTINGS = AppSettings()


@pytest.fixture
def config(tmp_path):
    """为每个接口测试创建独立数据目录。"""
    return Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "audio.sqlite",
        bin_dir=tmp_path / "bin",
        session_token="",
    )


@asynccontextmanager
async def open_api(app):
    """在 ASGI 生命周期内打开测试客户端。"""
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver",
        ) as client:
            yield client


async def test_bilibili_music_ranking_search_and_quality_filter(respx_mock):
    """验证 B站音乐榜单、音乐区关键词检索、<em> 清洗、HTTPS 封面及无损筛选。"""
    respx_mock.get("https://api.bilibili.com/x/frontend/finger/spi").respond(
        json={"code": 0, "data": {"b_3": "b3-audio-token"}},
    )
    respx_mock.get(
        "https://api.bilibili.com/x/web-interface/ranking/v2",
        params={"rid": 3, "type": "all"},
    ).respond(json={
        "code": 0,
        "data": {
            "list": [
                {
                    "bvid": "BV1xx411c7mD",
                    "title": "普通流行单曲",
                    "duration": 215,
                    "pubdate": 1700000000,
                    "pic": "//i0.hdslb.com/bfs/archive/pop.jpg",
                    "owner": {"name": "音乐UP"},
                },
                {
                    "bvid": "BV1yy411c7mD",
                    "title": "葬送的芙莉莲 OST 【无损 FLAC】",
                    "duration": "04:12",
                    "pubdate": 1700000500,
                    "pic": "http://i1.hdslb.com/bfs/archive/ost.jpg",
                    "owner": {"name": "OST收藏"},
                },
            ],
        },
    })
    respx_mock.get(
        "https://api.bilibili.com/x/web-interface/search/type",
        params={"search_type": "video", "tids": 3, "keyword": "王菲 尘埃", "page": 1},
    ).respond(json={
        "code": 0,
        "data": {
            "result": [
                {
                    "bvid": "BV11sCRzdEA2",
                    "title": "<em class=\"keyword\">王菲</em>《<em class=\"keyword\">尘埃</em>》官方现场音轨",
                    "author": "经典现场君",
                    "duration": "03:48",
                    "pubdate": 1700001000,
                    "pic": "//i2.hdslb.com/bfs/archive/faye.jpg",
                },
            ],
        },
    })

    provider = BilibiliMusicProvider()
    rank_items, rank_health = await provider.search("", {"subtype": AudioSubtype.ALBUM}, 1, SETTINGS)
    assert rank_health.ok and len(rank_items) == 2
    assert rank_items[0].preferred_engine == EngineType.BBDOWN
    assert rank_items[0].cover_url == "https://i0.hdslb.com/bfs/archive/pop.jpg"
    assert rank_items[0].metadata.model_extra.get("access_mode") == "download"
    assert rank_items[0].download_payload.url == "https://www.bilibili.com/video/BV1xx411c7mD"
    assert rank_items[1].subtype == AudioSubtype.OST
    assert rank_items[1].cover_url == "https://i1.hdslb.com/bfs/archive/ost.jpg"

    lossless_items, lossless_health = await provider.search(
        "", {"subtype": AudioSubtype.ALBUM, "quality": "无损 FLAC"}, 1, SETTINGS,
    )
    assert lossless_health.ok and [item.title for item in lossless_items] == ["葬送的芙莉莲 OST 【无损 FLAC】"]

    search_items, search_health = await provider.search("王菲 尘埃", {"subtype": AudioSubtype.ALBUM}, 1, SETTINGS)
    assert search_health.ok and len(search_items) == 1
    assert search_items[0].title == "王菲《尘埃》官方现场音轨"
    assert search_items[0].metadata.artist == "经典现场君"
    assert search_items[0].cover_url == "https://i2.hdslb.com/bfs/archive/faye.jpg"


async def test_search_direct_only_and_unified_downloadable_priority(config, monkeypatch):
    """验证 direct_only=true 过滤外链与试听项、跳过纯浏览源，且融合搜索优先保留可下载音频。"""
    called_sources: list[str] = []

    class StubAudioSource(BaseProvider):
        supported_categories = [MediaCategory.AUDIO]
        preferred_engine = EngineType.HTTP_TREE

        def __init__(self, name: str, items: list[MediaItem]):
            self.name = name
            self.display_name = name
            self._items = items

        async def search(self, query, filters, page, settings):
            called_sources.append(self.name)
            return list(self._items), ProviderHealth(ok=True, count=len(self._items))

    registry = ProviderRegistry()
    registry.register(StubAudioSource("qqmusic", [
        MediaItem(
            id="qq-1", provider="qqmusic", category=MediaCategory.AUDIO, subtype=AudioSubtype.SINGLE,
            title="尘埃", subtitle="王菲", preferred_engine=EngineType.HTTP_TREE,
            metadata={"artist": "王菲", "access_mode": "platform", "source_url": "https://y.qq.com/1"},
        ),
    ]))
    registry.register(StubAudioSource("deezer", [
        MediaItem(
            id="dz-1", provider="deezer", category=MediaCategory.AUDIO, subtype=AudioSubtype.SINGLE,
            title="Dust", subtitle="Faye", preferred_engine=EngineType.HTTP_TREE,
            metadata={"artist": "Faye", "access_mode": "preview", "source_url": "https://www.deezer.com/1"},
        ),
    ]))
    registry.register(StubAudioSource("netease", [
        MediaItem(
            id="ne-vip", provider="netease", category=MediaCategory.AUDIO, subtype=AudioSubtype.SINGLE,
            title="VIP曲目", subtitle="歌手", preferred_engine=EngineType.HTTP_TREE,
            metadata={"artist": "歌手", "access_mode": "platform", "source_url": "https://music.163.com/song?id=1"},
        ),
        MediaItem(
            id="ne-free", provider="netease", category=MediaCategory.AUDIO, subtype=AudioSubtype.SINGLE,
            title="免费曲目", subtitle="歌手", preferred_engine=EngineType.HTTP_TREE,
            metadata={"artist": "歌手", "access_mode": "download", "source_url": "https://music.163.com/song?id=2"},
            download_payload={"music_id": "2"},
        ),
    ]))
    registry.register(StubAudioSource("bandcamp", [
        MediaItem(
            id="bc-1", provider="bandcamp", category=MediaCategory.AUDIO, subtype=AudioSubtype.ALBUM,
            title="Ambient Sky", subtitle="Artist", preferred_engine=EngineType.YTDLP,
            metadata={"artist": "Artist", "access_mode": "discover_only", "source_url": "https://a.bandcamp.com/album/sky"},
            download_payload={"url": "https://a.bandcamp.com/album/sky"},
        ),
    ]))

    monkeypatch.setattr(
        search_routes,
        "_search_public_library_group",
        lambda *a, **kw: asyncio.sleep(0, result=([], ProviderHealth(ok=True))),
    )

    async with open_api(create_app(config, providers=registry)) as client:
        # 1. 不传 direct_only 时保持向后兼容，返回全部条目且可下载优先于外链
        full = (await client.get("/api/search", params={"category": "audio", "q": "曲"})).raise_for_status().json()
        assert {item["id"] for item in full["items"]} >= {"ne-free", "ne-vip", "qq-1", "dz-1", "bc-1"}

        # 2. 开启 direct_only=true 后自动跳过 qqmusic/deezer，并剔除 platform/preview，保留 bandcamp 与 free
        called_sources.clear()
        direct = (
            await client.get("/api/search", params={"category": "audio", "q": "曲", "direct_only": "true"})
        ).raise_for_status().json()
        assert "qqmusic" not in called_sources and "deezer" not in called_sources
        assert [item["id"] for item in direct["items"]] == ["ne-free", "bc-1"]
        assert direct["provider_status"]["netease"]["count"] == 1

        # 3. 融合搜索存在可下载音频时，audio 分组只返回可下载项，不出现 platform/preview
        unified = (await client.get("/api/search/unified", params={"q": "曲", "limit_per_category": 4})).raise_for_status().json()
        assert [item["id"] for item in unified["groups"]["audio"]] == ["ne-free", "bc-1"]
