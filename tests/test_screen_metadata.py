import json
from unittest.mock import patch

import httpx

import metadata
import screen_metadata
from tests.support import VIDEO, LibraryCase


def claim(**value):
    return [{"mainsnak": {"datavalue": {"value": value}}}]


class ScreenTests(LibraryCase):
    def search(self, kind, title):
        return self.owner.post("/screen/search", json=dict(media_type=kind, title=title))

    def test_preview_then_save_and_restore_progress(self):
        show = dict(
            id=22,
            name="Signals",
            summary="<b>Lost</b> &amp; found",
            webChannel=dict(name="Telecast"),
            premiered="2020-08-01",
            averageRuntime=52,
            status="Running",
            genres=["Drama"],
            language="English",
        )
        with patch("screen_metadata.read", return_value=[dict(show=show)]) as read:
            [record] = self.search("tv_show", "Signals").json()
            self.assertEqual(read.call_args.args[1], screen_metadata.TVMAZE)
            self.assertEqual(read.call_args.kwargs, dict(q="Signals"))
        self.assertEqual(record["overview"], "Lost & found")
        self.assertEqual(record["network"], "Telecast")
        self.assertEqual(record["year"], 2020)
        self.assertFalse(self.db.items())
        data = dict(urls=[], title="Signals", media_type="tv_show", rating=None, screen=record)
        self.owner.post("/items", json=data).raise_for_status()
        self.owner.post(
            "/items", json=dict(data, media_type="book", screen=None)
        ).raise_for_status()
        [item] = self.owner.get("/page?media_type=tv_show").json()["items"]
        self.owner.post(
            "/bulk",
            json=dict(
                action="status", value="in_progress", ids=[1], versions={"1": item["edit_version"]}
            ),
        ).raise_for_status()
        page = self.owner.get(
            "/library?media_type=tv_show&status=in_progress&query=Telecast&min_minutes=50&language=English"
        ).json()
        self.assertEqual(page["total"], 1)
        self.assertEqual(self.owner.get("/page?language=en").json()["total"], 1)
        self.assertEqual(self.owner.get("/page?language=en-GB").json()["total"], 0)
        self.assertEqual(page["counts"]["all"], 1)
        self.assertEqual(page["stats"]["in_progress"], 1)
        self.assertEqual(
            self.call("list_items", filters={"status": "in_progress"})["items"][0]["screen"][
                "network"
            ],
            "Telecast",
        )
        for fmt in ("json", "csv"):
            text = self.owner.get("/export/" + fmt).text
            self.owner.post(
                "/import", json=dict(mode="restore", format=fmt, text=text)
            ).raise_for_status()
            [restored] = self.owner.get("/page?status=in_progress").json()["items"]
            self.assertEqual(restored["screen"], record)
            self.assertIsNone(restored["rating"])

    def test_film_credits_separate_from_link_and_clear_on_reclassification(self):
        hit = dict(id="Q10", label="The Grid", description="2002 film")
        claims = dict(
            P31=claim(id="Q11424"),
            P57=claim(id="Q11"),
            P364=claim(id="Q12") + claim(id="Q13") + claim(id="Q14"),
            P577=claim(time="+2002-01-01T00:00:00Z", precision=11),
            P2047=claim(unit="http://www.wikidata.org/entity/Q7727", amount="+107"),
        )
        with patch(
            "screen_metadata.read",
            side_effect=[
                {"search": [hit, dict(id="Q12", label="Book", description="a novel")]},
                {"entities": {"Q10": {"claims": claims}}},
                {"entities": {"Q11": {"labels": {"en": {"value": "Jo North"}}}}},
                {
                    "entities": {
                        qid: {"labels": {"en": {"value": label}}}
                        for qid, label in [
                            ("Q12", "French"),
                            ("Q13", "English"),
                            ("Q14", "Serbian language"),
                        ]
                    }
                },
            ],
        ) as read:
            [record] = self.search("film", "The Grid").json()
            self.assertEqual(read.call_args_list[1].kwargs["ids"], "Q10")
            self.assertEqual(read.call_args_list[2].kwargs["ids"], "Q11")
            self.assertEqual(read.call_args_list[2].kwargs["props"], "labels")
            self.assertEqual(read.call_args_list[3].kwargs["ids"], "Q12|Q13|Q14")
        self.assertEqual(
            (record["director"], record["year"], record["runtime_minutes"]), ("Jo North", 2002, 107)
        )
        self.owner.post(
            "/items",
            json=dict(
                urls=[VIDEO], title="My title", media_type="film", rating=None, screen=record
            ),
        ).raise_for_status()
        self.owner.post("/items/1/refresh").raise_for_status()
        with patch("metadata.fetch", return_value={"title": "Trailer", "duration_seconds": 60}):
            self.assertTrue(metadata.process_one(self.db))
        [item] = self.owner.get("/page?min_minutes=100").json()["items"]
        self.assertEqual(item["screen"], record)
        self.assertEqual(item["metadata"]["title"], "Trailer")
        self.assertEqual(item["title"], "My title")
        for language in ("fr", "EN", "sr"):
            self.assertEqual(self.owner.get("/page?language=" + language).json()["total"], 1)
            self.assertEqual(
                len(self.call("list_items", filters={"language": language})["items"]), 1
            )
        self.assertEqual(self.owner.get("/page?language=it").json()["total"], 0)
        payload = dict(title="Changed", corrections={}, edit_version=item["edit_version"])
        self.owner.put("/items/1/details", json=payload).raise_for_status()
        [item] = self.db.items()
        self.assertEqual(item["screen"], record)
        self.assertEqual(
            self.owner.put("/items/1/details", json=dict(payload, screen=None)).status_code, 409
        )
        self.owner.put(
            "/items/1/details",
            json=dict(payload, media_type="video", edit_version=item["edit_version"]),
        ).raise_for_status()
        self.assertIsNone(self.db.items()[0]["screen"])
        self.assertEqual(self.owner.get("/page?query=North").json()["total"], 0)

    def test_invalid_inputs_and_provider_outage_leave_library_unchanged(self):
        with patch("screen_metadata.read", side_effect=httpx.ReadTimeout("Timeout")) as read:
            self.assertEqual(self.search("book", "Example").status_code, 422)
            self.assertEqual(self.search("film", "  ").status_code, 422)
            read.assert_not_called()
            self.assertEqual(self.search("documentary", "Example").status_code, 502)
        data = dict(urls=[], title="Example", media_type="film", rating=None)
        for provider, source in [("TVmaze", "1"), ("Wikidata", "https://example.org/")]:
            response = self.owner.post(
                "/items",
                json=dict(data, screen=dict(provider=provider, source_id=source, title="Example")),
            )
            self.assertEqual(response.status_code, 422)
        self.assertFalse(self.db.items())

    def test_director_credit_controls_reports_and_exclusions_before_path_ranking(self):
        match = dict(provider="Wikidata", source_id="Q10", title="Grid", director="Jo North")

        def add(index, **fields):
            body = dict(
                urls=[],
                title=f"Grid basics {index}",
                media_type="film",
                rating="like",
                screen=match,
            )
            self.owner.post("/items", json=body | fields).raise_for_status()

        add(0, creator="Owner credit")
        for i in range(1, 6):
            add(i)
        add(6, urls=["https://example.org/grid"], media_type="documentary")
        self.owner.put(
            "/items/7/details",
            json=dict(
                title="Grid basics 6",
                corrections={"author": "Web writer", "channel": "Web publisher"},
            ),
        ).raise_for_status()
        self.owner.post("/rules", json=dict(kind="channel", value="Jo North")).raise_for_status()
        with self.subTest("cards"):
            items = self.owner.get("/page").json()["items"]
            self.assertEqual([row["excluded"] for row in items], ["Excluded channel"] * 6 + [None])
            self.assertEqual(items[0]["creator"], "")
        with self.subTest("profiles"):
            profile = self.call("get_channel_profile", creator="Jo North")
            self.assertEqual(profile.get("media_types"), {"film": 5, "documentary": 1})
            self.assertEqual(self.owner.get("/page?creator=name:jo%20north").json()["total"], 6)
            self.assertEqual(
                len(self.call("list_items", filters={"channel": "Jo North"})["items"]), 6
            )
            self.assertEqual(
                self.call("get_taste_analysis")["patterns"]["creators"][0]["creator"],
                "name:jo north",
            )
        with self.subTest("path"):
            self.assertEqual([row["id"] for row in self.owner.get("/path?topic=grid").json()], [1])
        self.owner.put(
            "/items/7/details",
            json=dict(title="Grid basics 6", creator="Owner credit", corrections={}),
        ).raise_for_status()
        self.assertEqual(self.owner.get("/page?channel=Owner").json()["total"], 2)
        self.assertIsNone(self.db.items(item_id=7)[0]["excluded"])

    def test_film_director_is_not_the_youtube_channel(self):
        channel_id = "UC" + "A" * 22
        match = dict(provider="Wikidata", source_id="Q10", title="Grid", director="Jo North")
        pick = dict(
            url=VIDEO,
            title="Grid",
            media_type="film",
            reason="Power networks",
            channel="Trailer studio",
            channel_id=channel_id,
        )
        self.assertTrue(self.call("recommend_media", items=[pick])["result"][0]["inserted"])
        self.owner.put(
            "/items/1/details",
            json=dict(title="Grid", media_type="film", screen=match, corrections={}),
        ).raise_for_status()
        [recent] = self.call("get_recommendation_context")["recent_picks"]
        self.assertEqual((recent["creator"], recent["channel"]), ("Jo North", "Trailer studio"))
        self.owner.put("/discovery?revision=0", json={"channel_days": 1}).raise_for_status()
        other = dict(
            url="https://example.org/second",
            title="Another film",
            creator="Jo North",
            media_type="film",
            reason="Power networks",
        )
        self.assertEqual(
            self.call("check_media_candidates", items=[other])["result"][0]["blocked"],
            "Channel cooldown",
        )
        self.assertEqual(
            self.call("get_channel_profile", creator="Trailer studio")["creator"],
            "id:" + channel_id,
        )
        self.assertEqual(self.owner.get("/page?channel=Jo").json()["total"], 0)
        self.owner.post("/rules", json=dict(kind="channel", value="Jo North")).raise_for_status()
        self.assertEqual(self.db.items()[0]["excluded"], "Excluded channel")
        self.assertEqual(self.owner.get("/page?blocked=true").json()["total"], 0)
        self.assertEqual(self.owner.get("/path?topic=grid").json(), [])

    def test_matched_work_identity_survives_edit_and_archive(self):
        first = dict(
            provider="Wikidata", source_id="Q101", title="Grid Film", director="Jo East", year=1995
        )
        second = dict(first, source_id="Q102", director="Jo West", year=2022)
        work = dict(urls=[], media_type="film", title=first["title"], rating="like")
        for screen, rating in [(first, "like"), (second, "dislike")]:
            response = self.owner.post("/items", json=dict(work, screen=screen, rating=rating))
            response.raise_for_status()
            self.assertTrue(response.json()[0]["inserted"])
        self.assertEqual([row["rating"] for row in self.db.items()], ["dislike", "like"])
        candidate = dict(
            url="https://example.org/grid-film",
            title="grid film",
            media_type="film",
            creator="Jo East",
            release_year=1995,
            reason="Power networks",
        )

        def known():
            return self.call("check_media_candidates", items=[candidate])["result"][0]["status"]

        self.assertEqual(known(), "known")
        self.assertFalse(self.call("recommend_media", items=[candidate])["result"][0]["inserted"])
        self.owner.put(
            "/items/1/details", json=dict(title="Revised title", corrections={})
        ).raise_for_status()
        self.assertEqual(known(), "eligible")
        candidate["title"] = "Revised title"
        self.assertEqual(known(), "known")
        for fmt in ("json", "csv"):
            text = self.owner.get("/export/" + fmt).text
            self.owner.post(
                "/import", json=dict(mode="restore", format=fmt, text=text)
            ).raise_for_status()
            self.assertEqual(known(), "known")
            restored = next(row for row in self.db.items() if row["title"] == candidate["title"])
            self.assertEqual(
                (restored["creator"], restored["release_year"], restored["rating"]),
                ("", None, "like"),
            )
        self.owner.put(
            f"/items/{restored['id']}/details",
            json=dict(title=candidate["title"], screen=None, corrections={}),
        ).raise_for_status()
        self.assertEqual(known(), "eligible")

    def test_provider_conflict_cannot_rerate_a_saved_work_or_link(self):
        first = dict(provider="TVmaze", source_id="11", title="Grid Series", year=2018)
        for urls in ([], [VIDEO]):
            work = dict(
                urls=urls, media_type="tv_show", title=first["title"], rating="like", screen=first
            )
            self.owner.post("/items", json=work).raise_for_status()
            other = dict(work, rating="dislike", screen=dict(first, source_id="12"))
            response = self.owner.post("/items", json=other)
            self.assertEqual(response.status_code, 400)
            self.assertIn("match", response.json()["detail"])
            archive = self.owner.get("/export/json").json()
            archive["items"][0]["screen"]["source_id"] = "12"
            response = self.owner.post(
                "/import", json=dict(mode="merge", format="json", text=json.dumps(archive))
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn("match", response.json()["detail"])
            for row in self.db.items():
                self.assertEqual((row["screen"]["source_id"], row["rating"]), ("11", "like"))

    def test_wikidata_language_codes_survive_matching_and_restore(self):
        title = "In the Name of the Law"
        self.owner.post(
            "/items", json=dict(urls=[VIDEO], title=title, media_type="film", rating=None)
        ).raise_for_status()
        self.owner.post("/items/1/refresh").raise_for_status()
        with patch("metadata.fetch", return_value={"language": "el", "title": "Trailer"}):
            self.assertTrue(metadata.process_one(self.db))

        def matches(code, expected):
            page = self.owner.get("/page", params={"language": code}).json()
            self.assertEqual(page["total"], expected, code)
            picks = self.call("list_items", filters={"language": code})["items"]
            self.assertEqual(len(picks), expected, code)

        matches("el", 1)

        def code(value, rank="normal"):
            return dict(rank=rank, mainsnak=dict(datavalue=dict(value=value)))

        def lookup(languages):
            hit = dict(id="Q12877079", label=title, description="1970 film")
            claims = dict(P31=claim(id="Q11424"), P364=[claim(id=key)[0] for key in languages])
            with patch(
                "screen_metadata.read",
                side_effect=[
                    {"search": [hit]},
                    {"entities": {hit["id"]: {"claims": claims}}},
                    {"entities": languages},
                ],
            ) as read:
                [match] = self.search("film", title).json()
                self.assertEqual(read.call_args.kwargs["ids"], "|".join(languages))
                self.assertEqual(
                    set(read.call_args.kwargs["props"].split("|")), {"labels", "claims"}
                )
                return match

        def attach(record):
            self.owner.put(
                "/items/1/details",
                json=dict(title=title, media_type="film", screen=record, corrections={}),
            ).raise_for_status()

        greek = dict(
            labels={"en": {"value": "Modern Greek"}},
            claims={"P218": [code("xx", "deprecated"), code("el")], "P220": [code("ell")]},
        )
        match = lookup({"Q36510": greek})
        attach(match)
        matches("el", 1)
        self.assertEqual(match["language"], "Modern Greek")
        self.assertEqual(match["language_codes"], ["el"])
        matches("grc", 0)
        matches("el-GR", 0)
        matches("xx", 0)

        attach(dict(match, language="Modern Greek, English", language_codes=[]))
        matches("el", 1)
        matches("en", 1)
        attach(dict(match, language="Ancient Greek", language_codes=["grc"]))
        matches("el", 0)
        matches("grc", 1)

        # A label outside the display-name dictionary still has a usable ISO code.
        other = dict(
            labels={"en": {"value": "Unlisted local name"}}, claims={"P220": [code("ABC")]}
        )
        attach(lookup({"Q123": other}))
        matches("abc", 1)
        matches("el", 0)

        english = dict(labels={"en": {"value": "English"}}, claims={"P218": [code("en")]})
        multi = lookup({"Q36510": greek, "Q1860": english})
        self.assertEqual(multi["language"], "Modern Greek, English")
        self.assertEqual(multi["language_codes"], ["el", "en"])
        attach(multi)
        text = self.owner.get("/export/json").text
        self.owner.post(
            "/import", json=dict(mode="restore", format="json", text=text)
        ).raise_for_status()
        matches("EL", 1)
        matches("en", 1)
        [restored] = self.owner.get("/page?query=Modern%20Greek").json()["items"]
        self.assertEqual(restored["screen"], multi)
