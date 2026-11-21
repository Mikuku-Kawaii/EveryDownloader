"""离线验证电影海报、日系原声专辑封面及数据源降级。"""

import asyncio
from collections import OrderedDict
from urllib.parse import quote

import httpx
import pytest

from app.core.models import AppSettings, AudioSubtype
from app.providers.audio import khinsider, nyaa_audio
from app.providers.movie import tpb

_SETTINGS = AppSettings()
_TOP = "https://apibay.org/precompiled/data_top100_207.json"
_SEARCH = "https://apibay.org/q.php"
_IMDB = "https://v3.sg.media-imdb.com/suggestion/x"
_POSTER = "https://m.media-amazon.com/images/M/film._V1_.jpg"
_SIZED_POSTER = "https://m.media-amazon.com/images/M/film._V1_UX500_.jpg"
_ITUNES = "https://itunes.apple.com/search"
_ARTWORK = "https://is1-ssl.mzstatic.com/image/thumb/art/100x100bb.jpg"
_SIZED_ARTWORK = "https://is1-ssl.mzstatic.com/image/thumb/art/600x600bb.jpg"
_KH = "https://downloads.khinsider.com"
_ALBUM = "/game-soundtracks/album/test-ost"


@pytest.fixture(autouse=True)
def cover_caches(monkeypatch):
    """隔离模块缓存，避免前后用例的命中结果干扰请求断言。"""
    monkeypatch.setattr(tpb, "_MOVIE_COVER_CACHE", OrderedDict())
    monkeypatch.setattr(nyaa_audio, "_COVER_CACHE", OrderedDict())


def _row(index, title, imdb=""):
    """构造带独立种子标识的电影发行版。"""
    return {"id": str(index), "name": title, "imdb": imdb, "info_hash": f"{index:040x}"}


def _suggestion(imdb, title, year):
    """生成包含高清海报的 IMDb 建议条目。"""
    return {"id": imdb, "l": title, "y": year, "i": {"imageUrl": _POSTER}}


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["", "film"])
async def test_movie_poster_groups_and_cache(respx_mock, query):
    """榜单与搜索均优先查编号，无编号时按干净片名和年份匹配，同片复用缓存。"""
    respx_mock.get(_SEARCH if query else _TOP).respond(json=[
        _row(1, "Film.One.2024.1080p.BluRay", " tt22084616 "),
        _row(2, "别名 (2024) 2160p", "tt22084616"),
        _row(3, "[Group] Blade.Runner.2049.(2017).WEB-DL.x265", "invalid"),
        _row(4, "Blade Runner 2049 2017 - 发布组"),
    ])
    by_id = respx_mock.get(f"{_IMDB}/tt22084616.json").respond(json={"d": [
        _suggestion("tt999", "Other Film", 2024), _suggestion("tt22084616", "Film One", 2024),
    ]})
    by_title = respx_mock.get(f"{_IMDB}/Blade%20Runner%202049.json").respond(json={"d": [
        _suggestion("tt100", "Blade Runner 2049", 1990), _suggestion("tt1856101", "Blade Runner 2049", 2017),
    ]})
    for _ in range(2):
        items, health = await tpb.TpbProvider().search(query, {}, 1, _SETTINGS)
        assert health.ok and health.count == 4
        assert [i.metadata.imdb_id for i in items] == ["tt22084616"] * 2 + ["tt1856101"] * 2
        assert all(i.cover_url == _SIZED_POSTER and i.download_payload.magnet for i in items)
        assert all(i.cover_theme in {"slate", "stone", "sand", "plum", "sage"} and len(i.cover_word) <= 14
                   for i in items)
        assert items[-1].cover_word == "Blade Runner 2"
    assert by_id.call_count == by_title.call_count == 1


@pytest.mark.asyncio
async def test_movie_pagination_and_concurrency(respx_mock):
    """只查询当前页前十六部电影，同时最多六个请求，后排重复版本也能回填。"""
    other_page = [_row(i, f"Page One {i}", f"tt{i}") for i in range(1, 26)]
    current_page = [_row(i, f"Page Two {i}", f"tt{i}") for i in range(26, 45)]
    respx_mock.get(_TOP).respond(json=other_page + current_page + [_row(45, "同片另一版", "tt26")])
    active = peak = 0

    async def reply(request):
        """记录并发峰值并为请求的编号返回对应海报。"""
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        imdb = request.url.path.split("/")[-1].removesuffix(".json")
        return httpx.Response(200, json={"d": [_suggestion(imdb, "影片", 2024)]})

    posters = respx_mock.get(host="v3.sg.media-imdb.com").mock(side_effect=reply)
    items, health = await tpb.TpbProvider().search("", {}, 2, _SETTINGS)
    assert health.ok and len(items) == 20 and peak == 6
    assert [call.request.url.path for call in posters.calls] == [f"/suggestion/x/tt{i}.json" for i in range(26, 42)]
    assert all(item.cover_url == _SIZED_POSTER for item in items[:16] + items[-1:])
    assert all(item.cover_url is None and item.cover_word and item.cover_theme for item in items[16:-1])


