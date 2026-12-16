"""Mikan 番剧墙、分组种子和独立路由的验收测试。"""

from datetime import timedelta

import httpx
import pytest
import respx

from app.api.anime_routes import anime_router
from app.config import Settings
from app.core.models import EngineType
from app.main import create_app
from app.providers.anime import mikan as mikan_module
from app.providers.anime.mikan import MikanProvider
from test_core_api import open_api

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _reset_mikan_mirror():
    """确保各用例之间隔离首选镜像缓存，互不污染。"""
    mikan_module._PREFERRED_SITE.clear()
    yield
    mikan_module._PREFERRED_SITE.clear()
SITE = "https://mikanani.me"
HOME = """
<div class="sk-bangumi" data-dayofweek="1"><ul class="an-ul"><li>
  <span class="js-expand_bangumi b-lazy" data-bangumiid="11" data-src="/images/Bangumi/mon.jpg"></span>
  <div class="num-node">3</div><div class="date-text">2026/11/20 更新</div><a class="an-text">星期一动画</a>
</li></ul></div>
<div class="sk-bangumi" data-dayofweek="6"><ul class="an-ul"><li>
  <a class="an-text" href="/Home/Bangumi/12">星期六动画</a><img src="//cdn.example/sat.jpg">
</li></ul></div>
<div class="sk-bangumi" data-dayofweek="0"><ul class="an-ul"><li>
  <a class="an-text" href="/Home/Bangumi/13">星期日动画</a>
</li></ul></div>
"""
SEARCH = """
<ul class="an-ul"><li>
  <a href="/Home/Bangumi/90"><span data-src="/images/Bangumi/search.jpg"></span>
  <div class="an-text" title="银河：第一季">银河…</div></a>
</li><li data-dayofweek="7">
  <a href="/Home/Bangumi/91"><div class="an-text">银河：剧场版</div></a>
</li></ul>
"""
HASH = "ab" * 20
MAGNET = f"magnet:?xt=urn:btih:{HASH}&dn=episode"
DETAIL = f"""
<div class="bangumi-poster" style="background-image: url('/images/Bangumi/poster.jpg');"></div>
<p class="bangumi-title">银河：第一季 <a class="mikan-rss" href="/RSS/Bangumi?bangumiId=90">RSS</a></p>
<p class="bangumi-info">放送日期：星期六</p>
<ul>
  <li class="leftbar-item"><a class="subgroup-name" data-anchor="#583">ANi</a><span>11/21/2026</span></li>
  <li class="leftbar-item"><a class="subgroup-name" data-anchor="#615">星空字幕组</a></li>
  <li class="leftbar-item"><a class="subgroup-name" href="#800">待更新组</a></li>
</ul>
<div class="subgroup-text" id="615"><a href="/Home/PublishGroup/392">星空字幕组</a>
  <a href="/RSS/Bangumi?bangumiId=90&amp;subgroupid=615">RSS</a></div>
<div class="episode-table"><table class="table table-striped"><tbody>
  <tr><td><input type="checkbox"></td><td><a class="magnet-link-wrap" href="/Home/Episode/{HASH}">
    [联合发布] 银河 - 02 [1080P]</a><a data-clipboard-text="{MAGNET}">[复制磁连]</a></td>
    <td>1.5 GiB</td><td>2026/11/20 20:30</td><td><a href="/Download/20261120/{HASH}.torrent">下载</a></td></tr>
  <tr><td><a href="/Home/Episode/onlymagnet">银河 - 01</a><a data-clipboard-text="magnet:?xt=urn:btih:{'cd' * 20}"></a></td>
    <td>120 MB</td><td>2026/11/13 21:00</td></tr>
</tbody></table></div>
<div class="subgroup-text" id="583"><a href="/Home/PublishGroup/10">ANi</a></div>
<table class="table-striped"><tbody><tr><td><a href="/Home/Episode/third">银河 - 02 [CHT]</a></td>
  <td>320 MiB</td><td>2026/11/21 01:02</td><td><a href="/Download/third.torrent?x=1">下载</a></td>
</tr></tbody></table>
"""
RSS = """
<rss version="2.0"><channel><title>Mikan Project - 银河：第一季</title>
  <item><title>[ANi] 银河 - 02 [1080P]</title>
    <torrent xmlns="https://mikanani.me/0.1/"><pubDate>2026-11-20T20:30:01</pubDate></torrent>
    <enclosure type="application/x-bittorrent" length="1024" url="/Download/rss.torrent"/>
  </item>
</channel></rss>
"""


