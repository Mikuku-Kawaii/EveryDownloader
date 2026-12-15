"""动画、电影和字幕数据源的 HTTP 契约与失败回退测试。"""

from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx

from app.core.models import AppSettings, EngineType, MediaCategory
from app.providers.anime import MikanProvider, NyaaProvider
from app.providers.movie import (
    OpenSubtitlesProvider, SubHdProvider, TmdbProvider, TpbProvider, ZimukuProvider, search_all_subtitles,
)

pytestmark = pytest.mark.asyncio

_SETTINGS = AppSettings()
_DUNE = "Dune: Part Two"
_IMDB = "tt15239678"
_HASH = "0A" * 20
_NYAA = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:nyaa="https://nyaa.si/xmlns/nyaa"><channel>
  <item>
    <title>[LoliHouse] 葬送的芙莉莲 - 01-28 [1080p HEVC-10bit 简繁内封]</title>
    <link>https://nyaa.si/download/1920182.torrent</link>
    <guid>https://nyaa.si/view/1920182</guid>
    <pubDate>Thu, 24 Oct 2024 18:03:00 +0000</pubDate>
    <nyaa:infoHash>{_HASH}</nyaa:infoHash><nyaa:seeders>428</nyaa:seeders><nyaa:size>14.6 GiB</nyaa:size>
  </item>
  <item>
    <title>[VCB-Studio] 葬送的芙莉莲 - 01 [720P][简体内嵌][FLAC]</title>
    <pubDate>Sat, 26 Oct 2024 11:00:00 +0000</pubDate>
    <nyaa:infoHash>{"bc" * 20}</nyaa:infoHash><nyaa:seeders>624</nyaa:seeders><nyaa:size>512 MiB</nyaa:size>
  </item>
</channel></rss>"""

_MIKAN = f"""<rss version="2.0"><channel>
  <item>
    <title>〖今晚月色真美〗[青之箱 / Ao no Hako][06][WEBrip][1080P][简日双语]</title>
    <link>https://mikanani.me/Home/Episode/{_HASH.lower()}</link>
    <description>星期五</description>
    <torrent xmlns="https://mikanani.me/0.1/">
      <contentLength>309329920</contentLength>
      <pubDate>2024-11-02T04:22:34.857501</pubDate>
    </torrent>
    <enclosure type="application/x-bittorrent" length="0"
      url="/Download/20241102/{_HASH.lower()}.torrent" />
  </item>
</channel></rss>"""

_TPB = [
    {
        "id": "1", "name": "Dune.Part.Two.2024.2160p.UHD.BluRay.REMUX.DV.Atmos & HDR",
        "info_hash": _HASH, "seeders": "512", "size": "73229284147", "added": "1712358120",
    },
    {
        "id": "2", "name": "Dune.Part.Two.2024.1080p.BluRay.x265-QxR",
        "info_hash": "bc" * 20, "seeders": "1240", "size": "6871947674",
    },
    {
        "id": "3", "name": "Dune.Part.Two.2024.2160p.WEB-DL.H.265.Dolby.Vision",
        "info_hash": "de" * 20, "seeders": "890", "size": "20293720474",
    },
    {"id": "0", "name": "No results returned", "info_hash": "0" * 40},
]

_SUBHD = """<main>
  <div class="card">
    <a href="/a/of5u8Q">沙丘2</a>
    <a href="/a/of5u8Q">沙丘2.Dune.Part.Two.2024.BluRay</a>
    <span>官方字幕</span><span>双语</span><span>简体</span><span>英语</span><span>ASS</span>
    <a href="/files/dune.ass" download>下载</a>
    <a href="https://www.imdb.com/title/tt15239678/">IMDb</a>
  </div>
  <div class="card">
    <a href="/a/Mh93C">Dune.Part.Two.官方英文.srt</a><span>英语</span>
  </div>
</main>"""

_ZIMUKU = """<div class="sublist">
  <table><tbody>
    <tr><td><a href="/detail/145.html">Dune.Part.Two.4K.BluRay</a></td>
      <td><img alt="繁体" /><img title="英语" /></td><td>ASS</td><td><a download href="/files/dune.ass">下载</a></td></tr>
    <tr data-imdb-id="tt1160419"><td><a href="/detail/147.html">Dune</a></td>
      <td>简体中文</td><td>SRT</td></tr>
    <tr><td><a href="/detail/146.html">Dune Part II</a></td><td>简体中文</td><td>SRT</td></tr>
  </tbody></table>