@pytest.mark.asyncio
async def test_movie_page_deadline_and_retry(respx_mock, monkeypatch):
    """整页到期时保留已命中海报与未完成影片，重试慢条目仍有机会命中。"""
    respx_mock.get(_TOP).respond(json=[_row(1, "Fast (2024)", "tt11"), _row(2, "Slow (2024)", "tt22")])
    monkeypatch.setattr(tpb, "_COVER_TIMEOUT", 0.5)
    respx_mock.get(f"{_IMDB}/tt11.json").respond(json={"d": [_suggestion("tt11", "Fast", 2024)]})
    cancelled = asyncio.Event()

    async def slow(request):
        """持续等待，记录整页预算是否取消了此请求。"""
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    route = respx_mock.get(f"{_IMDB}/tt22.json").mock(side_effect=slow)
    async with asyncio.timeout(2):
        items, health = await tpb.TpbProvider().search("", {}, 1, _SETTINGS)
    assert health.ok and health.count == 2 and cancelled.is_set()
    assert items[0].cover_url == _SIZED_POSTER
    assert items[1].cover_url is None and items[1].cover_word == "Slow" and items[1].cover_theme
    route.respond(json={"d": [_suggestion("tt22", "Slow", 2024)]})
    repeated, _ = await tpb.TpbProvider().search("", {}, 1, _SETTINGS)
    assert repeated[1].cover_url == _SIZED_POSTER and route.called


@pytest.mark.asyncio
async def test_movie_snapshot_uses_tmdb_after_imdb_miss(respx_mock):
    """离线快照也能按片名从 TMDB 补图，并保留 TPB 的失败状态。"""
    respx_mock.get(_SEARCH).respond(503)
    imdb = respx_mock.get(f"{_IMDB}/Interstellar.json").respond(json={"d": []})
    tmdb = respx_mock.get("https://api.themoviedb.org/3/search/movie").respond(
        json={"results": [{"poster_path": "/space.jpg"}]},
    )
    items, health = await tpb.TpbProvider().search("Interstellar", {}, 1, AppSettings(tmdb_api_key="test"))
    assert not health.ok and health.count == 1 and items[0].metadata.is_fallback
    assert imdb.call_count == tmdb.call_count == 1
    assert tmdb.calls.last.request.url.params["query"] == "Interstellar"
    assert items[0].cover_url == "https://image.tmdb.org/t/p/w500/space.jpg"


def test_ost_terms_keep_subtitles_and_strip_formats():
    """保留括号副标题，仅剥离纯格式、采样率、碟号与原声标记。"""
    formats = "(FLAC) (MP3 320K) (24bit/96kHz) (Hi-Res) (WEB) (CD) (APE) (ALAC) (320K) (2CD)"
    assert nyaa_audio._album_term(f"旅途 (第二章) {formats}") == "旅途 (第二章)"
    assert nyaa_audio._ost_fallback_terms("NieR:Automata Original Soundtrack (FLAC)") == [
        "NieR:Automata Original Soundtrack", "NieR:Automata",
    ]
    assert nyaa_audio._ost_fallback_terms("星空 オリジナル・サウンドトラック Vol.1 Disc 1") == [
        "星空 オリジナル・サウンドトラック", "星空",
    ]
    assert not nyaa_audio._ost_fallback_terms("Test album 0")


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["jp", "bangumi"])
async def test_nyaa_ost_secondary_sources(respx_mock, source):
    """空词原声频道传入 OST，全球无结果后按原声专辑名、作品名依次查图。"""
    title = 'TVアニメ「葬送のフリーレン」Original Soundtrack'
    full = "葬送のフリーレン Original Soundtrack"
    core = "葬送のフリーレン"
    feed = respx_mock.get("https://nyaa.si/").respond(text=f"""
        <rss><channel><item><title>[Group] {title} (FLAC)</title>
        <link>https://nyaa.si/download/42.torrent</link></item></channel></rss>""")

    def itunes(request):
        """只让日区的作品名命中，用于断言候选词和请求顺序。"""
        params = request.url.params
        hit = source == "jp" and params.get("country") == "jp" and params["term"] == core
        return httpx.Response(200, json={"results": [{"artworkUrl100": _ARTWORK}] if hit else []})

    apple = respx_mock.get(_ITUNES).mock(side_effect=itunes)
    cover = "https://lain.bgm.tv/pic/cover/l/music.jpg"
    if source == "bangumi":
        base = "https://api.bgm.tv/search/subject/"
        respx_mock.get(base + quote(full, safe="")).respond(json={"list": []})
        bgm = respx_mock.get(base + quote(core, safe="")).respond(
            json={"list": [{"images": {"large": cover, "common": "https://lain.bgm.tv/small.jpg"}}]},
        )
    items, health = await nyaa_audio.NyaaAudioProvider().search("", {"subtype": "ost"}, 1, _SETTINGS)
    assert health.ok and items[0].subtype == AudioSubtype.OST and feed.calls.last.request.url.params["q"] == "OST"
    assert items[0].cover_url == (_SIZED_ARTWORK if source == "jp" else cover)
    assert [dict(c.request.url.params) for c in apple.calls] == [
        {"term": title, "entity": "album", "limit": "1"},
        *[{"term": t, "entity": "album", "country": "jp", "limit": "1"} for t in (full, core)],
    ]
    if source == "bangumi":
        assert dict(bgm.calls.last.request.url.params) == {"type": "3", "responseGroup": "small"}


