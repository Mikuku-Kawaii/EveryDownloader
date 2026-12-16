"""2026 已验证新数据源与 ProviderRuntime 治理层的离线单元测试。"""

from __future__ import annotations

import json
import time
from datetime import timedelta

import httpx
import pytest
import respx

from app.core.models import AppSettings, AudioSubtype, EngineType, MediaCategory, StreamParseRequest
from app.providers import ProviderRegistry, register_all_providers
from app.providers.anime import AniListProvider, BangumiProvider, MikanProvider, SubsPleaseProvider
from app.providers.audio.asmr_feeds import AsmrFeedProvider
from app.providers.audio.chinese_music import ChineseMusicProvider
from app.providers.audio.game_music import OcRemixProvider
from app.providers.audio.musicbrainz import MusicBrainzClient
from app.providers.audio.new_sources import (
    DeezerProvider,
    HearthisProvider,
    KnabenAudioProvider,
    LibriVoxProvider,
    OpenverseAudioProvider,
)
from app.providers.cloud.link_parser import extract_links
from app.providers.cloud.public_libraries import PublicLibraryDriver, search_library
from app.providers.cloud.resource_search import load_catalog
from app.providers.movie import (
    OpenSubtitlesV3Provider,
    SubHdProvider,
    TmdbProvider,
    XunleiSubtitleProvider,
    YifySubtitlesProvider,
)
from app.providers.movie.catalogs import (
    EztvProvider,
    KnabenAnimeProvider,
    KnabenTvProvider,
    TorrentsCsvProvider,
    YtsProvider,
)
from app.providers.runtime import ProviderRuntime, ProviderSpec
from app.providers.streaming import StreamSniffer, discover_streaming
from app.providers.torrent_feeds import AnimeFeedProvider

pytestmark = pytest.mark.asyncio
SETTINGS = AppSettings()


async def test_provider_runtime_circuit_breaker_and_snapshot(respx_mock):
    """验证三态熔断器（closed -> open 90s -> half_open 单探针 -> closed）、全量注册与健康快照。"""
    runtime = ProviderRuntime()
    runtime.register_spec(ProviderSpec(
        id="demo", name="Demo", category="movie", failure_threshold=2, cooldown_seconds=90.0,
    ))

    async def fail_call():
        raise httpx.ConnectTimeout("timeout")

    _, h1 = await runtime.run_guarded("demo", fail_call, settings=SETTINGS)
    assert not h1.ok and runtime.circuit_state("demo") == "closed"
    _, h2 = await runtime.run_guarded("demo", fail_call, settings=SETTINGS)
    assert not h2.ok and runtime.circuit_state("demo") == "open"

    # open 状态内直接短路，不调用上游
    called = False

    async def should_not_run():
        nonlocal called
        called = True
        return ["x"], h1

    _, short = await runtime.run_guarded("demo", should_not_run, settings=SETTINGS)
    assert not called and not short.ok and "冷却" in (short.message or "")

    # 模拟 90s 冷却到期进入 half_open，单探针成功后恢复 closed
    runtime._circuits["demo"].opened_at_monotonic = time.monotonic() - 91.0
    assert runtime.circuit_state("demo") == "half_open"

    async def ok_call():
        from app.providers.runtime import build_health
        return ["ok"], build_health(ok=True, count=1, status="healthy")

    items, recovered = await runtime.run_guarded("demo", ok_call, settings=SETTINGS)
    assert items == ["ok"] and recovered.ok and runtime.circuit_state("demo") == "closed"

    # 验证 register_all_providers 与 health_snapshot / probe_provider
    registry = ProviderRegistry()
    register_all_providers(registry)
    for expected in (
        "subsplease", "acgnx", "kisssub", "comicat", "knaben_anime",
        "eztv", "torrents_csv", "knaben_tv", "librivox", "deezer",
        "openverse_audio", "hearthis", "knaben_audio",
    ):
        assert registry.get(expected) is not None
    assert {"opensubtitles_v3", "xunlei_sub", "yifysubtitles", "subhd"} <= set(registry.subtitle_providers)

    snap = await registry.health_snapshot(SETTINGS)
    assert snap["ok"] and snap["summary"]["total"] >= 35
    statuses = {row["id"]: row for row in snap["providers"]}
    assert statuses["khinsider"]["status"] == "blocked"
    assert statuses["zimuku"]["status"] == "blocked"
    assert statuses["slskd"]["status"] == "auth_required"

    respx_mock.get("https://api.bgm.tv/calendar").respond(json=[
        {"weekday": {"id": 1}, "items": [{"id": 100, "name_cn": "测试番剧", "rating": {"score": 8.4}}]}
    ])
    probe = await registry.probe_provider("bangumi", SETTINGS)
    assert probe["ok"] and probe["provider"]["status"] == "healthy"


