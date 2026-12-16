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
        mock.get(host="v3-cinemeta.strem.io").respond(404)
        mock.get(host="api.tvmaze.com").respond(json=[])
        mock.get("https://www.wikidata.org/w/api.php", params__contains={"search": "未知电影"}).respond(json={"search": []})
        mock.get("https://zh.wikipedia.org/w/api.php", params__contains={"gsrsearch": "未知电影"}).respond(json={"query": {"pages": []}})
        offline = await provider.get_meta("沙丘２", _SETTINGS)
        interstellar = await provider.get_meta("Interstellar (2014)", _SETTINGS)
        unknown = await provider.get_meta("未知电影", _SETTINGS)
    with respx.mock as mock:
        mock.get("https://api.themoviedb.org/3/search/movie").mock(side_effect=httpx.ConnectTimeout)
        mock.get(host="v3.sg.media-imdb.com").mock(side_effect=httpx.ConnectTimeout)
        mock.get(host="v3-cinemeta.strem.io").mock(side_effect=httpx.ConnectTimeout)
        mock.get(host="api.tvmaze.com").mock(side_effect=httpx.ConnectTimeout)
        mock.get(host="zh.wikipedia.org").mock(side_effect=httpx.ConnectTimeout)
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


async def test_zimuku_default_blocked_and_live_probe():
    """Zimuku 默认标记 blocked 引导至替代源，手动探针可检测 WAF 404 或正常解析。"""
    with respx.mock as mock:
        items, health = await ZimukuProvider().search(_DUNE, _IMDB, None, _SETTINGS)
        assert items == [] and not health.ok and "WAF" in (health.message or "") and len(mock.calls) == 0

        mock.get("https://zimuku.org/search", params={"q": "Dune"}).respond(404, text="网站防火墙")
        _, probed_waf = await ZimukuProvider().probe(_SETTINGS)
        assert not probed_waf.ok and "WAF" in (probed_waf.message or "")

        mock.get("https://zimuku.org/search", params={"q": "Dune"}).respond(text=_ZIMUKU)
        probed_items, probed_ok = await ZimukuProvider().probe(_SETTINGS)
        assert probed_ok.ok and len(probed_items) == 3


async def test_opensubtitles_no_key_blocked_and_api_key_mode(monkeypatch):
    """未配置 API Key 时 OpenSubtitles 标记 blocked 引导至 v3，配置 Key 时走官方 v1 API。"""
    monkeypatch.delenv("OPENSUBTITLES_API_KEY", raising=False)
    with respx.mock as mock:
        items, health = await OpenSubtitlesProvider().search(_DUNE, _IMDB, "en", _SETTINGS)
        assert items == [] and not health.ok and "OpenSubtitles v3" in (health.message or "")
        assert len(mock.calls) == 0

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


async def test_subtitle_aggregation_parallel_direct_priority_and_offline_snapshot(monkeypatch):
    """并行查询全部健康字幕源：直链源优先于 SubHD 外链，单个 blocked 源不连坐 is_fallback。"""
    monkeypatch.delenv("OPENSUBTITLES_API_KEY", raising=False)
    with respx.mock as mock:
        mock.get("https://api-shoulei-ssl.xunlei.com/oracle/subtitle").respond(json={"code": 0, "data": [
            {"cid": "xl1", "name": "沙丘2.Dune.Part.Two.简英双语.ass", "ext": "ass", "url": "https://cdn.xunlei.example/1.ass", "languages": ["简体", "英语"]},
        ]})
        mock.get("https://opensubtitles-v3.strem.io/subtitles/movie/tt15239678.json").respond(json={"subtitles": [
            {"id": "99", "url": "https://subs.strem.io/99.srt", "lang": "eng", "subtitleFileName": "Dune.Part.Two.srt"},
        ]})
        mock.get("https://yifysubtitles.ch/movie-imdb/tt15239678").respond(text="")
        mock.get("https://subhd.tv/search/Dune%3A%20Part%20Two").respond(text=_SUBHD)
        result = await search_all_subtitles(_DUNE, _IMDB, "all", None, _SETTINGS)

    assert not result.is_fallback and result.total >= 3
    assert result.primary_source == "迅雷公开字幕"
    assert result.items[0].provider == "xunlei_sub" and result.items[0].download_url == "https://cdn.xunlei.example/1.ass"
    assert result.items[-1].provider == "subhd"
    assert not result.provider_status["zimuku"].ok and not result.provider_status["opensubtitles"].ok

    with respx.mock as mock:
        mock.get("https://api-shoulei-ssl.xunlei.com/oracle/subtitle").mock(side_effect=httpx.ReadTimeout)
        mock.get("https://opensubtitles-v3.strem.io/subtitles/movie/tt15239678.json").mock(side_effect=httpx.ReadTimeout)
        mock.get("https://yifysubtitles.ch/movie-imdb/tt15239678").mock(side_effect=httpx.ReadTimeout)
        mock.get("https://subhd.tv/search/Dune%3A%20Part%20Two").mock(side_effect=httpx.ConnectError)
        offline = await search_all_subtitles(_DUNE, _IMDB, "all", "zh_en", _SETTINGS)
    assert offline.is_fallback and offline.total == 3
    assert all("offline" in item.id and item.download_url is None for item in offline.items)


