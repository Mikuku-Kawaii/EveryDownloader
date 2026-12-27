"""游戏来源、凭证、下载归档和本地程序绑定的回归测试。"""

import asyncio
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import httpx
import pytest
import pytest_asyncio
import respx

from app.config import Settings
from app.core.game_archive import process_archives, volumes
from app.core.games import Game
from app.main import create_app
from app.providers.game_catalog import ROOT, grouped
from app.providers.game_sources import KEY_DEMO

WORK = {"id": "1444", "display_name": "narcissu", "medium": "galgame", "localized": {"zh-Hans": {"value": "水仙"}},
        "refs": [{"source": "vndb", "external_id": "v10"}], "ratings": [{"source": "vndb", "score": 7.5}],
        "tags": [{"display_name": "剧情"}, {"display_name": "剧透", "spoiler": "major"}]}
GAME = {"key": "nextmoe-1444", "title": "水仙", "refs": {"nextmoe": "1444"}}


@pytest_asyncio.fixture
async def library(tmp_path):
    config = Settings(data_dir=tmp_path, db_path=tmp_path / "db", bin_dir=tmp_path / "bin", session_token="")
    app = create_app(config)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            await client.patch("/api/settings", json={"download_dir": str(tmp_path / "downloads")})
            yield client, app.state.services.db


@pytest.mark.asyncio
async def test_public_and_private_sources(library):
    client, db = library
    with respx.mock(assert_all_called=False) as mock:
        mock.get(ROOT + "/catalog/works").respond(json={"items": [WORK], "next_cursor": "cur_24"})
        mock.post("https://api.vndb.org/kana/vn").respond(json={"results": [
            {"id": "v10", "titles": [], "title": "narcissu", "developers": [], "platforms": ["win"],
             "languages": ["ja"], "length_minutes": 111, "rating": 75}]})
        listing = (await client.get("/api/games")).json()
        assert listing["next_cursor"] == "cur_24"
        game, = listing["items"]
        assert game["title"] == "水仙" and game["platforms"] == ["Windows"] and game["tags"] == ["剧情"]
        assert game["minutes"] == 111 and game["ratings"]["VNDB"] == 7.5
        assert (await client.get("/api/games?source=touchgal&q=one")).json()["notices"]
        assert (await client.post("/api/games/resolve", json={"resource_id": "123"})).status_code == 409
        resp = await client.patch("/api/games/access", json={"nextmoe": "test-token"})
        assert resp.json() == {"nextmoe": True, "touchgal": False} and "test-token" not in resp.text
        mock.get(ROOT + "/catalog/works/1444").respond(json={**WORK, "releases": [
            {"platform": "and", "lang": "zh-Hans", "official": True, "freeware": True}]})
        mock.get(ROOT + "/letmoe/works/1444/resources").respond(json={"items": [
            {"id": 123, "type": "game", "title": "测试版本", "web_url": "https://www.letmoe.com/game/1444"}]})
        mock.get(ROOT + "/moyu/patches").respond(json={"items": [
            {"resources": [{"id": 12, "type": "manual", "web_url": "https://www.moyu.moe/galgame/12"}]}]})
        link = mock.get(ROOT + "/letmoe/resources/123/file").respond(json={"mirrors": [
            {"kind": "hosted", "id": "1", "url": "https://files.example/test.zip?key=shortsecret"},
            {"kind": "external_link", "id": "2", "url": "https://pan.quark.cn/s/fake", "extract_code": "abcd"}]})
        detail = (await client.post("/api/games/detail", json={"game": game})).json()["game"]
        assert not link.called and "Android" in detail["platforms"] and "官方中文" in detail["languages"]
        assert any(x["kind"] == "汉化补丁" for x in detail["links"])
        resp = await client.post("/api/games/resolve", json={"resource_id": "123"})
        assert "no-store" in resp.headers["Cache-Control"] and "shortsecret" not in resp.text
        assert resp.json()["mirrors"][1]["passcode"] == "abcd"
        assert link.calls[0].request.headers["authorization"] == "Bearer test-token"
        assert link.call_count == 1
        await client.patch("/api/games/access", json={"nextmoe": ""})
        assert not db.games.mirrors