async def test_mikan_does_not_bypass_explicit_proxy(respx_mock):
    """用户启用显式代理失败时，Mikan 绝不静默改走直连。"""
    seen_proxies: list[str] = []

    def fail_proxy(request):
        seen_proxies.append(str(request.url))
        raise httpx.ConnectError("proxy failed")

    respx_mock.get("https://mikanani.me/RSS/Classic").mock(side_effect=fail_proxy)
    respx_mock.get("https://mikanime.tv/RSS/Classic").mock(side_effect=fail_proxy)
    proxied = AppSettings(proxy_enabled=True, proxy_url="http://127.0.0.1:7890")
    _, health = await MikanProvider().search("", {}, 1, proxied)
    assert not health.ok
    # 仅主备各 1 次（共 2 次），绝不额外直连重试
    assert len(seen_proxies) == 2


async def test_anime_new_sources_bangumi_subsplease_anilist_and_feeds(respx_mock):
    """验证 Bangumi.tv 日历/搜索、SubsPlease、AniList GraphQL 与中文 RSS 备镜扩展。"""
    # Bangumi.tv 日历 + v0 搜索
    respx_mock.get("https://api.bgm.tv/calendar").respond(json=[{
        "weekday": {"id": 5},
        "items": [{"id": 390200, "name": "Test", "name_cn": "芙莉莲", "rating": {"score": 9.1}, "images": {"large": "http://lain.bgm.tv/l.jpg"}}],
    }])
    bgm = BangumiProvider()
    wall = await bgm.list_bangumi("fri", "", SETTINGS)
    assert not wall.is_fallback and wall.total == 1
    assert wall.items[0].title == "芙莉莲" and wall.items[0].cover_url == "https://lain.bgm.tv/l.jpg"
    assert "9.1" in wall.items[0].update_text and "mikanani.me/RSS/Search" in wall.items[0].rss_url

    respx_mock.post("https://api.bgm.tv/v0/search/subjects").respond(json={
        "data": [{"id": 42, "name": "Frieren", "name_cn": "葬送的芙莉莲", "date": "2023-09-29", "rating": {"score": 9.2}}]
    })
    searched = await bgm.list_bangumi("all", "芙莉莲", SETTINGS)
    assert searched.total == 1 and searched.items[0].bangumi_id == "42"

    # SubsPlease
    magnet_1080 = "magnet:?xt=urn:btih:" + ("ab" * 20) + "&xl=1048576"
    respx_mock.get("https://subsplease.org/api/", params={"tz": "Asia/Shanghai", "f": "latest"}).respond(json={
        "Frieren - 01": {
            "show": "Frieren", "episode": "01", "release_date": "Fri, 12 Dec 2026 20:00:00 +0800",
            "image_url": "/wp-content/uploads/frieren.jpg",
            "downloads": [{"res": "1080", "magnet": magnet_1080}],
        }
    })
    sp_items, sp_health = await SubsPleaseProvider().search("", {}, 1, SETTINGS)
    assert sp_health.ok and len(sp_items) == 1
    assert sp_items[0].size_bytes == 1048576 and sp_items[0].metadata.subgroup == "SubsPlease"

    # AniList GraphQL
    respx_mock.post("https://graphql.anilist.co").respond(json={
        "data": {"Page": {"media": [{
            "id": 154587, "title": {"romaji": "Sousou no Frieren", "native": "葬送のフリーレン", "english": "Frieren"},
            "episodes": 28, "averageScore": 90, "seasonYear": 2023, "coverImage": {"large": "https://s4.anilist.co/f.jpg"},
        }]}}
    })
    al = await AniListProvider().search_anime("Frieren", SETTINGS)
    assert len(al) == 1 and al[0]["english"] == "Frieren" and al[0]["score"] == 90

    # DMHY 备镜切换 & 爱恋/AcgnX
    respx_mock.get("https://share.dmhy.org/topics/rss/sort_id/2/rss.xml").respond(503)
    respx_mock.get("https://dmhy.anoneko.com/topics/rss/rss.xml").respond(text="""
        <rss><channel><item><title>[LoliHouse] 测试动画 - 01 [1080p]</title>
        <enclosure url="magnet:?xt=urn:btih:cccccccccccccccccccccccccccccccccccccccc" type="application/x-bittorrent"/>
        </item></channel></rss>""")
    dmhy_feed = AnimeFeedProvider(
        "dmhy", "动漫花园",
        ("https://share.dmhy.org/topics/rss/sort_id/2/rss.xml", "https://dmhy.anoneko.com/topics/rss/rss.xml"),
        MediaCategory.ANIME,
    )
    dmhy_items, dmhy_health = await dmhy_feed.search("", {}, 1, SETTINGS)
    assert dmhy_health.ok and len(dmhy_items) == 1

    respx_mock.get("https://kisssub.org/rss.xml").respond(text="""
        <rss><channel><item><title>[喵萌奶茶屋] 魔女 - 11 [1080p]</title>
        <enclosure url="http://v2.uploadbt.com/?r=down&amp;hash=6efc5753c6467b8f55388169329d43afeff2c145" type="application/x-bittorrent"/>
        </item></channel></rss>""")
    kiss_items, kiss_health = await AnimeFeedProvider("kisssub", "爱恋动漫", "https://kisssub.org/rss.xml", MediaCategory.ANIME).search("", {}, 1, SETTINGS)
    assert kiss_health.ok and kiss_items[0].download_payload.magnet.startswith("magnet:?xt=urn:btih:6efc5753")

    # Knaben Anime
    knaben_route = respx_mock.post("https://api.knaben.org/v1").respond(json={"hits": [{
        "title": "Frieren Complete 1080p", "hash": "dd" * 20, "bytes": 2048, "seeders": 99,
    }]})
    ka_items, ka_health = await KnabenAnimeProvider().search("Frieren", {}, 1, SETTINGS)
    assert ka_health.ok and len(ka_items) == 1
    assert json.loads(knaben_route.calls.last.request.content)["hide_xxx"] is True