async def test_home_cards_and_weekend_filter():
    """首页按分区解析，支持相对封面、今日角标和周末组合筛选。"""
    with respx.mock(base_url=SITE) as mock:
        mock.get("/").respond(text=HOME)
        mikan = MikanProvider()
        all_days = await mikan.list_bangumi()
        weekend = await mikan.list_bangumi("weekend")
        monday = await mikan.list_bangumi("mon")
    assert not all_days.is_fallback and all_days.message is None and all_days.total == 3
    first, saturday, sunday = all_days.items
    assert first.model_dump() == {
        "bangumi_id": "11", "title": "星期一动画", "cover_url": SITE + "/images/Bangumi/mon.jpg",
        "day_of_week": "mon", "day_label": "星期一", "update_text": "2026/11/20 更新", "updated_today": True,
        "rss_url": SITE + "/RSS/Bangumi?bangumiId=11", "cover_theme": "slate",
    }
    assert saturday.cover_url == "https://cdn.example/sat.jpg" and not saturday.updated_today
    assert sunday.cover_url is None and sunday.day_label == "星期日"
    assert weekend.total == 2 and weekend.items == [saturday, sunday]
    assert monday.total == 1 and monday.items == [first]


async def test_season_pages_and_offline_snapshots(tmp_path, respx_mock):
    """季度与关键词分开路由，切星期共用该季度，刷新失败保留该季度自己的历史。"""
    base = "/api/anime/bangumi"
    calendar = '<a data-year="2026" data-season="秋"></a><a data-year="2026" data-season="夏"></a>'
    respx_mock.get(SITE + "/").respond(text=calendar + HOME)
    archive = respx_mock.get(SITE + "/Home/BangumiCoverFlowByDayOfWeek",
                             params={"year": "2026", "seasonStr": "夏"}).respond(text=HOME.replace("星期一动画", "夏季动画"))
    async with open_api(create_app(Settings(data_dir=tmp_path, session_token=""))) as api:
        home = (await api.get(base)).json()
        assert home["season"] == "2026-Q4" and home["seasons"] == ["2026-Q4", "2026-Q3"]
        params = {"season": "2026-Q3"}
        for day in ("all", "mon"):
            page = (await api.get(base, params={**params, "day": day})).json()
            assert page["items"][0]["title"] == "夏季动画" and page["season"] == "2026-Q3"
        assert archive.call_count == 1
        assert (await api.get(base, params={**params, "q": "无效组合"})).status_code == 422
        assert (await api.get(base, params={"season": "2026-Q5"})).status_code == 422
        archive.respond(403)
        stale = (await api.get(base, params={**params, "refresh": "true"})).json()
        assert stale["is_fallback"] and stale["items"] == (await api.get(base, params=params)).json()["items"]
        assert stale["items"][0]["title"] == "夏季动画"
        assert (await api.get(base)).json()["items"][0]["title"] == "星期一动画"


async def test_search_cards_use_broadcast_day_and_encoded_query():
    """保留站内别名搜索命中，从详情补齐缺失星期，再按星期过滤。"""
    query = "galaxy & 太空+"
    with respx.mock(base_url=SITE) as mock:
        mock.get("/Home/Search", params={"searchstr": query}).respond(text=SEARCH)
        mock.get("/Home/Bangumi/90").respond(text=DETAIL)
        result = await MikanProvider().list_bangumi("weekend", "  " + query + "  ")
        film = await MikanProvider().list_bangumi("movie", query)
    card, = result.items
    assert not result.is_fallback and result.total == 1
    assert (card.bangumi_id, card.title, card.day_label) == ("90", "银河：第一季", "星期六")
    assert card.cover_url == SITE + "/images/Bangumi/search.jpg"
    assert card.rss_url == SITE + "/RSS/Bangumi?bangumiId=90"
    assert [(item.bangumi_id, item.day_label) for item in film.items] == [("91", "剧场版")]