@pytest.mark.asyncio
async def test_local_records_and_credentials(library):
    client, db = library
    base = "/api/games/library"
    resp = await client.post(base, json={"game": GAME, "password": "not-a-code", "favorite": True})
    assert resp.json()["favorite"] and "not-a-code" not in resp.text
    assert (await client.post(base + "/nextmoe-1444/password")).json()["password"] == "not-a-code"
    assert (await client.post(base + "/nextmoe/password")).status_code == 422
    assert (await client.post(base + "/nextmoe-1444/launch", json={"path": "bad.exe"})).status_code == 409
    assert (await client.post(base, json={"game": {**GAME, "key": "../test"}})).status_code == 422
    assert (await client.post(base, json={"game": GAME})).json()["favorite"]
    await client.delete(base + "/nextmoe-1444")
    assert not await db.games.secret(GAME["key"])
    assert (await client.get(base)).json() == {"items": []}


@pytest.mark.asyncio
async def test_launch_binding_and_clock(library, tmp_path, monkeypatch):
    client, db = library
    await db.games.put(Game(**GAME))
    file = tmp_path / "test.exe"
    file.write_bytes(b"MZ-demo")
    await db.games.bind(GAME["key"], file)
    file.write_bytes(b"MZ-changed")
    with pytest.raises(ValueError, match="重新选择"):
        await db.games.launch(GAME["key"])
    await db.games.bind(GAME["key"], file)
    stopped = asyncio.Event()
    class Process:
        async def wait(self):
            await stopped.wait()

    async def run(*args, **kwargs):
        assert args == (str(file),) and "ED_SESSION_TOKEN" not in kwargs["env"]
        return Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", run)
    await db.games.launch(GAME["key"])
    assert (await db.games.records())[0].running
    with pytest.raises(ValueError):
        await db.games.launch(GAME["key"])
    stopped.set()
    await db.games.sessions[GAME["key"]]
    assert not (await db.games.records())[0].running


def test_merge_different_editions():
    games = grouped([Game(**GAME), Game(key="nextmoe-12", title="水仙", refs={"nextmoe": "12"}),
                     Game(key="steam-13", title="水仙", refs={"steam": "13"})])
    assert len(games) == 3


def test_multivolume_and_zip_safety(tmp_path):
    parts = [Path(s) for s in ["a.part01.rar", "a.part03.rar", "b.7z.001", "b.7z.003", "c.z01"]]
    entries, warnings = volumes(parts)
    assert len(entries) == 2 and len(warnings) == 3
    assert "c.zip" in warnings[-1]
    with ZipFile(tmp_path / "good.zip", "w") as z:
        z.writestr("目录/游戏?.txt", "测试")
    with ZipFile(tmp_path / "evil.zip", "w") as z:
        z.writestr("allowed.txt", b"ok")
        z.writestr("../escape.exe", b"bad")
    files, note = process_archives(tmp_path, True, "")
    assert len(files) == 1 and files[0].name == "游戏_.txt"
    assert "evil.zip" in note and not (tmp_path / "escape.exe").exists()
    assert not (tmp_path / "evil.zip 解压").exists()


@pytest.mark.asyncio
async def test_game_transfer_and_archive(library, tmp_path):
    client, db = library
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        z.writestr("demo/readme.txt", b"test")
    await db.games.put(Game(**GAME))
    with respx.mock(assert_all_called=False) as mock:
        mock.get(KEY_DEMO).respond(content=buf.getvalue(), headers={"Content-Type": "application/zip"})
        result = await client.post("/api/tasks", json={
            "title": "水仙", "provider": "key", "category": "cloud", "engine": "http_tree",
            "payload": {"url": KEY_DEMO, "filename": "demo.zip"},
            "options": {"game_id": GAME["key"], "game_title": "水仙", "game_kind": "试玩版", "game_extract": True},
        })
        assert result.is_success, result.text
        for _ in range(160):
            task = await db.get_task(result.json()["id"])
            if task.status in ("completed", "failed"):
                break
            await asyncio.sleep(0.05)
        assert task.status == "completed", task.error_message
        entry = (await db.games.records())[0]
        assert Path(entry.folder).is_relative_to(tmp_path / "downloads" / "Games")
        assert list(Path(entry.folder).rglob("readme.txt")) and not entry.executable
        archive, = entry.archives
        assert Path(archive.folder).is_dir() and Path(archive.folder).is_relative_to(entry.folder)
        assert archive.method == "直链" and archive.kind == "试玩版"
        await db.games.forget(GAME["key"])
        await db.games.put(Game(**GAME))
        assert not (await db.games.records())[0].archives and Path(archive.folder).is_dir()


