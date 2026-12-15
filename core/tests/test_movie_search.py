"""验证桌面实际使用的单源和聚合电影查询共享译名、过滤与排序规则。"""

import asyncio

import httpx
import pytest

from app.config import Settings
from app.core.models import AppSettings, MediaCategory, MediaItem, MovieMeta, ProviderHealth
from app.main import create_app
from app.providers.base import ProviderRegistry
from app.providers.movie.search import MovieLookup
from app.providers.movie.tmdb import TmdbProvider


def film(title, imdb=None):
    return MediaItem(id=title, title=title, provider="test", category="movie", preferred_engine="aria2",
                     metadata={"imdb_id": imdb} if imdb else {})


@pytest.mark.asyncio
async def test_movie_search_uses_shared_alias_and_discards_unrelated_popular_rows(tmp_path):
    calls = []
    meta_calls = []

    class Metadata:
        async def get_meta(self, query, settings):
            meta_calls.append(query)
            await asyncio.sleep(0)
            return MovieMeta(title="千与千寻", original_title="Spirited Away", year=2001, imdb_id="tt0245429")

    class Source:
        supported_categories = [MediaCategory.MOVIE]

        def __init__(self, name):
            self.name = name

        async def search(self, query, filters, page, settings):
            calls.append((self.name, query, page))
            rows = [film("Unrelated Top Movie (2024)")]
            if self.name == "yts" and query == "tt0245429":
                rows += [film("Sen to Chihiro no kamikakushi (2001)", "tt0245429")]
            if self.name == "knaben" and query == "Spirited Away":
                rows += [film("Making of Spirited Away"), film("Spirited.Away.2001.1080p")]
            return rows, ProviderHealth(ok=True, count=len(rows))

    registry = ProviderRegistry()
    registry.movie_meta_provider = Metadata()
    for name in ("knaben", "yts"):
        registry.register(Source(name))
    app = create_app(Settings(data_dir=tmp_path), providers=registry)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        query = {"category": "movie", "q": "千与千寻", "page": 2}
        bulk, single, info = await asyncio.gather(
            client.get("/api/search", params=query),
            client.get("/api/search", params={**query, "provider": "knaben"}),
            client.get("/api/movies/meta", params={"q": query["q"]}),
        )
        assert info.raise_for_status().json()["imdb_id"] == "tt0245429"
        items = bulk.raise_for_status().json()["items"]
        assert [it["metadata"]["search_relevance"] for it in items] == [3, 2, 1]
        assert [it["title"] for it in single.json()["items"]] == ["Spirited.Away.2001.1080p", "Making of Spirited Away"]
        assert single.json()["provider_status"]["knaben"]["count"] == 2
        assert meta_calls == ["千与千寻"]
        assert sorted(calls) == sorted([("knaben", "千与千寻", 2), ("knaben", "Spirited Away", 2), ("yts", "tt0245429", 2)])


def test_explicit_movie_identity_and_remake_year():
    meta = MovieMeta(title="沙丘", original_title="Dune", imdb_id="tt1160419", year=2021)
    by_id = MovieLookup.from_query("TT1160419", meta)
    assert by_id.rank(film("Dune (2021)", "tt1160419")) == 3
    assert by_id.rank(film("Dune (2021)", "tt9999999")) == 0
    assert by_id.rank(film("Dune (1984)")) == 0
    assert by_id.rank(film("Dune 2021 4K")) == 2
    assert by_id.rank(film("Dune Part Two (2021)")) == 0
    assert not MovieLookup.from_query("沙丘（1984）", meta).rank(film("Dune (2021)"))
    assert MovieLookup.from_query("Blade Runner 2049", None).rank(film("Blade.Runner.2049.2017.1080p")) == 2
    # 词边界、发布组后缀与非影视噪音过滤
    assert MovieLookup.from_query("Dune", meta).rank(film("Zita Dans La Peau Dune Naturiste")) == 0
    assert MovieLookup.from_query("Dune", meta).rank(film("Un film d'une vie 1080p")) == 0
    assert MovieLookup.from_query("Inception", None).rank(film("12.Horas.BDRip.XviD.Dual.Audio-iNCEPTiON")) == 0
    assert MovieLookup.from_query("Frieren", None).rank(film("[Cosplay] Frieren Photo Set 1080p")) == 0
    # 已确认片名与 IMDb 编号以及非中日韩多语种片名保留准确匹配
    assert MovieLookup.from_query("tt0295701", MovieMeta(title="xXx", original_title="xXx", imdb_id="tt0295701", year=2002)).rank(
        film("xXx (2002) 1080p BluRay", "tt0295701"),
    ) == 3
    assert MovieLookup.from_query("xXx", None).rank(film("xXx (2002) 1080p BluRay")) == 2
    assert MovieLookup.from_query("Аватар", None).rank(film("Аватар: Путь воды (2022) 1080p")) == 1
    assert MovieLookup.from_query("Шрек 2", None).rank(film("Frozen 2 (2019) 1080p")) == 0
    assert MovieLookup.from_query("Dune", None).rank(film("Frank Herbert - Dune (Books 1-6)")) == 0
    assert MovieLookup.from_query("The Jungle Book", None).rank(film("The.Jungle.Book.2016.1080p.BluRay")) == 2


@pytest.mark.asyncio
async def test_localized_movie_lookup_ignores_other_entities_and_wrong_year(respx_mock):
    respx_mock.get("https://www.wikidata.org/w/api.php").respond(json={"search": [
        {"label": "Titanic", "description": "British passenger liner", "match": {"text": "泰坦尼克号"}},
        {"label": "Titanic", "description": "1953 film directed by Jean Negulesco", "match": {"text": "泰坦尼克号"}},
        {"label": "Titanic", "description": "1997 film directed by James Cameron", "match": {"text": "泰坦尼克号"}},
    ]})
    respx_mock.get("https://v3.sg.media-imdb.com/suggestion/x/Titanic.json").respond(json={"d": [
        {"id": "tt0046435", "l": "Titanic", "y": 1953}, {"id": "tt0120338", "l": "Titanic", "y": 1997},
    ]})
    respx_mock.get("https://v3-cinemeta.strem.io/meta/movie/tt0120338.json").respond(json={"meta": {
        "name": "Titanic", "imdbRating": "7.9", "description": "A seventeen-year-old aristocrat falls in love.",
    }})
    meta = await TmdbProvider().get_meta("泰坦尼克号（1997）", AppSettings())
    assert (meta.original_title, meta.year, meta.imdb_id) == ("Titanic", 1997, "tt0120338")
    assert meta.tmdb_rating == 7.9 and "aristocrat" in meta.overview