async def test_movie_tv_and_subtitles_2026_sources(respx_mock):
    """验证 YTS 新端、EZTV、Torrents-CSV、Knaben TV、Cinemeta/TVMaze 与直链字幕新源。"""
    # YTS 切新端 + yts.rs 备镜
    respx_mock.get("https://movies-api.accel.li/api/v2/list_movies.json").respond(502)
    respx_mock.get("https://yts.rs/api/v2/list_movies.json").respond(json={
        "status": "ok",
        "data": {"movies": [{"title_long": "Dune: Part Two (2024)", "imdb_code": "tt15239678",
                             "torrents": [{"quality": "1080p", "type": "web", "hash": "aa" * 20, "seeds": 500, "size_bytes": 2000}]}]},
    })
    yts_items, yts_health = await YtsProvider().search("Dune", {}, 1, SETTINGS)
    assert yts_health.ok and len(yts_items) == 1 and yts_items[0].metadata.imdb_id == "tt15239678"

    # EZTV + Torrents-CSV + Knaben TV
    respx_mock.get("https://eztvx.to/api/get-torrents").respond(json={"torrents": [{
        "title": "Breaking Bad S01E01 1080p", "hash": "bb" * 20, "imdb_id": "0903747", "season": "1", "episode": "1", "seeds": 120, "size_bytes": 1000,
    }]})
    eztv_items, eztv_health = await EztvProvider().search("tt0903747", {}, 1, SETTINGS)
    assert eztv_health.ok and eztv_items[0].metadata.imdb_id == "tt0903747"

    respx_mock.get("https://torrents-csv.com/service/search").respond(json={"torrents": [{
        "name": "Inception (2010) 1080p", "infohash": "cc" * 20, "size_bytes": 4096, "seeders": 320, "created_unix": 1700000000,
    }]})
    tcsv_items, tcsv_health = await TorrentsCsvProvider().search("Inception", {}, 1, SETTINGS)
    assert tcsv_health.ok and tcsv_items[0].seeders == 320

    ktv_route = respx_mock.post("https://api.knaben.org/v1").respond(json={"hits": [{
        "category": "TV Shows", "title": "Severance S02E01 1080p", "hash": "ee" * 20, "bytes": 5000, "seeders": 88,
    }]})
    ktv_items, ktv_health = await KnabenTvProvider().search("Severance", {}, 1, SETTINGS)
    assert ktv_health.ok and len(ktv_items) == 1
    req_body = json.loads(ktv_route.calls.last.request.content)
    assert req_body["categories"] == [2000000] and req_body["hide_xxx"] is True and req_body["hide_unsafe"] is True

    # TVMaze 补全剧集元数据 & 分集
    respx_mock.get(host="v3.sg.media-imdb.com").respond(json={"d": []})
    respx_mock.get(host="v3-cinemeta.strem.io").respond(404)
    respx_mock.get("https://api.tvmaze.com/search/shows").respond(json=[{
        "show": {"name": "Breaking Bad", "premiered": "2008-01-20", "rating": {"average": 9.2},
                 "externals": {"imdb": "tt0903747"}, "summary": "<p>High school chemistry teacher.</p>"}
    }])
    tv_meta = await TmdbProvider().get_meta("Breaking Bad", SETTINGS)
    assert not tv_meta.is_fallback and tv_meta.imdb_id == "tt0903747" and tv_meta.tmdb_rating == 9.2
    assert tv_meta.overview == "High school chemistry teacher."

    # 字幕语言映射 + OpenSubtitles v3 + 迅雷公开字幕 + SubHD external_url
    respx_mock.get("https://yifysubtitles.ch/movie-imdb/tt15239678").respond(text="""
        <table class="other-subs"><tbody>
          <tr><td class="sub-lang">English</td><td class="rating-cell">5</td><td><a href="/subtitles/dune-en">subtitle Dune.EN</a></td></tr>
          <tr><td class="sub-lang">Japanese</td><td class="rating-cell">2</td><td><a href="/subtitles/dune-ja">subtitle Dune.JA</a></td></tr>
          <tr><td class="sub-lang">Korean</td><td class="rating-cell">1</td><td><a href="/subtitles/dune-ko">subtitle Dune.KO</a></td></tr>
        </tbody></table>""")
    yify_items, _ = await YifySubtitlesProvider().search("Dune", "tt15239678", None, SETTINGS)
    assert {i.language for i in yify_items} == {"英语", "日语", "韩语"}

    respx_mock.get("https://opensubtitles-v3.strem.io/subtitles/series/tt0903747:1:1.json").respond(json={
        "subtitles": [{"id": "101", "url": "https://subs.strem.io/101.srt", "lang": "zho", "subtitleFileName": "BB.S01E01.chs.srt"}]
    })
    osv3_items, osv3_health = await OpenSubtitlesV3Provider().search("Breaking Bad", "tt0903747:1:1", None, SETTINGS)
    assert osv3_health.ok and osv3_items[0].language == "简体中文" and osv3_items[0].download_url == "https://subs.strem.io/101.srt"

    respx_mock.get("https://api-shoulei-ssl.xunlei.com/oracle/subtitle").respond(json={"code": 0, "data": [
        {"cid": "abc123", "name": "沙丘2.简体.ass", "ext": "ass", "url": "https://cdn.xunlei.example/dune.ass", "languages": ["简体"]},
    ]})
    xl_items, xl_health = await XunleiSubtitleProvider().search("沙丘2", None, None, SETTINGS)
    assert xl_health.ok and xl_items[0].format == "ASS" and xl_items[0].language == "简体中文"

    respx_mock.get("https://subhd.tv/search/Dune").respond(text='<main><div class="card"><a href="/a/xyz1">Dune.srt</a><span>简体</span></div></main>')
    subhd_items, subhd_health = await SubHdProvider().search("Dune", None, None, SETTINGS)
    assert subhd_health.ok and subhd_items[0].download_url is None
    if hasattr(subhd_items[0], "direct_download"):
        assert subhd_items[0].direct_download is False and subhd_items[0].external_url == "https://subhd.tv/a/xyz1"


