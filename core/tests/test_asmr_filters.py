"""验证标签目录、组合检索、分页和来源边界。"""

from urllib.parse import unquote

import pytest

from app.config import Settings
from app.main import create_app
from app.providers.audio.asmr_one import MIRRORS
from test_core_api import open_api

pytestmark = pytest.mark.asyncio
SEARCH = {"category": "audio", "subtype": "asmr"}


async def test_tag_list_cache_and_translations(tmp_path, respx_mock):
    """同名只出现一次，保留原文和多语种别名，坏条目不影响正常标签。"""
    tags = respx_mock.get(f"{MIRRORS[0]}/tags/").respond(json=[
        {"id": "2", "name": "雨声", "count": 18},
        {"id": 1, "name": "耳かき", "count": 420, "i18n": {
            "zh-cn": {"name": "掏耳"}, "en-us": {"name": "Ear Cleaning"}, "ja-jp": {"name": "耳かき"},
        }},
        {"id": 2, "name": "雨声", "count": 5},
        {"id": 3, "name": "R18", "count": 4},
        {"id": 4, "name": "带字幕", "count": 1},
        {"id": 5, "name": "空"}, {"id": 6, "name": "$tag$", "count": 6}, None,
    ])
    async with open_api(create_app(Settings(data_dir=tmp_path, session_token=""))) as client:
        for refresh in [False, False, True]:
            response = await client.get("/api/asmr/tags", params={"refresh": refresh})
            first, second = response.raise_for_status().json()
            assert first == {"id": "1", "name": "耳かき", "label": "掏耳", "aliases": ["Ear Cleaning"], "count": 420}
            assert second["label"] == "雨声" and second["count"] == 18
    assert tags.call_count == 2


async def test_tag_failures_retry(tmp_path, respx_mock):
    """上游不可用时不缓存错误，下一次请求能重新取得标签。"""
    routes = [respx_mock.get(base + "/tags/").respond(403) for base in MIRRORS]
    async with open_api(create_app(Settings(data_dir=tmp_path, session_token=""))) as client:
        assert (await client.get("/api/asmr/tags")).status_code == 502
        routes[0].respond(json=[{"id": 1, "name": "耳语", "count": 1}])
        assert (await client.get("/api/asmr/tags")).raise_for_status().json()[0]["name"] == "耳语"


async def test_tag_query_before_pagination_and_cache(tmp_path, respx_mock):
    """在上游同时筛选多个标签、分级和字幕，不混入其他音声源。"""
    search = respx_mock.get(url__startswith=MIRRORS[0] + "/search/").respond(json={
        "works": [{"id": 100001, "title": "雨夜", "has_subtitle": True, "dl_count": 0,
                   "rate_count": 120, "rate_average_2dp": 4.8, "create_date": "2025-04-15",
                   "tags": [{"name": "耳かき", "i18n": {"zh-cn": {"name": "掏耳"}}}, None, {"name": "$x"}]}],
    })
    params = {**SEARCH, "q": "雨 夜", "asmr_tag": ["耳かき", "治愈", "耳かき"], "asmr_age": "general",
              "has_lrc_only": True, "page": 2, "sort": "最新上架"}
    async with open_api(create_app(Settings(data_dir=tmp_path, session_token=""))) as client:
        response = (await client.get("/api/search", params=params)).raise_for_status().json()
        assert list(response["provider_status"]) == ["asmr_one"]
        assert [item["title"] for item in response["items"]] == ["雨夜"]
        item = response["items"][0]
        meta = item["metadata"]
        assert meta["work_tags"] == [{"name": "耳かき", "label": "掏耳"}]
        assert meta["sales"] == 0 and meta["rating"] == 4.8 and meta["rating_count"] == 120
        assert meta["subtitle_known"] and item["published_at"]
        url = search.calls.last.request.url
        assert unquote(url.path).endswith("/search/雨 夜 $tag:治愈$ $tag:耳かき$ $age:general$")
        assert url.params["subtitle"] == "1" and url.params["page"] == "2" and url.params["order"] == "create_date"
        params["asmr_tag"] = ["治愈", "耳かき"]
        assert (await client.get("/api/search", params=params)).status_code == 200
        assert search.call_count == 1
        params.update(asmr_age="adult", asmr_tag=list("甲乙丙丁戊"))
        assert (await client.get("/api/search", params=params)).status_code == 200
        assert search.call_count == 2 and search.calls.last.request.url.path.endswith("$age:adult$")
        assert search.calls.last.request.url.path.count("$tag:") == 5


async def test_invalid_tag_combinations(tmp_path, respx_mock):
    """无效操作符、超限和不支持标签的来源在本地拒绝。"""
    async with open_api(create_app(Settings(data_dir=tmp_path, session_token=""))) as client:
        for invalid in [
            {"asmr_tag": list("甲乙丙丁戊己")}, {"asmr_tag": "   "}, {"asmr_tag": "a\nb"},
            {"asmr_tag": "x" * 101}, {"asmr_tag": "耳语$ $age:adult$"}, {"asmr_age": "unknown"},
            {"q": "$tag:雨声$", "asmr_age": "general"}, {"provider": "asmr_en", "asmr_tag": "雨声"},
            {"category": "anime", "asmr_age": "adult"},
        ]:
            response = await client.get("/api/search", params={**SEARCH, **invalid})
            assert response.status_code == 400, invalid
    assert not respx_mock.calls