</div>"""

_CHALLENGE = '<html><title>安全验证</title><form id="challenge-form">请输入验证码</form></html>'


async def test_nyaa_parses_rss_and_filters_using_desktop_values():
    """提取 Nyaa RSS 字段和 Magnet，并应用星期、画质和字幕条件。"""
    provider = NyaaProvider()
    filters = {"day": "fri", "quality": "1080P HEVC-10bit", "subtitle_lang": "简繁双语内封"}
    with respx.mock as mock:
        route = mock.get("https://nyaa.si/", params={"page": "rss", "c": "1_2", "q": "芙莉莲 & Frieren"})
        route.respond(content=_NYAA.encode())
        items, health = await provider.search("芙莉莲 & Frieren", filters, 1, _SETTINGS)

    assert health.ok and health.count == 1
    item, = items
    assert item.id == "nyaa-1920182" and item.category == MediaCategory.ANIME
    assert item.preferred_engine == EngineType.ARIA2
    assert item.seeders == 428 and item.size_bytes == round(14.6 * 1024**3) and item.size_text == "14.6 GiB"
    assert item.metadata.subgroup == "LoliHouse" and item.day_of_week == "fri"
    assert {"1080P HEVC", "简繁双语"} <= set(item.quality_tags)
    assert item.published_at is not None and item.published_at.tzinfo is not None
    assert item.download_payload.torrent_url == "https://nyaa.si/download/1920182.torrent"
    magnet = urlsplit(item.download_payload.magnet)
    assert magnet.scheme == "magnet" and parse_qs(magnet.query) == {"xt": [f"urn:btih:{_HASH.lower()}"], "dn": [item.title]}


@pytest.mark.parametrize(
    ("filters", "first"), [
        ({"sort": "做种数优先"}, 624),
        ({"sort": "最新发布时间"}, 624),
        ({"sort": "文件体积升序"}, 624),
        ({"day": "completed"}, 428),
        ({"day": "weekend", "subtitle_lang": "仅简体中文"}, 624),
    ],
)
async def test_nyaa_sorting_and_other_filters(filters, first):
    """稳定应用做种、日期、体积排序以及周末和完结筛选。"""
    with respx.mock as mock:
        mock.get("https://nyaa.si/").respond(content=_NYAA.encode())
        items, health = await NyaaProvider().search("", filters, 1, _SETTINGS)
    assert health.ok and items[0].seeders == first
    if "day" in filters:
        assert len(items) == health.count == 1


@pytest.mark.parametrize(("query", "path", "params"), [
    ("青之箱", "/RSS/Search", {"searchstr": "青之箱"}),
    ("", "/RSS/Classic", {}),
])
async def test_mikan_search_and_classic_feed(query, path, params):
    """读取 Mikan 关键字及经典 RSS 的附件、节目星期和嵌套发布日期。"""
    with respx.mock as mock:
        mock.get(f"https://mikanani.me{path}", params=params).respond(content=_MIKAN.encode())
        items, health = await MikanProvider().search(query, {"day": "fri"}, 1, _SETTINGS)
    assert health.ok and health.count == 1
    item, = items
    assert item.metadata.subgroup == "今晚月色真美" and item.day_of_week == "fri"
    assert {"1080P", "WebRip", "简中"} <= set(item.quality_tags)
    assert item.published_at is not None and item.published_at.isoformat() == "2024-11-02T04:22:34.857501+08:00"
    assert item.size_bytes == 309329920 and item.seeders is None
    assert item.download_payload.torrent_url == f"https://mikanani.me/Download/20241102/{_HASH.lower()}.torrent"


@pytest.mark.parametrize(("provider", "url", "query", "count"), [
    (NyaaProvider(), "https://nyaa.si/", "", 2),
    (MikanProvider(), "https://mikanani.me/RSS/Classic", "", 2),
    (TpbProvider(), "https://apibay.org/q.php", _DUNE, 1),
])
async def test_torrent_sources_fall_back_on_timeout(provider, url, query, count):
    """超时返回明确的失败状态和不可误用的离线样本。"""
    with respx.mock as mock:
        mock.get(url).mock(side_effect=httpx.ReadTimeout)
        if "mikanani.me" in url:
            mock.get(url.replace("mikanani.me", "mikanime.tv")).mock(side_effect=httpx.ReadTimeout)
        items, health = await provider.search(query, {}, 1, _SETTINGS)
    assert not health.ok and len(items) == health.count == count
    assert "离线快照" in health.message
    assert all(item.metadata.model_extra["is_fallback"] is True for item in items)
    assert all(not item.download_payload.magnet and not item.download_payload.torrent_url for item in items)


async def test_nyaa_rejects_rss_entities():
    """拒绝 RSS 实体声明并返回离线状态。"""
    xml = '<!DOCTYPE rss [<!ENTITY injected "不应解析">]><rss><channel>&injected;</channel></rss>'
    with respx.mock as mock:
        mock.get("https://nyaa.si/").respond(content=xml.encode())
        items, health = await NyaaProvider().search("与示例无关", {}, 1, _SETTINGS)
    assert items == [] and not health.ok


async def test_apibay_magnet_tags_seeders_and_quality_filters():
    """读取 apibay 字段，编码标题和 Tracker，按电影画质与做种筛选。"""
    with respx.mock as mock:
        route = mock.get("https://apibay.org/q.php", params={"q": _DUNE, "cat": "200"}).respond(json=_TPB)
        provider = TpbProvider()
        items, health = await provider.search(f"  {_DUNE}  ", {}, 1, _SETTINGS)
        web, _ = await provider.search(_DUNE, {"quality": "2160p WEB-DL", "min_seeders": 800}, 1, _SETTINGS)
        bluray, _ = await provider.search(_DUNE, {"quality": "1080p BluRay x265", "min_seeders": 1000}, 1, _SETTINGS)
        empty, empty_health = await provider.search(_DUNE, {"quality": "4K REMUX", "min_seeders": 700}, 1, _SETTINGS)
        assert route.call_count == 1
        await provider.search(_DUNE, {"refresh": True}, 1, _SETTINGS)
        assert route.call_count == 2
    assert health.ok and health.count == 3
    assert [item.id for item in web] == ["tpb-3"] and [item.id for item in bluray] == ["tpb-2"]
    assert empty == [] and empty_health.ok
    assert {"4K REMUX", "Dolby Vision", "Atmos"} <= set(items[0].quality_tags)
    assert {"1080P BluRay", "x265"} <= set(items[1].quality_tags)
    assert items[0].size_bytes == 73229284147 and items[0].published_at is not None
    magnet = parse_qs(urlsplit(items[0].download_payload.magnet).query)
    assert magnet["xt"] == [f"urn:btih:{_HASH.lower()}"] and magnet["dn"] == [_TPB[0]["name"]]
    assert len(magnet["tr"]) >= 1 and magnet["tr"][0].startswith("udp://")


@pytest.mark.parametrize("query", ["", " \t "])
async def test_apibay_loads_popular_hd_movies_for_blank_query(query):
    """空关键词读取高清电影热门榜，并保留接口顺序。"""
    with respx.mock as mock:
        route = mock.get("https://apibay.org/precompiled/data_top100_207.json").respond(json=_TPB)
        items, health = await TpbProvider().search(query, {}, 1, _SETTINGS)
    assert route.call_count == 1 and not route.calls.last.request.url.query
    assert health.ok and health.count == 3
    assert [item.title for item in items] == [row["name"] for row in _TPB if row["id"] != "0"]
    assert all(item.download_payload.magnet for item in items)


async def test_apibay_popular_movies_snapshot_and_title_filtering():
    """热门榜不可达时显示五部不同电影，搜索时按片名筛选。"""
    provider = TpbProvider()
    with respx.mock as mock:
        mock.get("https://apibay.org/precompiled/data_top100_207.json").mock(side_effect=httpx.ConnectError)
        mock.get("https://apibay.org/q.php").mock(side_effect=httpx.ConnectError)
        items, health = await provider.search(" \t ", {}, 1, _SETTINGS)
        assert not health.ok and len(items) == health.count == 5
        assert "离线快照" in health.message
        assert all(item.metadata.model_extra["is_fallback"] is True for item in items)
        assert all(not item.download_payload.magnet and not item.download_payload.torrent_url for item in items)
        titles = [
            "Oppenheimer (2023)", "Interstellar (2014)", "Blade Runner 2049 (2017)",
            "Spirited Away (2001)", "Dune: Part Two (2024)",
        ]
        assert all(title in item.title for title, item in zip(titles, items))

        for query, index in (("  STELLAR ", 1), ("dUnE", 4), ("沙丘", 4), ("Dune Part Two", 4)):
            matches, _ = await provider.search(query, {}, 1, _SETTINGS)
            assert matches == [items[index]]
        missing, _ = await provider.search("未收录的电影", {}, 1, _SETTINGS)
        assert missing == []


async def test_tmdb_uses_localized_search_and_external_ids():
    """从 TMDB 搜索与外部编号接口读取真实电影资料。"""
    with respx.mock as mock:
        mock.get("https://api.themoviedb.org/3/search/movie", params={
            "api_key": "test-key", "query": _DUNE, "language": "zh-CN",
        }).respond(json={"results": [
            {"id": 438631, "title": "沙丘", "original_title": "Dune"},
            {
                "id": 693134, "title": "沙丘 2", "original_title": _DUNE, "release_date": "2024-02-27",
                "vote_average": 8.5, "poster_path": "/dune-2.jpg", "overview": "保罗加入弗雷曼人。",
            },
        ]})
        mock.get("https://api.themoviedb.org/3/movie/693134/external_ids", params={"api_key": "test-key"}).respond(
            json={"imdb_id": _IMDB},
        )
        meta = await TmdbProvider().get_meta(_DUNE, AppSettings(tmdb_api_key="test-key"))
    assert not meta.is_fallback and meta.title == "沙丘 2 · Dune: Part Two (2024)"
    assert meta.original_title == _DUNE and meta.year == 2024 and meta.imdb_id == _IMDB
    assert meta.tmdb_rating == 8.5 and meta.poster_url == "https://image.tmdb.org/t/p/w500/dune-2.jpg"
    assert meta.overview == "保罗加入弗雷曼人。"


async def test_tmdb_falls_back_for_missing_key_and_failed_request():
    """密钥缺失和网络异常均返回结构化电影资料。"""
    provider = TmdbProvider()
    with respx.mock as mock:
        mock.get(host="v3.sg.media-imdb.com").respond(json={"d": []})
        mock.get("https://www.wikidata.org/w/api.php", params__contains={"search": "未知电影"}).respond(json={"search": []})
        offline = await provider.get_meta("沙丘２", _SETTINGS)
        interstellar = await provider.get_meta("Interstellar (2014)", _SETTINGS)
        unknown = await provider.get_meta("未知电影", _SETTINGS)
    with respx.mock as mock:
        mock.get("https://api.themoviedb.org/3/search/movie").mock(side_effect=httpx.ConnectTimeout)
        mock.get(host="v3.sg.media-imdb.com").mock(side_effect=httpx.ConnectTimeout)
        failed = await provider.get_movie_meta("Dune Part Two", AppSettings(tmdb_api_key="test-key"))
    assert offline == failed and offline.is_fallback and offline.imdb_id == _IMDB
    assert offline.year == 2024 and offline.poster_code == "DUNE II" and offline.overview
    assert interstellar.is_fallback and interstellar.imdb_id == "tt0816692" and interstellar.year == 2014
    assert unknown.title == "未知电影" and unknown.is_fallback and unknown.imdb_id is None


async def test_subhd_parses_release_format_language_and_cookie():
    """使用可选 Cookie 检索 SubHD，并合并同一字幕的多个入口。"""
    with respx.mock as mock:
        route = mock.get("https://subhd.tv/search/Dune%3A%20Part%20Two").respond(text=_SUBHD)
        items, health = await SubHdProvider().search(_DUNE, _IMDB, "zh_en", AppSettings(subhd_cookie="session=test"))
    assert route.calls.last.request.headers["Cookie"] == "session=test"
    assert health.ok and len(items) == health.count == 1
    item, = items
    assert item.id == "subhd-of5u8Q" and item.title == "沙丘2.Dune.Part.Two.2024.BluRay"
    assert item.language == "简英双语" and item.format == "ASS" and item.match_score == 100
    assert item.download_url == "https://subhd.tv/files/dune.ass" and not item.requires_manual_verify


@pytest.mark.parametrize("status", [200, 403])
async def test_subhd_requires_manual_verification(status):
    """识别包含验证码的成功或拒绝响应，且仅请求一次。"""
    with respx.mock as mock:
        route = mock.get("https://subhd.tv/search/Dune").respond(status, text=_CHALLENGE)
        items, health = await SubHdProvider().search("Dune", _IMDB, None, _SETTINGS)
    item, = items
    assert route.call_count == 1 and item.requires_manual_verify and item.download_url is None
    assert not health.ok and health.count == 0 and "人机验证" in health.message


async def test_zimuku_scores_releases_and_ignores_other_imdb_ids():
    """读取 Zimuku 的 ASS、SRT 和语言标签，并按匹配得分排序。"""
    with respx.mock as mock:
        mock.get("https://zimuku.org/search", params={"q": _DUNE}).respond(text=_ZIMUKU)
        items, health = await ZimukuProvider().search(_DUNE, _IMDB, None, _SETTINGS)
    assert health.ok and health.count == 2
    assert [(item.id, item.format, item.language) for item in items] == [
        ("zimuku-145", "ASS", "繁英双语"), ("zimuku-146", "SRT", "简体中文"),
    ]
    assert 0 <= items[1].match_score < items[0].match_score <= 100


async def test_zimuku_reads_linked_movie_subtitles():
    """跟随命中的影片分组并读取字幕列表中的语言图标。"""
    movies = """<div class="item"><p class="tt"><a href="/subs/1.html">Dune</a></p></div>
        <div class="item"><p class="tt"><a href="/subs/2.html">Dune: Part Two</a></p></div>"""
    releases = """<table><tr><td><a href="/detail/145.html">Dune.Part.Two.4K</a></td>
        <td class="tac lang"><img src="/images/china-hongkong.gif"></td><td>ASS</td></tr></table>"""
    with respx.mock as mock:
        mock.get("https://zimuku.org/search", params={"q": _DUNE}).respond(text=movies)
        mock.get("https://zimuku.org/subs/2.html").respond(text=releases)
        items, health = await ZimukuProvider().search(_DUNE, _IMDB, None, _SETTINGS)
    item, = items
    assert health.ok and item.id == "zimuku-145" and item.format == "ASS" and item.language == "简繁双语"


@pytest.mark.parametrize(("imdb_id", "path", "score"), [
    (_IMDB, "/en/search/sublanguageid-all/imdbid-15239678", 100),
    (None, "/en/search2/sublanguageid-all/moviename-Dune%3A%20Part%20Two", 92),
])
async def test_opensubtitles_public_query_by_id_or_title(monkeypatch, imdb_id, path, score):
    """免密钥时按 IMDb 或片名查询公开结果并计算匹配分。"""
    monkeypatch.delenv("OPENSUBTITLES_API_KEY", raising=False)
    html = """<table id="search_results"><tr>
        <td><a href="/en/subtitles/12345/dune-part-two-en">Dune.Part.Two.2024.srt</a></td>
        <td><a title="English">en</a></td>
    </tr></table>"""
    with respx.mock as mock:
        mock.get(f"https://www.opensubtitles.org{path}").respond(text=html)
        items, health = await OpenSubtitlesProvider().search(_DUNE, imdb_id, "en", _SETTINGS)
    item, = items
    assert health.ok and item.id == "opensubtitles-12345" and item.match_score == score
    assert item.language == "英语" and item.format == "SRT"


async def test_opensubtitles_official_api_when_configured(monkeypatch):
    """应用配置密钥时调用官方 API，并解析文件名、语言和外部编号。"""
    monkeypatch.setenv("OPENSUBTITLES_API_KEY", "test-key")
    with respx.mock as mock:
        route = mock.get("https://api.opensubtitles.com/api/v1/subtitles", params={"imdb_id": "15239678"})
        route.respond(json={"data": [{"id": "12345", "attributes": {
            "language": "zh-cn", "release": "Dune.Part.Two.2024",
            "feature_details": {"imdb_id": 15239678, "title": _DUNE},
            "files": [{"file_name": "Dune.Part.Two.2024.ass"}],
        }}]})
        items, health = await OpenSubtitlesProvider().search(_DUNE, _IMDB, "zh-cn", _SETTINGS)
    item, = items
    assert route.calls.last.request.headers["Api-Key"] == "test-key"
    assert health.ok and item.match_score == 100 and item.format == "ASS" and item.language == "简体中文"


async def test_subtitle_aggregation_prefers_primary_and_falls_back_from_captcha():
    """主源命中即返回，遇到人工验证则续查 Zimuku。"""
    with respx.mock as mock:
        mock.get("https://subhd.tv/search/Dune%3A%20Part%20Two").respond(text=_SUBHD)
        primary = await search_all_subtitles(_DUNE, _IMDB, "all", "zh_en", _SETTINGS)
    assert primary.primary_source == "SubHD" and not primary.is_fallback and primary.total == 1
    assert list(primary.provider_status) == ["subhd"]

    with respx.mock as mock:
        mock.get("https://subhd.tv/search/Dune%3A%20Part%20Two").respond(403, text=_CHALLENGE)
        mock.get("https://zimuku.org/search", params={"q": _DUNE}).respond(text=_ZIMUKU)
        backup = await search_all_subtitles(_DUNE, _IMDB, "all", "zh_en", _SETTINGS)
    assert backup.primary_source == "Zimuku" and backup.is_fallback and backup.total == 1
    assert list(backup.provider_status) == ["subhd", "zimuku"]
    assert "人机验证" in backup.provider_status["subhd"].message and backup.provider_status["zimuku"].ok
    assert backup.items[0].id == "zimuku-145"


async def test_metadata_only_subtitles_do_not_hide_downloadable_backup():
    """主源仅提供字幕介绍时，返回备用源可直接绑定的字幕。"""
    listing = _SUBHD.replace('<a href="/files/dune.ass" download>下载</a>', '')
    with respx.mock as mock:
        mock.get("https://subhd.tv/search/Dune%3A%20Part%20Two").respond(text=listing)
        mock.get("https://zimuku.org/search", params={"q": _DUNE}).respond(text=_ZIMUKU)
        result = await search_all_subtitles(_DUNE, _IMDB, "all", "zh_en", _SETTINGS)
    assert result.primary_source == "Zimuku" and result.items[0].download_url
    assert result.provider_status["subhd"].ok


async def test_subtitle_aggregation_explicit_source_and_offline_snapshot(monkeypatch):
    """优先尝试用户选择的来源，并在全部超时时保留原型样本。"""
    monkeypatch.delenv("OPENSUBTITLES_API_KEY", raising=False)
    with respx.mock as mock:
        mock.get("https://zimuku.org/search").mock(side_effect=httpx.ReadTimeout)
        mock.get("https://subhd.tv/search/Dune%3A%20Part%20Two").mock(side_effect=httpx.ConnectError)
        mock.get("https://www.opensubtitles.org/en/search/sublanguageid-all/imdbid-15239678").mock(
            side_effect=httpx.ReadTimeout,
        )
        response = await search_all_subtitles(_DUNE, _IMDB, "Zimuku", "zh_en", _SETTINGS)
    assert list(response.provider_status) == ["zimuku", "subhd", "opensubtitles"]
    assert all(not health.ok for health in response.provider_status.values())
    assert response.is_fallback and response.total == 3
    assert [item.format for item in response.items] == ["ASS", "SRT", "ASS"]
    assert all("offline" in item.id and item.download_url is None for item in response.items)


async def test_subtitle_aggregation_continues_after_empty_result(monkeypatch):
    """有来源正常返回空列表时仍尝试其他来源，并保持真实的空结果。"""
    monkeypatch.delenv("OPENSUBTITLES_API_KEY", raising=False)
    with respx.mock as mock:
        mock.get("https://subhd.tv/search/Dune%3A%20Part%20Two").respond(text="<main>无结果</main>")
        mock.get("https://zimuku.org/search").mock(side_effect=httpx.ReadTimeout)
        mock.get("https://www.opensubtitles.org/en/search/sublanguageid-all/imdbid-15239678").respond(
            text="<main>No results</main>",
        )
        result = await search_all_subtitles(_DUNE, _IMDB, "all", None, _SETTINGS)
    assert result.is_fallback and result.total == 0 and result.items == []
    assert result.provider_status["subhd"].ok and result.provider_status["opensubtitles"].ok


async def test_subtitle_aggregation_uses_final_source(monkeypatch):
    """主源与第一备用源失败时，返回 OpenSubtitles 的真实匹配。"""
    monkeypatch.delenv("OPENSUBTITLES_API_KEY", raising=False)
    html = '<table><tr><td><a href="/en/subtitles/12345/dune-part-two-en">Dune.Part.Two.2024.English.srt</a></td></tr></table>'
    with respx.mock as mock:
        mock.get("https://subhd.tv/search/Dune%3A%20Part%20Two").mock(side_effect=httpx.ReadTimeout)
        mock.get("https://zimuku.org/search").respond(503)
        mock.get("https://www.opensubtitles.org/en/search/sublanguageid-all/imdbid-15239678").respond(text=html)
        response = await search_all_subtitles(_DUNE, _IMDB, "all", "en", _SETTINGS)
    assert response.is_fallback and response.total == 1 and response.primary_source == "OpenSubtitles"
    assert response.items[0].match_score == 100 and response.provider_status["opensubtitles"].ok
