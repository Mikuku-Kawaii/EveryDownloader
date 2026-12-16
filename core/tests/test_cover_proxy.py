"""离线验证图片代理安全边界及各数据源的封面补全。"""

import asyncio
import socket
from importlib import import_module
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from httpcore._backends.auto import AutoBackend

from app.config import Settings
from app.core.models import AppSettings, AudioSubtype, StreamParseRequest
from app.main import create_app
from app.providers.audio import nyaa_audio
from app.providers.audio.asmr_one import MIRRORS, AsmrOneProvider
from app.providers.audio.bandcamp import BandcampProvider
from app.providers.audio.nyaa_audio import NyaaAudioProvider
from app.providers.movie.tmdb import TmdbProvider
from app.providers.streaming import StreamSniffer, sniffer

pytestmark = pytest.mark.asyncio
_ROUTER = import_module("app.api.proxy_routes")
_TOKEN = "cover-test-token"
_PROXY_PATH = "/api/proxy/image"
_PUBLIC_IP = "93.184.215.14"
_IMDB = "https://v3.sg.media-imdb.com/suggestion/x"
_ITUNES = "https://itunes.apple.com/search"


@pytest_asyncio.fixture
async def desktop_api(tmp_path):
    """使用真实路由及独立数据库，模拟带会话 Token 的 Sidecar。"""
    app = create_app(Settings(data_dir=tmp_path, session_token=_TOKEN))
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:18765",
    ) as client:
        yield client


@pytest_asyncio.fixture
async def dns(monkeypatch):
    """提供可控 DNS 答案，禁止测试依赖外部解析。"""
    async def lookup(host, port, **kwargs):
        """模拟单个公网答案及混入私网地址的多记录答案。"""
        addresses = [_PUBLIC_IP, "192.168.1.40"] if host == "mixed.example." else [_PUBLIC_IP]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)) for address in addresses]

    resolver = AsyncMock(side_effect=lookup)
    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolver)
    return resolver


@pytest.mark.parametrize(("host", "media_type", "content", "referer"), [
    ("api.asmr.one", "image/png", b"\x89PNG\r\n\x1a\n", None),
    ("i0.hdslb.com", "image/jpeg", b"\xff\xd8\xff", "https://www.bilibili.com/"),
    ("www.bilibili.com", "image/jpeg", b"\xff\xd8\xff", "https://www.bilibili.com/"),
])
async def test_image_headers_authentication_and_cache(desktop_api, dns, respx_mock, host, media_type, content, referer):
    """验证两种鉴权方式、上游请求头及缓存命中时跳过 DNS 和 HTTP。"""
    url = f"https://{host}/cover"
    upstream = respx_mock.get(f"https://{_PUBLIC_IP}/cover").respond(
        content=content, headers={"Content-Type": media_type},
    )
    assert (await desktop_api.get(_PROXY_PATH, params={"url": url})).status_code == 401
    params = {"url": url, "token": _TOKEN}
    assert (await desktop_api.get(_PROXY_PATH, params=params, headers={"X-ED-Token": "wrong-token"})).status_code == 401
    assert not upstream.called and not dns.called

    first = await desktop_api.get(_PROXY_PATH, params=params)
    second = await desktop_api.get(_PROXY_PATH, params={"url": url}, headers={"X-ED-Token": _TOKEN})
    assert first.status_code == second.status_code == 200
    assert first.content == second.content == content
    assert first.headers["Content-Type"] == media_type
    assert second.headers["Cache-Control"] == "public, max-age=86400"
    assert upstream.call_count == dns.call_count == 1
    request = upstream.calls.last.request
    assert request.headers["Host"] == host
    assert request.headers.get("Referer") == referer
    assert request.headers["Accept"] == "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"
    assert "Mozilla/5.0" in request.headers["User-Agent"]
    assert (await desktop_api.get(_PROXY_PATH, params={"url": url})).status_code == 401

    assert str(_ROUTER._normalize_image_url(httpx.URL("http://p2.music.126.net/cover.jpg"))) == "https://p2.music.126.net/cover.jpg"


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/img", "http://10.0.0.8/img", "http://172.16.0.1/img", "http://192.168.1.2/img",
    "http://169.254.169.254/img", "http://localhost./img", "http://[::1]/img", "http://[fc00::1]/img",
    "http://[fe80::1]/img", "http://[::ffff:127.0.0.1]/img", "http://[::]/img", "http://0.0.0.0/img",
    "http://mixed.example/img", "file:///C:/cover.png", "ftp://example.org/cover.png",
])
async def test_image_blocks_non_public_destinations(desktop_api, dns, respx_mock, url):
    """拒绝内网字面量、混合 DNS 记录和非 HTTP 协议。"""
    response = await desktop_api.get(_PROXY_PATH, params={"url": url, "token": _TOKEN})
    assert response.status_code in (400, 403)
    assert not respx_mock.calls


