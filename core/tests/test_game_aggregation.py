"""验证作品级链接、公开资源数量、时间窗口及跨站聚合。"""

from datetime import date, timedelta

import httpx
import pytest

from app.core.games import Game, GameLink
from app.providers.game_catalog import catalog_game
from app.providers.game_links import public_page, resource_summary
from app.providers.game_sources import catalog, details, patch_rows


class Anonymous:
    async def secret(self, key):
        return ""


def work_row(ident="90876"):
    return {"id": ident, "medium": "galgame", "display_name": "测试新作",
            "refs": [{"source": "steam", "external_id": "13"}, {"source": "steam", "external_id": "17"}],
            "claim": {"state": "live", "site": "kungal", "site_work_id": ident}}


def test_public_link_requires_matching_title_canonical_and_positive_count():
    game = Game(key="nextmoe-27", title="新作", original="Example")
    url = public_page("letmoe", "27")
    valid = '<h1>Example</h1><button id="kun-tab-resources">资源 7</button>'
    assert resource_summary("letmoe", game, url, valid).count == 7
    for markup in [valid.replace("Example", "Example 2"), valid.replace("资源 7", "资源 0"),
                   valid.replace("资源 7", "暂无资源"), '<link rel="canonical" href="https://www.letmoe.com/">' + valid]:
        assert resource_summary("letmoe", game, url, markup) is None

    # 资料区的外部链接和游戏资源相互独立，不能拿链接总数当作版本数。
    markup = '<h1>新作</h1><button>全部 19 个链接</button><button id="kun-tab-resource">本体资源下载</button>'
    assert resource_summary("kungal", game, public_page("kungal", "27"), markup) is None


@pytest.mark.asyncio
async def test_only_matched_sites_with_links_and_unambiguous_store():
    row = work_row()
    card = catalog_game(row)
    assert "steam" not in card.refs
    card.links += [
        GameLink(source="letmoe", action="resolve", label="过期授权记录", resource_id="2024"),
        GameLink(source="moyu", label="过期补丁", url="https://www.moyu.moe/galgame/90876", resource_id="77"),
    ]
    assert not patch_rows({"web_url": "https://www.moyu.moe/galgame/90876", "resources": []})

    def request(req):
        if req.url.host == "api.nextmoe.dev":
            return httpx.Response(200, json={**row, "links": [
                {"source": "steam", "is_identity": True, "url": "https://store.steampowered.com/app/17"}]})
        if req.url.host == "www.kungal.com":
            return httpx.Response(200, text=(
                '<h1>测试新作</h1><div><span>游戏本体</span><span>Windows 电脑版</span></div>'
                '<button>全部 19 个链接</button><button id="kun-tab-resource">本体资源下载</button>'))
        if req.url.host == "www.moyu.moe":
            return httpx.Response(200, text='<h1>测试新作</h1><span>已发布 0 个游戏补丁</span>')
        return httpx.Response(200, text='<h1>测试新作 2</h1><button id="kun-tab-resources">资源 5</button>')

    async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
        result = await details(client, Anonymous(), card, False)
    links = result["game"].links
    assert {link.source for link in links} == {"kungal", "steam"}
    kun = next(link for link in links if link.source == "kungal")
    assert kun.count is None and kun.platform == "Windows"
    assert next(link for link in links if link.source == "steam").url.endswith("/17")


@pytest.mark.asyncio
async def test_recency_filters_exclude_search_and_calendar_supports_month():
    requests = []

    def request(req):
        requests.append(req)
        return httpx.Response(200, json={"items": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
        for section, term in (("all", ""), ("hot", ""), ("new", ""), ("all", "旧作")):
            page = await catalog(client, Anonymous(), q=term, source="nextmoe", section=section,
                                 adult=False, cursor="", platform="", sort="", month="2025-11")
            assert page.links == []
    for req, days in zip(requests[:2], [180, 365]):
        assert req.url.params["released_after"] == (date.today() - timedelta(days=days)).isoformat()
        assert req.url.params["released_before"] == date.today().isoformat()
    assert requests[2].url.path.endswith("/calendar") and requests[2].url.params["month"] == "2025-11"
    assert "released_after" not in requests[3].url.params


@pytest.mark.asyncio
async def test_updates_merged_across_public_feeds():
    def request(req):
        if req.url.host == "api.nextmoe.dev":
            return httpx.Response(200, json={"items": [{**work_row(), "release_date": "2025-03-07"}]})
        if req.url.host == "www.letmoe.com":
            return httpx.Response(200, text=(
                '<a href="/game/90876"><p>测试新作</p><span title="2 个资源">2</span></a>'
                '<a href="/game/90877"><p>空目录</p><p>本站暂无资源</p></a>'
                '<a href="/game/90878"><p>仅有资料</p><span title="0 个资源">0</span></a>'))
        return httpx.Response(200, text='<a href="/galgame/90876"><img alt="测试新作">汉化</a>')

    async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
        result = await catalog(client, Anonymous(), q="", section="updates", source="all",
                               adult=False, cursor="", platform="", sort="")
    work, = result.items
    assert work.date == "2025-03-07"
    assert next(item.count for item in work.links if item.source == "letmoe") == 2
    assert {item.source for item in work.links} == {"moyu", "letmoe", "kungal"}
    assert all(item.url.endswith("/90876") for item in work.links)
