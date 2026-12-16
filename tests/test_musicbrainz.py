from unittest.mock import patch

import httpx

import metadata
from tests.support import PAGE, LibraryCase
from tests.test_thumbnails import jpeg

ARTIST, GROUP, RELEASE, TRACK, RECORDING, OTHER = [
    f"1a3d4c7e-5d92-4d1d-b353-81245678900{i}" for i in range(6)
]
CREDIT = [{"name": "Jo East", "artist": {"id": ARTIST, "name": "East"}}]
ROW = {
    "id": RECORDING,
    "title": "East",
    "length": 207000,
    "artist-credit": CREDIT,
    "first-release-date": "1998",
}
DISC = {
    "id": RELEASE,
    "title": "Dawn",
    "date": "2020-01",
    "disambiguation": "Remaster",
    "country": "DE",
    "release-group": {"id": GROUP},
    "artist-credit": CREDIT,
    "media": [
        {
            "position": 1,
            "format": "CD",
            "tracks": [
                {"id": TRACK, "title": "East", "number": "A1", "recording": ROW, "length": 206000}
            ],
        }
    ],
}
SONG = dict(
    provider="MusicBrainz",
    entity="recording",
    mbid=RECORDING,
    title="East",
    artists=[dict(name="Jo East", mbid=ARTIST)],
    year=1998,
    length_ms=207000,
)
CUT = dict(
    SONG,
    entity="track",
    mbid=TRACK,
    album="Dawn",
    release_id=RELEASE,
    recording_id=RECORDING,
    disc=1,
    number="A1",
    year=2020,
)
ALBUM = dict(
    provider="MusicBrainz",
    entity="release-group",
    mbid=GROUP,
    title="Dawn",
    artists=SONG["artists"],
)
EDITION = dict(ALBUM, entity="release", mbid=RELEASE, release_group_id=GROUP)
SEARCH = "/music/search"
TRACKS = "/music/tracks"
IMAGE = "/items/1/thumbnail"


def redirect(url):
    return httpx.Response(307, headers={"Location": url})


class MusicTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.send = self.enterContext(patch("httpx.AsyncHTTPTransport.handle_async_request"))
        self.enterContext(patch("provider_http.INTERVAL", 0))

    def add(self, record, unit="track", **extra):
        self.owner.post(
            "/items",
            json=dict(
                urls=[],
                media_type="music",
                title="Local title",
                identity=dict(unit=unit, music=record),
                **extra,
            ),
        ).raise_for_status()

    def test_review_ambiguous_search_and_specific_track_while_paused(self):
        self.owner.patch("/settings", json={"automatic": False}).raise_for_status()
        self.send.side_effect = [
            httpx.Response(
                200,
                json={
                    "recordings": [ROW, dict(ROW, id=OTHER.upper()), {}, dict(ROW, id="../oops")],
                    "count": 11,
                },
            ),
            httpx.Response(200, json={"releases": [DISC]}),
            httpx.Response(200, json=DISC),
            httpx.Response(200, json={"release-groups": [dict(ROW, id=GROUP)]}),
        ]
        query = dict(entity="recording", title='East "live"', artist="Jo")
        result = self.owner.post(SEARCH, json=query).raise_for_status().json()
        self.assertTrue(result["more"])
        self.assertEqual([x["mbid"] for x in result["matches"]], [RECORDING, OTHER])
        self.assertEqual(result, self.owner.post(SEARCH, json=query).json())
        req = self.send.await_args.args[0]
        self.assertEqual(req.url.path, "/ws/2/recording")
        self.assertEqual(req.url.params["query"], r'recording:"East \"live\"" AND artist:"Jo"')
        release = self.owner.post(SEARCH, json=dict(entity="release", title="Dawn")).json()[
            "matches"
        ][0]
        self.assertEqual(
            (release["year"], release["note"], release["release_group_id"]),
            (2020, "Remaster", GROUP),
        )
        result = self.owner.post(TRACKS, json=dict(release_id=release["mbid"])).json()
        [track] = result["matches"]
        self.assertEqual(
            (
                track["mbid"],
                track["recording_id"],
                track["artists"],
                track["number"],
                track["disc"],
            ),
            (TRACK, RECORDING, SONG["artists"], "A1", 1),
        )
        self.assertEqual(self.send.await_args.args[0].url.path, "/ws/2/release/" + RELEASE)
        group = self.owner.post(SEARCH, json=dict(entity="release-group", artist="Jo")).json()[
            "matches"
        ][0]
        self.assertEqual(group["mbid"], GROUP)
        self.assertEqual(self.send.await_count, 4)
        for call in self.send.await_args_list:
            request = call.args[0]
            self.assertEqual(request.url.host, "musicbrainz.org")
            self.assertIn("media-recs", request.headers["User-Agent"])
            self.assertNotIn("authorization", request.headers)
        self.assertFalse(self.db.items())
        self.assertEqual(self.agent.post(SEARCH, json=query).status_code, 404)

    def test_unavailable_and_malformed_provider_leave_manual_entry_available(self):
        for path, query in [
            (SEARCH, dict(entity="artist", title="a")),
            (TRACKS, dict(release_id="../a")),
            (SEARCH, dict(entity="release")),
        ]:
            self.assertEqual(self.owner.post(path, json=query).status_code, 422)
        self.send.assert_not_called()
        self.send.side_effect = [
            httpx.Response(200, json=dict(DISC, id=OTHER)),
            httpx.Response(404),
            httpx.Response(200, json={}),
            TimeoutError(),
            httpx.Response(503),
        ]
        self.assertEqual(self.owner.post(TRACKS, json=dict(release_id=RELEASE)).status_code, 502)
        for i, status in enumerate([200, 502, 502, 429, 429]):
            res = self.owner.post(SEARCH, json=dict(entity="recording", title=str(i)))
            self.assertEqual(res.status_code, status)
            if status == 200:
                self.assertEqual(res.json()["matches"], [])
        self.owner.post(
            "/items",
            json=dict(urls=[], media_type="music", title="Offline", identity=dict(unit="album")),
        ).raise_for_status()
        self.assertEqual(self.send.await_count, 5)
        with (
            patch("metadata.public_connection") as connection,
            self.assertRaises(metadata.Unavailable),
        ):
            metadata.page_metadata("https://musicbrainz.org/recording/" + RECORDING)
        connection.assert_not_called()

    def test_recordings_tracks_groups_releases_and_archives(self):
        for entry, unit in [
            (ALBUM, "album"),
            (EDITION, "release"),
            (SONG, "track"),
            (CUT, "track"),
            (dict(CUT, mbid=OTHER, release_id=OTHER), "track"),
        ]:
            self.add(entry, unit)
        self.assertEqual(len(self.db.items()), 5)
        self.add(SONG)
        self.assertEqual(len(self.db.items()), 5)
        for fmt in ["csv", "json"]:
            self.owner.post(
                "/import",
                json=dict(format=fmt, mode="restore", text=self.owner.get("/export/" + fmt).text),
            ).raise_for_status()
            self.assertEqual(len(self.db.items()), 5)
            row = self.call(
                "lookup", url="https://musicbrainz.org/track/" + TRACK.upper() + "?ref=source"
            )["result"][0]
            self.assertEqual(row["identity"]["music"], CUT)
            self.assertEqual(self.call("get_item", item_id=row["id"])["work_credit"], "Jo East")
        result = (
            self.owner.get(
                "/page",
                params=dict(
                    query="Dawn",
                    channel="Jo East",
                    min_minutes=3,
                    max_minutes=4,
                    date_field="published",
                    since="2020-12-10",
                    until="2020-12-14",
                    sort="Published",
                ),
            )
            .raise_for_status()
            .json()
        )
        self.assertEqual(result["total"], 2)
        for unit, total in [("album", 1), ("release", 1), ("track", 3)]:
            self.assertEqual(
                self.owner.get("/page", params={"music_unit": unit})
                .raise_for_status()
                .json()["total"],
                total,
            )
            self.assertEqual(
                len(self.call("list_items", filters={"music_unit": unit})["items"]), total
            )
        self.send.assert_not_called()

    def test_agent_aliases_validation_edits_refresh_and_feedback(self):
        pick = dict(
            url=PAGE,
            title="Song",
            media_type="music",
            reason="Study",
            identity=dict(unit="track", music=SONG),
        )
        alias = dict(
            pick, url="https://musicbrainz.org/recording/" + RECORDING, identity=dict(unit="track")
        )
        batch = [pick, alias, dict(pick, url=PAGE + "2", identity=dict(unit="track", music=CUT))]
        self.assertEqual(
            [r["status"] for r in self.call("check_media_candidates", items=batch)["result"]],
            ["eligible", "repeated", "eligible"],
        )
        self.assertEqual(
            [r["inserted"] for r in self.call("recommend_media", items=batch)["result"]],
            [True, False, True],
        )
        self.owner.patch("/items/1", json=dict(rating="like")).raise_for_status()
        self.owner.put("/items/1/comment", json={"user_comment": "Keep"}).raise_for_status()
        self.owner.post("/items/1/refresh").raise_for_status()
        with patch("metadata.fetch", return_value=dict(title="Changed page")):
            self.assertTrue(metadata.process_one(self.db))
        item = self.call("get_item", item_id=1)
        identity = item["identity"]
        identity["music"]["note"] = "Live"
        identity["sources"] = [dict(role="other", url=PAGE + "/stream")]
        self.call(
            "edit_media",
            item_id=1,
            changes=dict(identity=identity),
            edit_version=item["edit_version"],
        )
        saved = self.call("get_item", item_id=1)
        self.assertEqual(
            (saved["user_comment"], saved["rating"], saved["identity"]["music"]["note"]),
            ("Keep", "like", "Live"),
        )
        examples = self.call("get_recommendation_context", source_media="music")["examples"]
        self.assertIn(SONG["mbid"], [r["identity"]["music"]["mbid"] for r in examples])
        for bad in (
            dict(unit="album", music=SONG),
            dict(unit="track", music=dict(SONG, mbid="bad")),
            dict(unit="track", music=dict(SONG, release_id=RELEASE)),
            dict(unit="track", music=SONG, musicbrainz="track/" + TRACK),
        ):
            for op in ("recommend_media", "check_media_candidates"):
                self.assertTrue(
                    self.rpc(
                        "tools/call", name=op, arguments=dict(items=[dict(pick, identity=bad)])
                    )["isError"]
                )
        for bad in [
            dict(identity, music=None),
            dict(identity, music=dict(SONG, artists=[dict(name="Other", mbid=OTHER)])),
            dict(identity, music=dict(SONG, mbid=OTHER), musicbrainz="recording/" + OTHER),
        ]:
            self.assertTrue(
                self.rpc(
                    "tools/call",
                    name="edit_media",
                    arguments=dict(
                        item_id=1, edit_version=saved["edit_version"], changes=dict(identity=bad)
                    ),
                )["isError"]
            )
        self.assertEqual(self.call("get_item", item_id=1), saved)
        self.send.assert_not_called()

    def test_musicbrainz_url_supplies_id_without_scraping(self):
        url = "https://musicbrainz.org/recording/" + RECORDING
        self.owner.post("/items", json=dict(urls=[url])).raise_for_status()
        [saved] = self.db.items()
        self.assertEqual(
            (saved["media_type"], saved["identity"]["musicbrainz"], saved["metadata_status"]),
            ("music", "recording/" + RECORDING, "manual"),
        )
        self.assertFalse(metadata.process_one(self.db))
        self.assertEqual(
            self.owner.post(
                "/items",
                json=dict(urls=[url], media_type="music", identity=dict(unit="track", music=CUT)),
            ).status_code,
            400,
        )
        self.send.assert_not_called()

    def test_cover_archive_release_redirect_cache_and_pause(self):
        self.add(CUT)
        path = f"mbid-{RELEASE}/mbid-{RELEASE}-12345-250.jpg"
        self.send.side_effect = [
            redirect("http://archive.org/download/" + path),
            redirect("https://ia800105.us.archive.org/1/items/" + path),
            jpeg(),
        ]
        for _ in range(2):
            self.assertEqual(self.owner.get(IMAGE).content, b"jpeg")
        urls = [str(c.args[0].url) for c in self.send.await_args_list]
        self.assertEqual(
            urls,
            [
                "https://coverartarchive.org/release/" + RELEASE + "/front-250",
                "https://archive.org/download/" + path,
                "https://ia800105.us.archive.org/1/items/" + path,
            ],
        )
        self.owner.patch("/settings", json=dict(automatic=False)).raise_for_status()
        self.assertEqual(self.owner.get(IMAGE).status_code, 204)
        self.assertEqual(self.send.await_count, 3)

    def test_missing_art_and_unrelated_redirects(self):
        self.add(ALBUM, "album")
        self.add(EDITION, "release")
        self.add(SONG)
        self.send.side_effect = [httpx.Response(404), redirect("https://example.org/image.jpg")]
        for i in [1, 2, 3]:
            self.assertEqual(self.owner.get(f"/items/{i}/thumbnail").status_code, 204)
        self.assertEqual(self.send.await_count, 2)
        self.assertEqual(
            self.send.await_args_list[0].args[0].url.path, "/release-group/" + GROUP + "/front-250"
        )