@pytest.mark.parametrize("location", ["http://169.254.169.254/latest/meta-data/", "https://mixed.example/image"])
async def test_image_checks_each_redirect(desktop_api, dns, respx_mock, location):
    """先跟随公网相对跳转，随后拒绝指向内网的跳转。"""
    first = respx_mock.get(f"https://{_PUBLIC_IP}/first").respond(302, headers={"Location": "/second"})
    second = respx_mock.get(f"https://{_PUBLIC_IP}/second").respond(302, headers={"Location": location})
    response = await desktop_api.get(_PROXY_PATH, params={"url": "https://cdn.example/first", "token": _TOKEN})
    assert response.status_code == 403
    assert first.call_count == second.call_count == 1
    assert all(call.args[0] != _PUBLIC_IP for call in dns.call_args_list)


class _LargeImage(httpx.AsyncByteStream):
    async def __aiter__(self):
        """不声明总长度，逐块提供超过 8 MiB 的响应。"""
        for _ in range(9):
            yield b"x" * (1024 * 1024)


@pytest.mark.parametrize(("headers", "status"), [
    ({"Content-Type": "text/html"}, 415),
    ({"Content-Type": "image/png", "Content-Length": str(8 * 1024 * 1024 + 1)}, 413),
    ({"Content-Type": "image/png"}, 413),
])
async def test_image_rejects_html_and_large_bodies(desktop_api, dns, respx_mock, headers, status):
    """拒绝 HTML，并同时限制声明长度与无长度的流式响应。"""
    respx_mock.get(f"https://{_PUBLIC_IP}/cover").mock(return_value=httpx.Response(
        200, stream=_LargeImage(), headers=headers,
    ))
    response = await desktop_api.get(_PROXY_PATH, params={"url": "https://cdn.example/cover", "token": _TOKEN})
    assert response.status_code == status
    assert "Cache-Control" not in response.headers


async def test_image_cache_expires(desktop_api, dns, respx_mock, monkeypatch):
    """缓存有效期内直接返回，过期后重新解析和请求。"""
    now = [0.0]
    monkeypatch.setattr(_ROUTER, "monotonic", lambda: now[0])
    upstream = respx_mock.get(f"https://{_PUBLIC_IP}/cover").mock(side_effect=[
        httpx.Response(200, content=b"first", headers={"Content-Type": "image/png"}),
        httpx.Response(200, content=b"second", headers={"Content-Type": "image/png"}),
    ])
    params = {"url": "https://cdn.example/cover", "token": _TOKEN}
    assert (await desktop_api.get(_PROXY_PATH, params=params)).content == b"first"
    now[0] = 1799.0
    assert (await desktop_api.get(_PROXY_PATH, params=params)).content == b"first"
    now[0] = 1800.0
    assert (await desktop_api.get(_PROXY_PATH, params=params)).content == b"second"
    assert upstream.call_count == dns.call_count == 2


async def test_same_poster_concurrent_then_offline(desktop_api, monkeypatch):
    """重复卡片只取一次图，过期后网络失败可读旧图，恢复后能替换。"""
    clock, calls = [0], []
    began, release = asyncio.Event(), asyncio.Event()

    async def fetch(url, settings):
        calls.append(str(url))
        began.set()
        await release.wait()
        if len(calls) == 2:
            raise httpx.ConnectError("离线")
        return (b"poster" if len(calls) == 1 else b"fresh"), "image/webp"

    monkeypatch.setattr(_ROUTER, "_fetch_image", fetch)
    monkeypatch.setattr(_ROUTER, "monotonic", lambda: clock[0])
    params = {"url": "https://cdn.example/poster", "token": _TOKEN}
    requests = [asyncio.create_task(desktop_api.get(_PROXY_PATH, params=params)) for _ in range(4)]
    await began.wait()
    release.set()
    assert all(r.content == b"poster" for r in await asyncio.gather(*requests)) and len(calls) == 1
    clock[0] = 1801
    stale = await desktop_api.get(_PROXY_PATH, params=params)
    assert stale.content == b"poster" and stale.headers["cache-control"].endswith("max-age=60")
    assert (await desktop_api.get(_PROXY_PATH, params=params)).content == b"fresh"