@pytest.mark.asyncio
async def test_site_links_and_touchgal_metadata(library):
    """作品页立即可导入，授权后只取元数据和原站资源页。"""
    from app.providers.game_catalog import TOUCH

    client, _ = library
    with respx.mock(assert_all_called=False) as mock:
        for url, src in (("https://galgames.vip/posts/ABC123?from=private", "huang"),
                         ("https://www.touchgal.pro/abcd1234?token=private", "touchgal")):
            resp = await client.get("/api/games", params={"q": url})
            card, = resp.json()["items"]
            assert card["links"][0]["source"] == src and "private" not in resp.text
        foreign = await client.get("/api/games", params={"q": "https://www.touchgal.pro.other/abcd1234"})
        assert not foreign.json()["items"] and not mock.calls
        await client.patch("/api/games/access", json={"touchgal": "test-touch-token"})
        url = TOUCH + "/games/abcd1234"
        info = mock.get(url).respond(json={"data": {"uniqueId": "abcd1234", "name": "测试游戏",
            "companies": [{"name": "测试会社"}], "language": ["zh-Hans"], "platform": ["PC"],
            "type": ["ADV"], "tags": ["推理"], "rating": {"average": 8.1}}})
        link = "https://www.touchgal.pro/abcd1234?tab=resources&resourceId=42"
        mock.get(url + "/resources").respond(json={"data": {"items": [{"name": "测试版", "deepLink": link}]}})
        mock.get(url + "/patches").respond(json={"data": {"items": [{"name": "补丁", "deepLink": "https://other.invalid/"}]}})
        known = (await client.get("/api/games", params={"q": "https://www.touchgal.pro/abcd1234"})).json()["items"][0]
        assert known["ratings"]["TouchGal"] == 8.1 and known["platforms"] == ["Windows"]
        assert known["tags"] == ["ADV", "推理"] and info.calls[0].request.headers["authorization"] == "Bearer test-touch-token"
        resp = await client.post("/api/games/detail", json={"game": known})
        links = resp.json()["game"]["links"]
        assert link in {l["url"] for l in links} and all(l["action"] == "page" for l in links)
        assert "other.invalid" not in resp.text and "test-touch-token" not in resp.text


@pytest.mark.asyncio
async def test_public_source_degradation(library):
    """密钥失效或浏览器专用来源不应伪造可下载条目。"""
    client, _ = library
    with respx.mock(assert_all_called=False) as mock:
        await client.patch("/api/games/access", json={"touchgal": "invalid-token"})
        mock.get("https://developer.touchgal.com/api/v1/games/search").respond(status_code=401)
        denied = (await client.get("/api/games", params={"q": "测试", "source": "touchgal"})).json()
        assert "密钥" in denied["notices"][0] and not denied["links"]
        assert not denied["items"] and "invalid-token" not in str(denied)
        for src in ("huang", "itch"):
            result = (await client.get("/api/games", params={"q": "测试", "source": src})).json()
            assert not result["links"] and not result["items"]
        mock.get("https://www.moyu.moe/").respond(text=(
            '<a href="/galgame/122"><img alt="演示游戏">汉化</a>'
            '<a href="/galgame/132"><img alt="其他游戏">存档</a>'))
        mock.get(ROOT + "/catalog/works").respond(json={"items": []})
        patches = (await client.get("/api/games?section=translated")).json()["items"]
        assert [item["title"] for item in patches] == ["演示游戏"]


def test_game_links_reject_html_responses():
    from app.engines.base import EngineError, validate_download_response

    for filename in ("part01.rar", "test.7z", "test.zip", "test.7z.001", "test.z01", "test.r00"):
        with pytest.raises(EngineError, match="网页"):
            validate_download_response(httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}),
                                       Path(filename), "https://example.org/file")


@pytest.mark.asyncio
async def test_hosted_link_redeemed_once(library):
    from app.providers.game_sources import hosted_file

    client, db = library
    await client.patch("/api/games/access", json={"nextmoe": "hosted-token"})
    with respx.mock() as mock:
        endpoint = mock.get(ROOT + "/letmoe/resources/900/file").respond(json={
            "mirrors": [{"id": "10", "kind": "hosted", "url": "https://example.org/a.zip?sig=one-time"}]
        })
        result = await client.post("/api/games/resolve", json={"resource_id": "900"})
        assert result.is_success and "one-time" not in result.text
        async with httpx.AsyncClient() as transport:
            entry = await hosted_file(transport, db.games, {"resource_id": "900", "mirror_id": "10"})
        assert entry["filename"] == "a.zip" and entry["url"].endswith("?sig=one-time")
        assert endpoint.call_count == 1 and not db.games.mirrors