async def test_audio_2026_new_sources_and_fixes(respx_mock):
    """验证 OC ReMix OST、动态播客、LibriVox、MusicBrainz、Deezer、Openverse、Hearthis、Knaben FLAC 与 QQ 音乐直下过滤。"""
    # OcRemix OST subtype
    respx_mock.get("https://bt.ocremix.org/").respond(text="""
        <table><tr><td class="colName"><a href="/files/ff7.torrent">FF7 Remix [FLAC]</a></td>
        <td class="colCategory">Albums</td><td class="colSize">500 MB</td><td class="colSeeds">12</td></tr></table>""")
    oc_items, oc_health = await OcRemixProvider().search("FF7", {"subtype": AudioSubtype.OST}, 1, SETTINGS)
    assert oc_health.ok and oc_items[0].subtype == AudioSubtype.OST

    # QQ 音乐 direct_only 过滤不混入可直下列表
    qq_items, qq_health = await ChineseMusicProvider("qqmusic").search("周杰伦", {"direct_only": True}, 1, SETTINGS)
    assert qq_items == [] and qq_health.ok

    # iTunes Podcasts 动态搜索
    respx_mock.get("https://itunes.apple.com/search", params={"term": "sleep", "entity": "podcast", "limit": 8}).respond(json={
        "results": [{"collectionId": 999, "feedUrl": "https://pod.example.org/sleep.xml"}]
    })
    respx_mock.get("https://pod.example.org/sleep.xml").respond(text="""
        <rss><channel><title>Sleep Pod</title>
        <item><title>Rain 01</title><guid>r1</guid><enclosure url="https://cdn.example/r1.mp3" type="audio/mpeg"/></item>
        </channel></rss>""")
    pod_items, pod_health = await AsmrFeedProvider("podcasts").search("sleep", {"subtype": AudioSubtype.ASMR}, 1, SETTINGS)
    assert pod_health.ok and pod_items[0].download_payload.url == "https://cdn.example/r1.mp3"

    # LibriVox
    respx_mock.get("https://librivox.org/api/feed/audiobooks").respond(json={"books": [{
        "id": "200", "title": "Alice in Wonderland", "url_zip_file": "https://archive.org/download/alice.zip",
        "language": "English", "totaltime": "03:00:00", "authors": [{"first_name": "Lewis", "last_name": "Carroll"}],
    }]})
    lv_items, lv_health = await LibriVoxProvider().search("Alice", {"subtype": AudioSubtype.ASMR}, 1, SETTINGS)
    assert lv_health.ok and lv_items[0].download_payload.url == "https://archive.org/download/alice.zip"

    # MusicBrainz + Cover Art Archive
    mbid = "c45b6590-27bb-4b11-b507-7f88d29b5cb5"
    respx_mock.get("https://musicbrainz.org/ws/2/release-group/").respond(json={
        "release-groups": [{"id": mbid, "title": "NieR Automata", "artist-credit": [{"name": "Keiichi Okabe"}]}]
    })
    respx_mock.get(f"https://coverartarchive.org/release-group/{mbid}").respond(json={
        "images": [{"front": True, "thumbnails": {"500": "https://coverartarchive.org/img/500.jpg"}}]
    })
    mb = MusicBrainzClient()
    groups = await mb.search_release_groups("NieR Automata", SETTINGS)
    cover = await mb.get_cover_art(mbid, SETTINGS)
    assert groups[0]["mbid"] == mbid and cover == "https://coverartarchive.org/img/500.jpg"

    # Deezer / Openverse Audio / Hearthis / Knaben FLAC
    respx_mock.get("https://api.deezer.com/search/album").respond(json={"data": [{
        "id": 302127, "title": "Discovery", "link": "https://www.deezer.com/album/302127",
        "cover_xl": "https://cdn-images.dzcdn.net/cover.jpg", "artist": {"name": "Daft Punk"},
    }]})
    dz_items, _ = await DeezerProvider().search("Daft Punk", {}, 1, SETTINGS)
    assert dz_items[0].metadata.model_extra["access_mode"] == "preview"

    respx_mock.get("https://api.openverse.org/v1/audio/").respond(json={"results": [{
        "id": "ov1", "title": "Rain Loop", "url": "https://cdn.freesound.org/rain.wav", "creator": "InspectorJ", "license": "by", "filetype": "wav",
    }]})
    ov_items, _ = await OpenverseAudioProvider().search("rain", {}, 1, SETTINGS)
    assert ov_items[0].download_payload.url == "https://cdn.freesound.org/rain.wav"

    respx_mock.get("https://api-v2.hearthis.at/search/").respond(json=[
        {"id": "1", "title": "Skip", "downloadable": "0", "download_url": "https://hearthis.at/skip.mp3"},
        {"id": "2", "title": "Ambient Mix", "downloadable": "1", "download_url": "https://hearthis.at/mix.flac", "user": {"username": "DJ"}},
    ])
    ht_items, _ = await HearthisProvider().search("ambient", {}, 1, SETTINGS)
    assert len(ht_items) == 1 and ht_items[0].download_payload.url == "https://hearthis.at/mix.flac"

    respx_mock.post("https://api.knaben.org/v1").respond(json={"hits": [{
        "title": "Pink Floyd - Dark Side (FLAC)", "hash": "ff" * 20, "bytes": 400000000, "seeders": 75,
    }]})
    ka_items, _ = await KnabenAudioProvider().search("Pink Floyd", {}, 1, SETTINGS)
    assert ka_items[0].quality_tags == ["FLAC"]