async def test_mikan_static_cover_pins_usable_ipv4_with_unusable_aaaa(desktop_api, respx_mock, monkeypatch):
    """双栈代理下按已校验的 IPv4 连接官方封面，保留 HTTPS 域名及私网地址限制。"""
    host, path = "mikanani.me", "/images/Bangumi/202610/eb8f3663.jpg"
    answers = ["198.18.0.119", "2001::5db3:668c"]

    async def lookup(name, port, **kwargs):
        return [(socket.AF_INET6 if ":" in addr else socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, port)) for addr in answers]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
    upstream = respx_mock.get("https://198.18.0.119" + path).respond(content=b"poster", headers={"Content-Type": "image/webp"})
    params = {"url": "https://" + host + path, "token": _TOKEN}
    assert (await desktop_api.get(_PROXY_PATH, params=params)).content == b"poster"
    sent = upstream.calls.last.request
    assert sent.headers["Host"] == host and sent.extensions["sni_hostname"] == host
    answers.append("127.0.0.1")
    for target in ("https://" + host + path + "?other=1", "https://other.example" + path):
        assert (await desktop_api.get(_PROXY_PATH, params={**params, "url": target})).status_code == 403
    answers[:] = ["198.18.0.119", "2001::5db3:668c", "fd00::1"]
    assert (await desktop_api.get(_PROXY_PATH, params={**params, "url": params["url"] + "?v=3"})).status_code == 403
    answers[:] = ["2001::5db3:668c"]
    assert (await desktop_api.get(_PROXY_PATH, params={**params, "url": params["url"] + "?v=2"})).status_code == 403
    assert upstream.call_count == 1