async def test_empty_search_and_partial_search():
    """区分站内没有命中和个别番剧详情不可读，保留成功的卡片。"""
    with respx.mock(base_url=SITE) as mock:
        route = mock.get("/Home/Search")
        route.respond(text='<div class="no-subscribe-bangumi">找不到对应结果</div>')
        empty = await MikanProvider().list_bangumi(query="未命中")
        route.respond(text=SEARCH)
        mock.get("/Home/Bangumi/90").respond(429)
        partial = await MikanProvider().list_bangumi(query="银河")
    assert not empty.is_fallback and empty.total == 0
    assert partial.is_fallback and "429" in partial.message
    assert [item.bangumi_id for item in partial.items] == ["91"]


async def test_movie_section_survives_search_and_detail():
    """详情标注首映星期时，保留首页分配的剧场版分区。"""
    wall = '<div class="sk-bangumi" data-dayofweek="7"><li><a class="an-text" href="/Home/Bangumi/90">银河</a></li></div>'
    with respx.mock(base_url=SITE) as mock:
        mock.get("/").respond(text=wall)
        mock.get("/Home/Search").respond(text=SEARCH)
        request = mock.get("/Home/Bangumi/90").respond(text=DETAIL)
        provider = MikanProvider()
        await provider.list_bangumi()
        matches = await provider.list_bangumi("movie", "银河")
        assert not request.called
        detail = await provider.get_bangumi_detail("90")
    assert matches.total == 2 and all(i.day_of_week == "movie" for i in matches.items)
    assert (detail.day_of_week, detail.day_label) == ("movie", "剧场版")


async def test_detail_maps_table_ownership_and_downloads():
    """表格和左栏顺序不同时仍按分组锚点关联，编号以 RSS 为准。"""
    with respx.mock(base_url=SITE) as mock:
        mock.get("/Home/Bangumi/90").respond(text=DETAIL)
        detail = await MikanProvider().get_bangumi_detail("90")
    assert not detail.is_fallback and detail.title == "银河：第一季"
    assert detail.cover_url == SITE + "/images/Bangumi/poster.jpg"
    assert (detail.day_of_week, detail.day_label) == ("sat", "星期六")
    assert detail.rss_url == SITE + "/RSS/Bangumi?bangumiId=90"
    assert [(g.id, g.name, g.count) for g in detail.subgroups] == [
        ("583", "ANi", 1), ("615", "星空字幕组", 2), ("800", "待更新组", 0),
    ]
    assert all(g.rss_url == f"{detail.rss_url}&subgroupid={g.id}" for g in detail.subgroups)
    assert [(i.metadata.subgroup_id, i.metadata.subgroup) for i in detail.torrents] == [
        ("615", "星空字幕组"), ("615", "星空字幕组"), ("583", "ANi"),
    ]
    first, magnet_only, torrent_only = detail.torrents
    assert first.id == f"mikan-{HASH}" and first.title == "[联合发布] 银河 - 02 [1080P]"
    assert first.provider == "mikan" and first.preferred_engine == EngineType.ARIA2
    assert first.size_bytes == 1536 * 1024**2 and first.size_text == "1.5 GiB"
    assert first.published_at.isoformat() == "2026-11-20T20:30:00+08:00"
    assert first.download_payload.magnet == MAGNET
    assert first.download_payload.torrent_url == f"{SITE}/Download/20261120/{HASH}.torrent"
    assert magnet_only.id == "mikan-" + "cd" * 20 and magnet_only.download_payload.torrent_url is None
    assert torrent_only.download_payload.magnet is None
    assert torrent_only.download_payload.torrent_url == SITE + "/Download/third.torrent?x=1"