async def test_subtitle_aggregation_continues_after_empty_result(monkeypatch):
    """有来源返回空列表而其他源正常时保持真实空结果，不误报离线快照。"""
    monkeypatch.delenv("OPENSUBTITLES_API_KEY", raising=False)
    with respx.mock as mock:
        mock.get("https://api-shoulei-ssl.xunlei.com/oracle/subtitle").respond(json={"code": 0, "data": []})
        mock.get("https://opensubtitles-v3.strem.io/subtitles/movie/tt15239678.json").respond(json={"subtitles": []})
        mock.get("https://yifysubtitles.ch/movie-imdb/tt15239678").respond(404)
        mock.get("https://subhd.tv/search/Dune%3A%20Part%20Two").respond(text="<main>无结果</main>")
        result = await search_all_subtitles(_DUNE, _IMDB, "all", None, _SETTINGS)
    assert not result.is_fallback and result.total == 0 and result.items == []
    assert result.provider_status["subhd"].ok and result.provider_status["xunlei_sub"].ok


async def test_movie_4k_and_remux_quality_routing_across_providers():
    """空词选择 4K / 4K REMUX 时应向 TPB、YTS、Knaben 与 Torrents-CSV 下推对应检索。"""
    from app.providers.movie.catalogs import KnabenProvider, TorrentsCsvProvider, YtsProvider

    tpb = TpbProvider()
    yts = YtsProvider()
    knaben = KnabenProvider()
    tcsv = TorrentsCsvProvider()

    with respx.mock as mock:
        top211 = mock.get("https://apibay.org/precompiled/data_top100_211.json").respond(json=[
            {"id": "10", "name": "Blade.Runner.2049.2017.2160p.UHD.BluRay.x265", "info_hash": _HASH, "size": "25000000000", "seeders": "120", "added": "1700000000"},
        ])
        q_remux = mock.get("https://apibay.org/q.php", params={"q": "2160p remux", "cat": "200"}).respond(json=[
            {"id": "11", "name": "Oppenheimer.2023.2160p.UHD.BluRay.REMUX.DV", "info_hash": _HASH, "size": "65000000000", "seeders": "88", "added": "1700000000"},
        ])
        yts_4k = mock.get("https://movies-api.accel.li/api/v2/list_movies.json").respond(json={
            "status": "ok",
            "data": {"movies": [{"title_long": "Interstellar (2014)", "imdb_code": "tt0816692", "torrents": [
                {"hash": _HASH, "quality": "2160p", "type": "web", "video_codec": "x265", "size_bytes": 5_000_000_000, "seeds": 90},
            ]}]},
        })
        knaben_route = mock.post("https://api.knaben.org/v1").respond(json={"hits": [
            {"title": "Dune.Part.Two.2024.2160p.UHD.BluRay.REMUX.HEVC", "category": "Movies UHD", "hash": _HASH, "bytes": 70_000_000_000, "seeders": 64, "date": "2024-05-01T00:00:00Z"},
        ]})
        tcsv_route = mock.get("https://torrents-csv.com/service/search").respond(json={"torrents": [
            {"name": "Matrix.1999.2160p.REMUX.HEVC", "infohash": _HASH, "size_bytes": 48_000_000_000, "seeders": 50, "created_unix": 1700000000},
        ]})
        mock.get("https://apibay.org/q.php").mock(side_effect=AssertionError("unexpected query"))
        mock.get("https://v3.sg.media-imdb.com/suggestion/x/Blade%20Runner%202049.json").respond(json={"d": []})
        mock.get("https://v3.sg.media-imdb.com/suggestion/x/Oppenheimer.json").respond(json={"d": []})
        mock.get("https://api.tvmaze.com/singlesearch/shows").respond(404)
        mock.get("https://itunes.apple.com/search").respond(json={"results": []})

        tpb_4k, _ = await tpb.search("", {"quality": "4K"}, 1, _SETTINGS)
        tpb_remux, _ = await tpb.search("", {"quality": "4K REMUX"}, 1, _SETTINGS)
        yts_items, _ = await yts.search("", {"quality": "4K WEB-DL"}, 1, _SETTINGS)
        knaben_items, _ = await knaben.search("", {"quality": "4K REMUX"}, 1, _SETTINGS)
        tcsv_items, _ = await tcsv.search("", {"quality": "4K REMUX"}, 1, _SETTINGS)

    assert top211.called and len(tpb_4k) == 1
    assert q_remux.called and len(tpb_remux) == 1
    assert yts_4k.called and yts_4k.calls.last.request.url.params["quality"] == "2160p" and len(yts_items) == 1
    assert "4K WEB-DL" in yts_items[0].quality_tags
    assert knaben_route.called and '"2160p remux"' in knaben_route.calls.last.request.content.decode("utf-8") and len(knaben_items) == 1
    assert tcsv_route.called and tcsv_route.calls.last.request.url.params["q"] == "2160p remux" and len(tcsv_items) == 1