async def test_streaming_sniffer_and_discover_2026(respx_mock, monkeypatch):
    """验证 NicoNico/SoundCloud/PeerTube/Archive 嗅探、Vimeo Cookie 提示与站内发现三源。"""
    sniffer = StreamSniffer()
    for url, expected_provider in (
        ("https://www.nicovideo.jp/watch/sm41234567", "nicovideo"),
        ("https://soundcloud.com/artist/track", "soundcloud"),
        ("https://my.peertube.example/videos/watch/b29290cc-dc51-4a12-bcb2-2aa5fece7605", "peertube"),
        ("https://archive.org/details/BigBuckBunny", "archive_video"),
    ):
        sniffed = await sniffer.sniff(url, SETTINGS)
        assert sniffed.matched and sniffed.provider == expected_provider and sniffed.engine == EngineType.YTDLP

    from app.providers.audio import SourceUnavailable
    from app.providers.streaming import sniffer as sniffer_mod

    monkeypatch.setattr(sniffer_mod, "ytdlp_info", lambda *a, **kw: (_ for _ in ()).throw(SourceUnavailable("Vimeo 需要 Cookie")))
    respx_mock.get("https://vimeo.com/api/oembed.json").respond(json={"title": "Vimeo Film", "author_name": "Creator"})
    parsed_vimeo = await sniffer.parse(StreamParseRequest(url="https://vimeo.com/123456"), SETTINGS)
    assert parsed_vimeo.title == "Vimeo Film" and "Cookie" in parsed_vimeo.cookie_hint

    # Bilibili 发现（热门 + 搜索）
    respx_mock.get("https://api.bilibili.com/x/frontend/finger/spi").respond(json={"code": 0, "data": {"b_3": "test-buvid3"}})
    respx_mock.get("https://api.bilibili.com/x/web-interface/search/type").respond(json={"code": 0, "data": {"result": [
        {"bvid": "BV1xx411c7mD", "title": "<em class=\"keyword\">ASMR</em> 雨声", "author": "UP主", "duration": "10:00", "pic": "http://i0.hdslb.com/a.jpg"}
    ]}})
    bili_res = await discover_streaming("bilibili", q="ASMR", settings=SETTINGS)
    assert bili_res["total"] == 1 and bili_res["items"][0].title == "ASMR 雨声" and bili_res["items"][0].preferred_engine == EngineType.BBDOWN

    # NicoNico 发现
    respx_mock.get("https://snapshot.search.nicovideo.jp/api/v2/snapshot/video/contents/search").respond(json={"data": [
        {"contentId": "sm9", "title": "レッツゴー！陰陽師", "lengthSeconds": 320, "viewCounter": 999999, "thumbnailUrl": "https://nicovideo.cdn.nimg.jp/t.jpg"}
    ]})
    nico_res = await discover_streaming("niconico", q="陰陽師", settings=SETTINGS)
    assert nico_res["total"] == 1 and nico_res["items"][0].download_payload.url == "https://www.nicovideo.jp/watch/sm9"

    # PeerTube SepiaSearch
    respx_mock.get("https://sepiasearch.org/api/v1/search/videos").respond(json={"data": [{
        "uuid": "uuid-1", "name": "Blender Film", "url": "https://video.blender.org/w/abc", "duration": 120,
        "thumbnailUrl": "https://sepiasearch.org/t.jpg", "channel": {"displayName": "Blender Studio"},
    }]})
    pt_res = await discover_streaming("peertube", q="blender", settings=SETTINGS)
    assert pt_res["total"] == 1 and pt_res["items"][0].download_payload.url == "https://video.blender.org/w/abc"