async def test_detail_rss_after_html_challenge():
    """站点返回验证页时读取本番 RSS，保留真实资源及降级原因。"""
    with respx.mock(base_url=SITE) as mock:
        mock.get("/Home/Bangumi/90").respond(text="<title>Just a moment...</title>")
        mock.get("/RSS/Bangumi", params={"bangumiId": "90"}).respond(text=RSS)
        detail = await MikanProvider().get_bangumi_detail("90")
    assert detail.is_fallback and "人机验证" in detail.message and "RSS" in detail.message
    assert detail.title == "银河：第一季" and detail.subgroups == []
    item, = detail.torrents
    assert item.metadata.subgroup == "ANi" and item.size_bytes == 1024
    assert item.download_payload.torrent_url == SITE + "/Download/rss.torrent"
    assert item.published_at.utcoffset() == timedelta(hours=8)


async def test_offline_wall_filter_and_all_card_details():
    """逐一打开十部快照，检查封面、种子样本、分组数量及精准订阅。"""
    with respx.mock as mock:
        for base in (SITE, "https://mikanime.tv"):
            mock.get(f"{base}/").mock(side_effect=httpx.ReadTimeout)
            mock.get(f"{base}/Home/Search").respond(503)
        mikan = MikanProvider()
        wall = await mikan.list_bangumi()
        assert wall.total == len(wall.items) == 10 and wall.is_fallback and "离线" in wall.message
        assert {i.day_of_week for i in wall.items} == {"mon", "tue", "wed", "thu", "fri", "sat", "sun", "movie", "ova"}
        for card in wall.items:
            mock.get(f"/Home/Bangumi/{card.bangumi_id}").mock(side_effect=httpx.ConnectError)
            mock.get(card.rss_url).respond(text="<html>服务暂不可用</html>")
            detail = await mikan.get_bangumi_detail(card.bangumi_id)
            assert detail.is_fallback and "离线" in detail.message
            assert detail.title == card.title and detail.cover_url == card.cover_url
            assert detail.day_label == card.day_label and not card.updated_today
            assert detail.rss_url == card.rss_url and detail.torrents and detail.subgroups
            assert sum(g.count for g in detail.subgroups) == len(detail.torrents)
            for group in detail.subgroups:
                releases = [i for i in detail.torrents if i.metadata.subgroup_id == group.id]
                assert releases and len(releases) == group.count
                assert group.rss_url == f"{card.rss_url}&subgroupid={group.id}"
                assert all(i.metadata.subgroup == group.name and i.download_payload.torrent_url for i in releases)
        filtered = await mikan.list_bangumi("weekend", "柯南")
        missing = await mikan.list_bangumi("mon", "柯南")
    assert filtered.total == 1 and filtered.items[0].title == "名侦探柯南"
    assert missing.is_fallback and missing.total == 0


async def test_unknown_bangumi_offline():
    """未收录的番剧不可达时保留原编号和订阅地址。"""
    with respx.mock(base_url=SITE) as mock:
        mock.get("/Home/Bangumi/99999").respond(404)
        mock.get("/RSS/Bangumi", params={"bangumiId": "99999"}).respond(404)
        detail = await MikanProvider().get_bangumi_detail("99999")
    assert detail.is_fallback and "尚无" in detail.message
    assert detail.rss_url.endswith("bangumiId=99999") and detail.torrents == []


async def test_standalone_router_auth_and_contract(tmp_path):
    """只在测试应用挂载独立路由，验证两个入口共用会话鉴权。"""
    app = create_app(Settings(data_dir=tmp_path, db_path=tmp_path / "core.sqlite", bin_dir=tmp_path, session_token="abc"))
    app.include_router(anime_router)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver",
    ) as client:
        path = "/api/anime/bangumi"
        for endpoint in [path, path + "/90"]:
            assert (await client.get(endpoint)).status_code == 401
        client.headers["X-ED-Token"] = "abc"
        with respx.mock(base_url=SITE) as mock:
            mock.get("/Home/Search", params={"searchstr": "银河"}).respond(text=SEARCH)
            mock.get("/Home/Bangumi/90").respond(text=DETAIL)
            result = await client.get(path, params={"day": "movie", "q": "银河"})
            detail = await client.get(path + "/90")
        assert result.status_code == 200 and result.json()["items"][0]["bangumi_id"] == "91"
        assert detail.status_code == 200 and detail.json()["torrents"][0]["metadata"]["subgroup_id"] == "615"
        assert (await client.get(path, params={"day": "unknown"})).status_code == 422
        assert (await client.get(path + "/wrong")).status_code == 422


