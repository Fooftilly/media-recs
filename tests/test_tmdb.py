from unittest.mock import patch

import httpx

import tunnel_keys
from tests.support import LibraryCase
from tests.test_thumbnails import jpeg

TOKEN = "example.read.token"
TV = dict(tmdb_type="tv", source_id="10", locale="sr-RS")
SERIES = dict(
    id=10,
    name="Signali",
    original_name="Signals",
    first_air_date="2019-01-01",
    poster_path="/cover.jpg",
    original_language="fr",
    spoken_languages=[dict(iso_639_1="fr"), dict(iso_639_1="en")],
    created_by=[dict(name="Jo North")],
    production_companies=[dict(name="Studio")],
    networks=[dict(name="Telecast")],
    episode_run_time=[45],
    external_ids=dict(imdb_id="tt1234567", wikidata_id="Q987"),
    aggregate_credits=dict(
        cast=[dict(name="Alex")], crew=[dict(name="Taylor", jobs=[dict(job="Director")])]
    ),
    seasons=[dict(season_number=1, episode_count=2, name="Season one")],
)
MATCH = dict(provider="TMDB", title="Signali", poster_path="/cover.jpg", **TV)


class ProviderTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.lookup = self.enterContext(patch("tunnel_keys.lookup", return_value=TOKEN))
        self.send = self.enterContext(patch("httpx.AsyncHTTPTransport.handle_async_request"))

    def respond(self, path, payload, data):
        self.send.return_value = httpx.Response(200, json=data)
        response = self.owner.post("/screen/" + path, json=payload)
        response.raise_for_status()
        return response.json(), self.send.await_args.args[0]

    def test_title_find_details_and_season(self):
        with patch("tunnel_keys._matches", return_value=["/entry"]):
            self.assertEqual(self.owner.get("/screen/providers").json(), {"tmdb": True})
        self.lookup.assert_not_called()
        query = dict(media_type="tv_show", title="tt1234567", provider="TMDB", locale="sr-RS")
        rows, request = self.respond("search", query, dict(tv_results=[SERIES]))
        self.assertEqual(request.url.path, "/3/find/tt1234567")
        self.assertEqual(request.url.params["external_source"], "imdb_id")
        self.assertEqual(request.url.params["language"], "sr-RS")
        self.assertEqual(request.headers["Authorization"], "Bearer " + TOKEN)
        self.assertNotIn(TOKEN, str(request.url))
        self.assertEqual(rows[0]["original_title"], "Signals")
        record, request = self.respond("tmdb", TV, SERIES)
        self.assertEqual(request.url.path, "/3/tv/10")
        self.assertEqual(request.url.params["append_to_response"], "aggregate_credits,external_ids")
        for key, value in dict(
            **MATCH,
            created_by="Jo North",
            director="Taylor",
            cast="Alex",
            network="Telecast",
            production_companies="Studio",
            imdb_id="tt1234567",
            wikidata_id="Q987",
            runtime_minutes=45,
            language_codes=["fr", "en"],
        ).items():
            self.assertEqual(record[key], value)
        episodes, request = self.respond(
            "episodes",
            dict(**TV, season=1),
            dict(season_number=1, episodes=[dict(episode_number=2, name="Arrival")]),
        )
        self.assertEqual(request.url.path, "/3/tv/10/season/1")
        self.assertEqual(episodes[0]["name"], "Arrival")
        self.assertFalse(self.db.items())
        self.lookup.assert_called_with(tunnel_keys.TMDB)

    def test_episode_catalog_identity_and_dates(self):
        query = dict(**TV, season=1)
        episode = dict(episode_number=1, season_number=1, show_id=10, air_date="2020-05-10?")
        for mismatch in (dict(show_id=20), dict(season_number=2)):
            self.send.return_value = httpx.Response(
                200, json=dict(season_number=1, episodes=[episode, dict(episode, **mismatch)])
            )
            self.assertEqual(self.owner.post("/screen/episodes", json=query).status_code, 502)
        rows, _ = self.respond("episodes", query, dict(season_number=1, episodes=[episode]))
        self.assertEqual(rows[0]["air_date"], "")
        rows, _ = self.respond(
            "episodes", query, dict(season_number=1, episodes=[episode] + [{}] * 999 + [episode])
        )
        self.assertEqual(rows, [])

    def test_documentary_uses_movie_namespace_and_wikidata_supplement(self):
        film = dict(
            id=10,
            title="Wave",
            release_date="2017-02-01",
            runtime=80,
            credits=dict(crew=[dict(job="Director", name="Jo")]),
            external_ids=dict(wikidata_id="Q7"),
        )
        rows, request = self.respond(
            "search",
            dict(provider="TMDB", media_type="documentary", title="Wave"),
            dict(results=[film]),
        )
        self.assertEqual(request.url.path, "/3/search/movie")
        self.assertEqual(rows[0]["tmdb_type"], "movie")
        record, request = self.respond("tmdb", dict(source_id="10", tmdb_type="movie"), film)
        self.assertEqual(request.url.path, "/3/movie/10")
        self.assertEqual(record["director"], "Jo")

        def claim(value):
            return [{"mainsnak": {"datavalue": {"value": value}}}]

        extra, request = self.respond(
            "wikidata",
            dict(wikidata_id="Q7"),
            {
                "entities": {
                    "Q7": {"claims": {"P345": claim("tt1234567"), "P18": claim("Wave photo.jpg")}}
                }
            },
        )
        self.assertEqual(extra, dict(imdb_id="tt1234567", commons_file="Wave photo.jpg"))
        self.assertNotIn("Authorization", request.headers)
        self.assertEqual(request.url.params["ids"], "Q7")

    def test_no_fallback_or_leaked_tokens(self):
        self.lookup.return_value = None
        self.assertEqual(self.owner.post("/screen/tmdb", json=TV).status_code, 503)
        self.assertEqual(
            self.owner.post("/screen/tmdb", json=dict(TV, source_id="../bad")).status_code, 422
        )
        self.send.assert_not_called()
        self.lookup.return_value = TOKEN
        for status, expected in [(401, 502), (429, 429), (500, 502), (302, 502)]:
            self.send.return_value = httpx.Response(status, text=TOKEN)
            response = self.owner.post("/screen/tmdb", json=TV)
            self.assertEqual(response.status_code, expected)
            self.assertNotIn(TOKEN, response.text)
        self.assertEqual(self.send.await_count, 4)

    def test_covers_respect_settings_and_provider(self):
        show, request = self.respond(
            "tvmaze",
            dict(source_id="123"),
            dict(
                id=123,
                name="Show",
                image={
                    "medium": "https://static.tvmaze.com/uploads/images/medium_portrait/1/4.jpg"
                },
                externals=dict(imdb="tt1234567"),
            ),
        )
        self.assertEqual(show["imdb_id"], "tt1234567")
        self.assertNotIn("Authorization", request.headers)
        self.send.reset_mock()
        for i, (kind, record, expected) in enumerate(
            [
                ("tv_show", MATCH, "https://image.tmdb.org/t/p/w342/cover.jpg"),
                (
                    "tv_show",
                    show,
                    "https://static.tvmaze.com/uploads/images/medium_portrait/1/4.jpg",
                ),
                (
                    "film",
                    dict(
                        provider="Wikidata",
                        source_id="Q7",
                        title="Wave",
                        commons_file="Wave photo.jpg",
                    ),
                    "https://upload.wikimedia.org/wikipedia/commons/thumb/",
                ),
            ],
            1,
        ):
            self.owner.post(
                "/items",
                json=dict(
                    media_type=kind, title=record["title"], urls=[], rating=None, screen=record
                ),
            ).raise_for_status()
            path = f"/items/{i}/thumbnail"
            self.owner.patch("/settings", json=dict(automatic=False)).raise_for_status()
            self.assertEqual(self.owner.get(path).status_code, 204)
            self.assertEqual(self.send.await_count, i - 1)
            self.owner.patch("/settings", json=dict(automatic=True)).raise_for_status()
            self.send.return_value = jpeg()
            self.assertEqual(self.owner.get(path).content, b"jpeg")
            request = self.send.await_args.args[0]
            self.assertTrue(str(request.url).startswith(expected))
            self.assertNotIn("Authorization", request.headers)
        self.lookup.assert_not_called()

    def test_progress_revision_and_archives(self):
        self.owner.post(
            "/items",
            json=dict(urls=[], media_type="tv_show", title="Signals", rating="like", screen=MATCH),
        ).raise_for_status()
        data = dict(season=1, episode=2, watched=True, edit_version=0)
        self.owner.put("/items/1/episodes", json=data).raise_for_status()
        self.assertEqual(self.owner.put("/items/1/episodes", json=data).status_code, 409)
        self.assertEqual(
            self.owner.put(
                "/items/1/episodes", json=dict(data, edit_version=1, episode=0)
            ).status_code,
            422,
        )
        self.assertTrue(
            self.rpc(
                "tools/call",
                name="edit_media",
                arguments=dict(item_id=1, edit_version=1, changes=dict(screen=None)),
            )["isError"]
        )
        self.call(
            "edit_media",
            item_id=1,
            edit_version=1,
            changes=dict(screen=dict(MATCH, network="Telecast")),
        )
        [item] = self.call("list_items")["items"]
        self.assertEqual(item["screen"]["episodes_watched"], 1)
        self.assertNotIn("watched_episodes", item["screen"])
        for fmt in ("csv", "json"):
            text = self.owner.get("/export/" + fmt).text
            self.owner.post(
                "/import", json=dict(mode="restore", format=fmt, text=text)
            ).raise_for_status()
            [item] = self.db.items()
            self.assertEqual(item["status"], "in_progress")
            self.assertEqual(item["rating"], "like")
            self.assertEqual(item["screen"]["watched_episodes"], [[1, 2]])
            self.assertEqual(item["screen"]["network"], "Telecast")
        self.owner.put(
            f"/items/{item['id']}/episodes",
            json=dict(data, watched=False, edit_version=item["edit_version"]),
        ).raise_for_status()
        self.assertFalse(self.db.items()[0]["screen"]["watched_episodes"])

    def test_invalid_poster_and_namespace(self):
        for bad in [
            dict(MATCH, poster_path="//other.example/x.jpg"),
            dict(MATCH, tmdb_type="movie"),
            dict(MATCH, imdb_id="tt1"),
            dict(MATCH, tvmaze_poster="/uploads/images/medium_portrait/1/2.jpg"),
        ]:
            self.assertEqual(
                self.owner.post(
                    "/items",
                    json=dict(media_type="tv_show", rating=None, title="Show", screen=bad, urls=[]),
                ).status_code,
                422,
            )
        self.send.assert_not_called()