@pytest.mark.parametrize("scheme", ["http", "https", "socks5"])
async def test_image_pins_proxy_target_and_preserves_tls(desktop_api, dns, monkeypatch, scheme):
    """启用显式 HTTP/SOCKS5 代理且未命中 Fake-IP 时，做完 SSRF 校验后保留原域名交给代理远端解析并校验 TLS。"""
    wire = AsyncMock()
    tls = []

    async def start_tls(ssl_context, server_hostname, timeout):
        """记录代理和目标 TLS 握手名称，模拟已建立的连接。"""
        assert ssl_context.check_hostname
        tls.append(server_hostname)
        return wire

    wire.start_tls.side_effect = start_tls
    wire.get_extra_info = lambda key: None
    image = b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nContent-Length: 3\r\nConnection: close\r\n\r\nPNG"
    if scheme == "socks5":
        wire.read.side_effect = [b"\x05\x00", b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00", image]
    else:
        wire.read.side_effect = [b"HTTP/1.1 200 Connection Established\r\n\r\n", image]
    connect = AsyncMock(return_value=wire)
    monkeypatch.setattr(AutoBackend, "connect_tcp", connect)
    headers = {"X-ED-Token": _TOKEN}
    settings = {"proxy_enabled": True, "proxy_url": f"{scheme}://proxy.example:8080"}
    (await desktop_api.put("/api/settings", json=settings, headers=headers)).raise_for_status()

    response = await desktop_api.get(_PROXY_PATH, params={"url": "https://cdn.example/cover"}, headers=headers)
    assert response.status_code == 200 and response.content == b"PNG"
    connect.assert_awaited_once()
    assert connect.call_args.kwargs["host"] == "proxy.example"
    assert tls == (["proxy.example", "cdn.example"] if scheme == "https" else ["cdn.example"])
    packets = [call.args[0] for call in wire.write.call_args_list]
    if scheme == "socks5":
        assert any(b"cdn.example" in packet for packet in packets)
        assert not any(socket.inet_aton(_PUBLIC_IP) in packet for packet in packets)
    else:
        assert packets[0].startswith(b"CONNECT cdn.example:443 ")
    assert any(b"Host: cdn.example" in packet for packet in packets)


async def test_image_tolerates_malformed_content_length(desktop_api, dns, respx_mock):
    """上游返回非数字 Content-Length 时容错继续按真实流体积校验，不误报 400。"""
    respx_mock.get(f"https://{_PUBLIC_IP}/cover").respond(
        content=b"PNG", headers={"Content-Type": "image/png", "Content-Length": "invalid-number"},
    )
    response = await desktop_api.get(_PROXY_PATH, params={"url": "https://cdn.example/cover", "token": _TOKEN})
    assert response.status_code == 200 and response.content == b"PNG"


async def test_asmr_covers_use_work_mirror_and_fallback(desktop_api, respx_mock, dns):
    """使用实际返回作品的镜像补全封面，并验证桌面搜索字段能加载代理。"""
    respx_mock.get(MIRRORS[0] + "/works").respond(503)
    respx_mock.get(MIRRORS[1] + "/works").respond(json={"works": [
        {"id": 123456, "title": "雨声", "mainCoverUrl": "images/cover.png", "samCoverUrl": "ignored.png"},
        {"id": 123457, "title": "风声", "samCoverUrl": "/art/small.png"},
        {"id": 123458, "title": "水声", "thumbnailCoverUrl": "http://api.asmr.one/art/thumb.png"},
        {"id": 123459, "title": "雪声"},
    ]})
    filters = {"subtype": AudioSubtype.ASMR}
    items, status = await AsmrOneProvider().search("", filters, 1, AppSettings())
    covers = [
        MIRRORS[1] + "/images/cover.png", "https://api.asmr.one/art/small.png",
        "https://api.asmr.one/art/thumb.png", MIRRORS[1] + "/cover/123459.jpg?type=main",
    ]
    assert status.ok and [item.cover_url for item in items] == covers
    assert all(item.cover_theme and item.cover_word.startswith("RJ") for item in items)

    search = await desktop_api.get("/api/search", params={"category": "audio", "subtype": "asmr", "provider": "asmr_one"},
                                   headers={"X-ED-Token": _TOKEN})
    image = httpx.URL(search.raise_for_status().json()["items"][0]["cover_url"])
    assert image.host == "127.0.0.1" and image.path == _PROXY_PATH
    assert image.params["url"] == covers[0]
    respx_mock.get(f"https://{_PUBLIC_IP}/api/images/cover.png").respond(
        content=b"cover", headers={"Content-Type": "image/png"},
    )
    assert (await desktop_api.get(image)).content == b"cover"


@pytest.mark.parametrize("api_key", ["", "unavailable"])
async def test_movie_uses_imdb_suggestion(respx_mock, api_key):
    """缺少 TMDB 密钥或请求失败时，按片名和年份选择真实海报。"""
    if api_key:
        respx_mock.get("https://api.themoviedb.org/3/search/movie").respond(401)
    respx_mock.get(f"{_IMDB}/The%20Thing.json").respond(json={"d": [
        {"id": "nm1234567", "l": "The Thing", "y": 1982, "qid": "actor"},
        {"id": "tt0905372", "l": "The Thing", "y": 2011, "qid": "movie"},
        {"id": "tt0084787", "l": "The Thing", "y": 1982, "qid": "movie",
         "i": {"imageUrl": "https://m.media-amazon.com/images/M/cover._V1_.jpg"}},
    ]})
    respx_mock.get(url__regex=r"^https://v3-cinemeta\.strem\.io/.*").respond(404)
    respx_mock.get(url__regex=r"^https://api\.tvmaze\.com/.*").respond(404)
    meta = await TmdbProvider().get_meta(" The Thing (1982) ", AppSettings(tmdb_api_key=api_key))
    assert not meta.is_fallback and meta.title == "The Thing (1982)"
    assert meta.imdb_id == "tt0084787" and meta.original_title == "The Thing" and meta.year == 1982
    assert meta.poster_url == "https://m.media-amazon.com/images/M/cover._V1_UX500_.jpg"


@pytest.mark.parametrize("attribute", ["src", "data-src", "data-original"])
async def test_bandcamp_cover_attributes(respx_mock, attribute):
    """HTML 辅助解析支持多图片属性，且 Discover JSON API 返回真实封面与主题词。"""
    from bs4 import BeautifulSoup

    html = f"""
        <div class="searchresult"><div class="heading"><a href="https://rain.bandcamp.com/album/sky">天空</a></div>
        <div class="subhead">by 青石</div><img {attribute}="//f4.bcbits.com/img/cover.jpg"></div>
    """
    parsed = BandcampProvider()._parse_search_html(BeautifulSoup(html, "html.parser"), "https://bandcamp.com")
    assert parsed[0].cover_url == "https://f4.bcbits.com/img/cover.jpg"
    assert parsed[0].cover_theme and parsed[0].cover_word == "青石"

    respx_mock.post("https://bandcamp.com/api/discover/1/discover_web").respond(json={
        "results": [{
            "title": "天空",
            "bandName": "青石",
            "itemUrl": "https://rain.bandcamp.com/album/sky",
            "primaryImage": {"imageId": 123456},
        }],
        "cursor": None,
    })
    items, status = await BandcampProvider().search("electronic", {}, 1, AppSettings())
    assert status.ok and items[0].cover_url == "https://f4.bcbits.com/img/a123456_16.jpg"
    assert items[0].cover_theme and items[0].cover_word == "青石"


async def test_nyaa_album_art_and_timeout(respx_mock, monkeypatch):
    """清理检索词，保留超时专辑，并复用已取得的 iTunes 封面。"""
    monkeypatch.setattr(nyaa_audio, "_COVER_TIMEOUT", 0.5)
    respx_mock.get("https://nyaa.si/").respond(text="""
        <rss><channel>
        <item><title>[Group] Artist - Album [FLAC] [24bit] [Hi-Res] [2024-03-08]</title>
              <link>https://nyaa.si/download/1.torrent</link></item>
        <item><title>Slow Record [FLAC]</title><link>https://nyaa.si/download/2.torrent</link></item>
        </channel></rss>
    """)
    artwork = respx_mock.get(_ITUNES, params={"term": "Artist Album", "entity": "album", "limit": "1"}).respond(
        json={"results": [{"artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/art/100x100bb.jpg"}]},
    )
    requested_slow_album = asyncio.Event()

    async def slow(request):
        """模拟持续等待，直到整页封面查询预算到期。"""
        requested_slow_album.set()
        await asyncio.sleep(10)

    respx_mock.get(_ITUNES, params={"term": "Slow Record", "entity": "album", "limit": "1"}).mock(side_effect=slow)
    provider = NyaaAudioProvider()
    items, status = await provider.search("", {}, 1, AppSettings())
    repeated, _ = await provider.search("", {}, 1, AppSettings())
    assert status.ok and status.count == 2 and requested_slow_album.is_set()
    assert items[0].cover_url == repeated[0].cover_url == "https://is1-ssl.mzstatic.com/image/thumb/art/600x600bb.jpg"
    assert items[1].cover_url is None and artwork.call_count == 1
    assert all(item.cover_theme and item.cover_word for item in items)


async def test_nyaa_limits_cover_lookups_to_first_twelve(respx_mock):
    """单页最多补全二十四条专辑，同时进行的 iTunes 查询不超过四次。"""
    entries = "".join(
        f"<item><title>Test album {index}</title><link>https://nyaa.si/download/{index}.torrent</link></item>"
        for index in range(25)
    )
    respx_mock.get("https://nyaa.si/").respond(text=f"<rss><channel>{entries}</channel></rss>")
    active = peak = 0

    async def artwork(request):
        """跟踪重叠的专辑查询并返回空结果。"""
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return httpx.Response(200, json={"results": []})

    upstream = respx_mock.get(_ITUNES).mock(side_effect=artwork)
    items, status = await NyaaAudioProvider().search("", {}, 1, AppSettings())
    assert status.ok and len(items) == 24 and peak == 4
    assert [call.request.url.params["term"] for call in upstream.calls] == [f"Test album {index}" for index in range(24)]


@pytest.mark.parametrize("url", ["https://www.youtube.com/watch?v=abcde_12345", "https://youtu.be/abcde_12345"])
async def test_youtube_thumbnail_without_engine(monkeypatch, url):
    """无 yt-dlp 时，从两种标准视频链接生成缩略图。"""
    monkeypatch.setattr(sniffer.shutil, "which", lambda name: None)
    result = await StreamSniffer().parse(StreamParseRequest(url=url), AppSettings())
    assert result.cover_url == "https://i.ytimg.com/vi/abcde_12345/hqdefault.jpg"


async def test_image_proxy_supports_tun_fake_ip_for_public_domains_only(desktop_api, respx_mock, monkeypatch):
    """本机 TUN Fake-IP（198.18.0.0/15）下合法公网域名按原域名拉图，裸 IP 或混入私网仍 403。"""
    async def fake_dns(host, port, **kwargs):
        if host == "mikanani.me.":
            addrs = ["2a03:2880:f127:83:face:b00c:0:25de", "198.18.0.31"]
        elif host == "poison.example.":
            addrs = ["198.18.0.31", "192.168.1.10"]
        else:
            addrs = [_PUBLIC_IP]
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addrs]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", AsyncMock(side_effect=fake_dns))
    upstream = respx_mock.get("https://mikanani.me/images/Bangumi/demo.jpg").respond(
        content=b"\xff\xd8\xff\xe0", headers={"Content-Type": "image/jpeg"},
    )
    ok_resp = await desktop_api.get(
        _PROXY_PATH, params={"url": "https://mikanani.me/images/Bangumi/demo.jpg", "token": _TOKEN},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.content == b"\xff\xd8\xff\xe0"
    assert upstream.calls.last.request.headers.get("Referer") == "https://mikanani.me/"

    literal_resp = await desktop_api.get(_PROXY_PATH, params={"url": "http://198.18.0.31/img.jpg", "token": _TOKEN})
    assert literal_resp.status_code == 403

    mixed_resp = await desktop_api.get(_PROXY_PATH, params={"url": "https://poison.example/img.jpg", "token": _TOKEN})
    assert mixed_resp.status_code == 403


async def test_anime_and_cloud_library_routes_proxy_covers(desktop_api, respx_mock):
    """P1-3：番剧墙、番剧详情与网盘资源广场封面统一经过 /api/proxy/image。"""
    headers = {"X-ED-Token": _TOKEN}
    (await desktop_api.patch(
        "/api/settings", json={"cloud_search_endpoint": "https://wenxi.example"}, headers=headers
    )).raise_for_status()
    respx_mock.get("https://mikanani.me/").respond(
        text='<div class="sk-bangumi" data-dayofweek="1"><ul class="an-ul"><li>'
        '<span class="js-expand_bangumi b-lazy" data-bangumiid="11" data-src="/images/Bangumi/mon.jpg"></span>'
        '<a class="an-text" href="/Home/Bangumi/11">新番</a></li></ul></div>'
    )
    respx_mock.get("https://mikanani.me/Home/Bangumi/11").respond(
        text='<div class="bangumi-poster" style="background-image: url(\'/images/Bangumi/poster.jpg\');"></div>'
        '<p class="bangumi-title">新番 <a class="mikan-rss" href="/RSS/Bangumi?bangumiId=11">RSS</a></p>'
    )
    respx_mock.get("https://wenxi.example/api/v1/resources/catalog").respond(
        json={
            "popular": [{"title": "网盘合集", "url": "https://pan.quark.cn/s/abc", "cover_url": "https://cdn.example/c.jpg"}],
            "categories": [],
        }
    )
    respx_mock.get("https://archive.org/advancedsearch.php").respond(json={"response": {"docs": []}})
    respx_mock.get("https://huggingface.co/api/datasets").respond(json=[])
    respx_mock.get("https://huggingface.co/api/models").respond(json=[])
    respx_mock.put("https://modelscope.cn/api/v1/dolphin/models").respond(json={"Data": {"Model": {"Models": []}}})
    respx_mock.get("https://api.github.com/search/repositories").respond(json={"items": []})
    respx_mock.get("https://gutendex.com/books/").respond(json={"results": []})
    respx_mock.get("https://openlibrary.org/search.json").respond(json={"docs": []})
    respx_mock.get("https://standardebooks.org/feeds/atom/new-releases").respond(text="<feed xmlns='http://www.w3.org/2005/Atom'/>")
    respx_mock.get("https://export.arxiv.org/api/query").respond(text="<feed xmlns='http://www.w3.org/2005/Atom'/>")
    respx_mock.get("https://commons.wikimedia.org/w/api.php").respond(json={"query": {"pages": {}}})
    respx_mock.get("https://api.openverse.org/v1/images/").respond(json={"results": []})
    respx_mock.get("https://search.f-droid.org/api/search_apps").respond(json={"apps": []})

    wall = (await desktop_api.get("/api/anime/bangumi", headers=headers)).raise_for_status().json()
    assert "/api/proxy/image" in wall["items"][0]["cover_url"]
    detail = (await desktop_api.get("/api/anime/bangumi/11", headers=headers)).raise_for_status().json()
    assert "/api/proxy/image" in detail["cover_url"]
    catalog = (await desktop_api.get("/api/cloud/resources/catalog", headers=headers)).raise_for_status().json()
    assert "/api/proxy/image" in catalog["popular"][0]["cover_url"]


async def test_image_proxy_normalizes_mikan_case_accepts_gzip_and_sniffs_octet_stream(desktop_api, respx_mock, monkeypatch):
    """mikanime.tv 大小写路径直出为 mikanani.me/images/Bangumi/，且兼容 gzip 与 octet-stream 魔数图片。"""
    import gzip
    from app.providers.anime.mikan import _asset

    assert _asset("/images/bangumi/202610/cover.jpg", "https://mikanime.tv") == "https://mikanani.me/images/Bangumi/202610/cover.jpg"

    async def lookup(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (_PUBLIC_IP, port))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
    mikan_route = respx_mock.get(f"https://{_PUBLIC_IP}/images/Bangumi/202610/8e2c071c.jpg").respond(
        content=gzip.compress(b"RIFF\x00\x00\x00\x00WEBP"),
        headers={"Content-Type": "application/octet-stream", "Content-Encoding": "gzip"},
    )
    resp = await desktop_api.get(
        _PROXY_PATH,
        params={"url": "https://mikanime.tv/images/Bangumi/202610/8e2c071c.jpg?width=400&format=webp", "token": _TOKEN},
    )
    assert resp.status_code == 200
    assert resp.headers["Content-Type"].startswith("image/webp")
    assert mikan_route.calls.last.request.headers["Host"] == "mikanani.me"
    assert mikan_route.calls.last.request.headers.get("Referer") == "https://mikanani.me/"

    # 非图片魔数的 octet-stream 仍严格拒绝 415
    respx_mock.get(f"https://{_PUBLIC_IP}/bad.bin").respond(
        content=b"<html>not image</html>",
        headers={"Content-Type": "application/octet-stream"},
    )
    bad = await desktop_api.get(_PROXY_PATH, params={"url": "https://cdn.example/bad.bin", "token": _TOKEN})
    assert bad.status_code == 415

    # 未安装 Brotli 解码器时拒绝 br，禁止将原始压缩字节当成图片缓存
    monkeypatch.setattr(_ROUTER.importlib.util, "find_spec", lambda name: None if name in ("brotli", "brotlicffi") else object())
    respx_mock.get(f"https://{_PUBLIC_IP}/br.jpg").respond(
        content=b"\xce\x80fake-br",
        headers={"Content-Type": "image/jpeg", "Content-Encoding": "br"},
    )
    br_resp = await desktop_api.get(_PROXY_PATH, params={"url": "https://cdn.example/br.jpg", "token": _TOKEN})
    assert br_resp.status_code == 502

    # 高压缩比 gzip 解压炸弹超过 8 MiB 在解压分配阶段直接 413 截断
    bomb = gzip.compress(b"\x89" * (8 * 1024 * 1024 + 4096))
    respx_mock.get(f"https://{_PUBLIC_IP}/bomb.png").respond(
        content=bomb,
        headers={"Content-Type": "image/png", "Content-Encoding": "gzip"},
    )
    bomb_resp = await desktop_api.get(_PROXY_PATH, params={"url": "https://cdn.example/bomb.png", "token": _TOKEN})
    assert bomb_resp.status_code == 413