@pytest.mark.asyncio
async def test_anime_routes_preserve_source_and_block_cross_id_fallback(tmp_path):
    """P2-03：番剧列表带回实际来源标签，且显式指定 source=mikan 时不跨源按 Mikan ID 查 Bangumi.tv。"""
    from unittest.mock import AsyncMock
    from app.core.models import BangumiListResponse
    from app.providers.anime.bangumi import BangumiProvider

    app = create_app(Settings(data_dir=tmp_path, db_path=tmp_path / "core.sqlite", bin_dir=tmp_path, session_token="abc"))
    app.include_router(anime_router)
    bgm = BangumiProvider()
    bgm.list_bangumi = AsyncMock(return_value=BangumiListResponse(source="bangumi", items=[], total=0, is_fallback=False))
    bgm.get_bangumi_detail = AsyncMock()

    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers={"X-ED-Token": "abc"},
    ) as client:
        app.state.services.providers.bangumi_provider = bgm
        with respx.mock(base_url=SITE) as mock:
            mock.get("/Home/Bangumi/90").respond(404)
            mock.get("/RSS/Bangumi", params={"bangumiId": "90"}).respond(404)
            detail = (await client.get("/api/anime/bangumi/90", params={"source": "mikan"})).raise_for_status().json()
        assert detail["source"] == "mikan" and detail["is_fallback"] is True
        bgm.get_bangumi_detail.assert_not_awaited()

        bgm_wall = (await client.get("/api/anime/bangumi", params={"source": "bangumi"})).raise_for_status().json()
        assert bgm_wall["source"] == "bangumi"

        # source=auto 下缺失的 Mikan ID 也不再跨源按数字 ID 回落到 Bangumi.tv
        auto_detail = (await client.get("/api/anime/bangumi/90", params={"source": "auto"})).raise_for_status().json()
        assert auto_detail["source"] == "mikan" and auto_detail["is_fallback"] is True
        bgm.get_bangumi_detail.assert_not_awaited()


@pytest.mark.asyncio
async def test_bangumi_detail_disk_cache_stale_while_revalidate(tmp_path):
    """番剧详情落盘持久化：冷内存重启或过期后立即秒回磁盘快照，并在后台静默刷新；refresh=true 强制拉取。"""
    app = create_app(Settings(data_dir=tmp_path, db_path=tmp_path / "core.sqlite", bin_dir=tmp_path, session_token="abc"))
    app.include_router(anime_router)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver", headers={"X-ED-Token": "abc"},
    ) as client:
        with respx.mock(base_url=SITE) as mock:
            route = mock.get("/Home/Bangumi/90").respond(text=DETAIL)
            first = (await client.get("/api/anime/bangumi/90")).raise_for_status().json()
            assert first["title"] == "银河：第一季" and route.call_count == 1

            # 清空内存缓存（模拟应用重启或过期），上游较慢时立即秒回磁盘快照并异步刷新
            import asyncio
            app.state.services.api_cache.clear()
            slow_text = DETAIL.replace("银河 - 02", "银河 - 03")

            async def slow_detail(_request):
                await asyncio.sleep(0.06)
                return httpx.Response(200, text=slow_text)

            route.mock(side_effect=slow_detail)
            cached = (await client.get("/api/anime/bangumi/90")).raise_for_status().json()
            assert cached["torrents"][0]["title"] == "[联合发布] 银河 - 02 [1080P]"

            # 等待后台刷新完成并落盘，随后 refresh=true 取最新
            pending = [t for (ns, _), t in app.state.services.api_cache._pending.items() if ns == "bangumi_detail"]
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            route.respond(text=slow_text)
            fresh = (await client.get("/api/anime/bangumi/90", params={"refresh": "true"})).raise_for_status().json()
            assert any("银河 - 03" in item["title"] for item in fresh["torrents"])