async def test_public_libraries_2026_and_cloud_debrand(respx_mock):
    """验证 GitHub 搜索、HF Models、ModelScope、电子书/论文/图库/APK 公开库与去品牌化。"""
    # GitHub 搜索
    respx_mock.get("https://api.github.com/search/repositories").respond(json={"items": [
        {"full_name": "yt-dlp/yt-dlp", "html_url": "https://github.com/yt-dlp/yt-dlp", "stargazers_count": 90000, "description": "video downloader"}
    ]})
    gh_res = await search_library(SETTINGS, "github_search", "yt-dlp")
    assert gh_res.total == 1 and gh_res.items[0].url == "https://github.com/yt-dlp/yt-dlp"

    # HuggingFace Models 解析与下载
    hf_link, ms_link = extract_links("https://huggingface.co/Qwen/Qwen2.5-0.5B https://modelscope.cn/models/Qwen/Qwen2.5-0.5B")
    assert hf_link.share_id == "models:Qwen/Qwen2.5-0.5B" and ms_link.platform == "modelscope"

    rev = "a" * 40
    respx_mock.get("https://huggingface.co/api/models/Qwen/Qwen2.5-0.5B").respond(json={"id": "Qwen/Qwen2.5-0.5B", "sha": rev, "private": False})
    respx_mock.get(f"https://huggingface.co/api/models/Qwen/Qwen2.5-0.5B/tree/{rev}").respond(json=[
        {"type": "file", "path": "model.safetensors", "size": 1000}
    ])
    respx_mock.get("https://modelscope.cn/api/v1/models/Qwen/Qwen2.5-0.5B/repo/files").respond(json={"Code": 200, "Data": {"Files": [
        {"Path": "config.json", "Name": "config.json", "Type": "blob", "Size": 512}
    ]}})
    async with httpx.AsyncClient() as client:
        driver = PublicLibraryDriver(client)
        hf_list = await driver.parse(hf_link, "")
        assert (await driver.resolve(hf_link, hf_list.items[0])).download_url == f"https://huggingface.co/Qwen/Qwen2.5-0.5B/resolve/{rev}/model.safetensors"
        ms_list = await driver.parse(ms_link, "")
        assert (await driver.resolve(ms_link, ms_list.items[0])).download_url == "https://modelscope.cn/models/Qwen/Qwen2.5-0.5B/resolve/master/config.json"

    # Gutendex / OpenLibrary / Standard Ebooks / arXiv / Wikimedia / Openverse / F-Droid / Archive Texts
    respx_mock.get("https://gutendex.com/books/").respond(json={"results": [
        {"id": 11, "title": "Alice", "authors": [{"name": "Carroll"}], "formats": {"application/epub+zip": "https://www.gutenberg.org/ebooks/11.epub.images"}}
    ]})
    assert (await search_library(SETTINGS, "gutendex", "Alice")).items[0].url.endswith(".epub.images")

    respx_mock.get("https://openlibrary.org/search.json").respond(json={"docs": [
        {"key": "/works/OL1W", "title": "Dune", "ia": ["dune0000herb"], "cover_i": 123}
    ]})
    assert (await search_library(SETTINGS, "openlibrary", "Dune")).items[0].url == "https://archive.org/details/dune0000herb"

    respx_mock.get("https://standardebooks.org/feeds/atom/new-releases").respond(text="""
        <feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Frankenstein</title><author><name>Mary Shelley</name></author>
        <link rel="enclosure" type="application/epub+zip" href="https://standardebooks.org/ebooks/mary-shelley/frankenstein/downloads/epub.epub"/></entry></feed>""")
    assert (await search_library(SETTINGS, "standard_ebooks", "Frankenstein")).total == 1

    respx_mock.get("https://export.arxiv.org/api/query").respond(text="""
        <feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/1706.03762</id><title>Attention Is All You Need</title>
        <link title="pdf" type="application/pdf" href="https://arxiv.org/pdf/1706.03762"/></entry></feed>""")
    assert (await search_library(SETTINGS, "arxiv", "Attention")).items[0].url == "https://arxiv.org/pdf/1706.03762"

    respx_mock.get("https://commons.wikimedia.org/w/api.php").respond(json={"query": {"pages": {
        "1": {"title": "File:Mountain.jpg", "imageinfo": [{"url": "https://upload.wikimedia.org/m.jpg", "mime": "image/jpeg"}]}
    }}})
    assert (await search_library(SETTINGS, "wikimedia", "Mountain")).items[0].url == "https://upload.wikimedia.org/m.jpg"

    respx_mock.get("https://api.openverse.org/v1/images/").respond(json={"results": [
        {"id": "img1", "title": "Forest", "url": "https://img.example/forest.jpg"}
    ]})
    assert (await search_library(SETTINGS, "openverse", "Forest")).total == 1

    respx_mock.get("https://search.f-droid.org/api/search_apps").respond(json={"apps": [
        {"name": "VLC", "summary": "Media player", "url": "https://f-droid.org/en/packages/org.videolan.vlc"}
    ]})
    assert (await search_library(SETTINGS, "fdroid", "vlc")).total == 1

    respx_mock.get("https://archive.org/advancedsearch.php").respond(json={"response": {"docs": [
        {"identifier": "text_item", "title": "Open Book"}
    ]}})
    assert (await search_library(SETTINGS, "archive_texts", "book")).items[0].platform == "archive_texts"

    # 去品牌化验证：面向用户的错误/状态不再暴露 "文析"
    respx_mock.get("https://pan.dr7786.top/api/v1/resources/catalog").respond(403, json={"code": "BLOCKED"})
    with pytest.raises(Exception) as exc_info:
        await load_catalog(SETTINGS, refresh=False)
    assert "文析" not in str(exc_info.value) and "聚合公开网盘" in str(exc_info.value)