@pytest.mark.asyncio
@pytest.mark.parametrize(("detail", "expected"), [
    ('<meta property="og:image" content="/meta.jpg"><div class="albumImage"><img src="/front.jpg"></div>', "/front.jpg"),
    ('<div id="albumImage"><img src="/thumbs_small/front.jpg"></div>', "/front.jpg"),
    ('<meta property="og:image" content="/meta.jpg">', "/meta.jpg"),
    ('<img src="https://vgmsite.com/s/game/front.jpg">', "https://vgmsite.com/s/game/front.jpg"),
    ('<img src="https://vgmtreasurechest.com/s/game/front.jpg">', "https://vgmtreasurechest.com/s/game/front.jpg"),
    ("", "/art/list.jpg"),
    ("", _SIZED_ARTWORK),
    ('<a href="/game-soundtracks/album/other"><img src="https://vgmsite.com/other.jpg"></a>', _SIZED_ARTWORK),
])
async def test_khinsider_top_and_cover_sources(respx_mock, detail, expected):
    """验证热门榜、列表缩略图、详情封面优先级及缺图专辑的跨源回填。"""
    icon = '<img src="/art/thumbs_small/list.jpg">' if expected != _SIZED_ARTWORK else ""
    top = respx_mock.get(_KH + "/top40").respond(text=f"""
        <table><tr><td class="albumIcon"><a href="{_ALBUM}">{icon}</a></td>
        <td><a href="{_ALBUM}">Game OST</a></td></tr></table>""")
    respx_mock.get(_KH + _ALBUM).respond(text=detail + """
        <table id="songlist"><tr><td><a href="https://media.example/intro.flac">曲目</a></td></tr></table>""")
    if expected == _SIZED_ARTWORK:
        apple = respx_mock.get(_ITUNES).respond(json={"results": [{"artworkUrl100": _ARTWORK}]})
    items, health = await khinsider.KhinsiderProvider().search(" ", {}, 1, _SETTINGS)
    assert health.ok and health.count == top.call_count == 1 and not top.calls.last.request.url.query
    assert items[0].cover_url == (_KH + expected if expected.startswith("/") else expected)
    assert items[0].download_payload.files == [{"path": "01 - intro.flac", "url": "https://media.example/intro.flac"}]
    assert len(respx_mock.calls) == (3 if expected == _SIZED_ARTWORK else 2)
    if expected == _SIZED_ARTWORK:
        assert apple.calls.last.request.url.params["term"] == "Game OST"


@pytest.mark.asyncio
@pytest.mark.parametrize(("code", "body", "message"), [(403, "", "403"), (200, '<form id="challenge-form"></form>', "访问验证")])
async def test_khinsider_challenge_preserves_status(respx_mock, code, body, message):
    """榜单被拒绝或要求人机验证时停止请求并报告清晰的离线状态。"""
    respx_mock.get(_KH + "/top40").respond(code, text=body)
    items, health = await khinsider.KhinsiderProvider().search("", {}, 1, _SETTINGS)
    assert not health.ok and message in health.message and "离线示例" in items[0].title
    assert len(respx_mock.calls) == 1