async def test_librivox_cover_bandcamp_healthy_and_anime_cover_enrichment(respx_mock):
    """验证 LibriVox IA 封面提取、Bandcamp 默认发现页健康态及动漫/音频封面远程补全。"""
    from app.api.search_routes import _fill_anime_covers_remote
    from app.core.cache import ApiResponseCache
    from app.core.models import EngineType, MediaCategory, MediaItem
    from app.providers.audio.bandcamp import BandcampProvider
    from app.providers.audio.new_sources import LibriVoxProvider

    respx_mock.get("https://librivox.org/api/feed/audiobooks").respond(json={"books": [{
        "id": "55",
        "title": "Dune Read",
        "url_zip_file": "https://archive.org/download/dune_book_55/dune.zip",
        "url_iarchive": "https://archive.org/details/dune_book_55",
        "language": "English",
    }]})
    lv_items, lv_health = await LibriVoxProvider().search("", {"subtype": AudioSubtype.ASMR}, 1, SETTINGS)
    assert lv_health.ok and lv_items[0].cover_url == "https://archive.org/services/img/dune_book_55"

    respx_mock.post("https://bandcamp.com/api/discover/1/discover_web").respond(json={
        "results": [{"title": "Moonlight", "band_name": "Kana", "item_url": "https://kana.bandcamp.com/album/moonlight"}],
    })
    bc_items, bc_browse = await BandcampProvider().search("", {}, 1, SETTINGS)
    assert len(bc_items) == 1 and bc_browse.status == "healthy" and bc_browse.message is None
    _, bc_kw = await BandcampProvider().search("electronic", {}, 1, SETTINGS)
    assert bc_kw.status == "degraded"

    respx_mock.get("https://api.bgm.tv/search/subject/Frieren").respond(json={
        "list": [{"id": 10, "images": {"large": "http://lain.bgm.tv/pic/frieren.jpg"}}],
    })
    anime_item = MediaItem(
        id="n-1",
        provider="nyaa",
        category=MediaCategory.ANIME,
        title="[SubsPlease] Frieren - 01 (1080p) [ABC12345].mkv",
        preferred_engine=EngineType.ARIA2,
    )
    await _fill_anime_covers_remote([anime_item], SETTINGS, ApiResponseCache())
    assert anime_item.cover_url == "https://lain.bgm.tv/pic/frieren.jpg"
