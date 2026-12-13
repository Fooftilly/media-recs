import json

from tests.support import PAGE, VIDEO, LibraryCase


class DiscoveryTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.owner.post(
            "/items",
            json={
                "urls": [
                    VIDEO,
                    "https://youtu.be/12345678901",
                    "https://youtu.be/98765432101",
                    PAGE,
                ],
                "rating": "like",
                "tags": ["Lab"],
            },
        ).raise_for_status()
        with self.db.connect() as db:
            for index, seconds, lang, status in [
                (1, 601, "EN_gb", "was_live"),
                (2, 600, "en", "is_live"),
            ]:
                db.execute(
                    "UPDATE items SET metadata=?,title='Routing' WHERE id=?",
                    (
                        json.dumps(
                            {
                                "duration_seconds": seconds,
                                "language": lang,
                                "live_status": status,
                                "published": "2025-03-05",
                            }
                        ),
                        index,
                    ),
                )
            db.execute("UPDATE items SET transcript='BGP on 100% of sites' WHERE id=1")

    def matches(self, expected, **filters):
        page = self.owner.get("/page", params=filters)
        page.raise_for_status()
        self.assertEqual({r["id"] for r in page.json()["items"]}, expected)
        self.assertEqual(
            {r["id"] for r in self.call("sample_preferences", filters=filters)["result"]}, expected
        )

    def test_durations_languages_dates_and_corrections(self):
        self.matches({2}, min_minutes=10, max_minutes=10)
        self.matches({1, 2}, language="en", min_minutes=10)
        self.matches(
            {1},
            language="en-GB",
            live_status="was_live",
            since="2025-03-05",
            until="2025-03-05",
            date_field="published",
        )
        self.matches(set(), language="%")
        self.owner.put(
            "/items/1/details",
            json={
                "title": "Routing",
                "corrections": {"duration_seconds": 300, "language": "sr-Latn"},
                "edit_version": self.db.items(item_id=1)[0]["edit_version"],
            },
        ).raise_for_status()
        self.matches({1}, language="sr", max_minutes=5)
        self.matches({2}, language="en")
        self.matches(set(), since="2026-01-01", until="2025-01-01")
        for params in [
            {"min_minutes": 0},
            {"max_minutes": 1441},
            {"min_minutes": 30, "max_minutes": 1},
            {"live_status": "bad"},
        ]:
            self.assertEqual(self.owner.get("/page", params=params).status_code, 422)

    def test_transcript_only_search_and_combination_with_literal_owner_query(self):
        self.matches({1}, transcript_text="bgp ON 100%", tag="lab")
        self.matches({2, 3}, captions="missing")
        self.matches({1}, captions="saved")
        self.matches(set(), transcript_text="Routing")
        rows = self.owner.get(
            "/library",
            params={
                "transcript_text": "100%",
                "query": "Routing",
                "language": "en",
                "max_minutes": 20,
            },
        ).json()["items"]
        self.assertEqual(len(rows), 1)
        self.assertNotIn("transcript", rows[0])
        result = self.call(
            "search_library",
            query="routing",
            filters={"live_status": "was_live", "captions": "saved"},
        )["result"]
        self.assertEqual([r["id"] for r in result], [1])
        self.assertNotIn("live_status", result[0]["metadata"])
        self.assertEqual(self.call("get_item", item_id=1)["metadata"]["live_status"], "was_live")

    def test_blank_transcript_filters_do_not_exclude_articles(self):
        for phrase in ("", "   ", "\t\n "):
            self.matches({1, 2, 3, 4}, transcript_text=phrase)
            self.matches({4}, kind="page", transcript_text=phrase)
        self.matches({1}, transcript_text="  BGP\n")

    def test_blank_archived_and_stored_transcripts_are_missing(self):
        archive = self.owner.get("/export/json").json()
        archive["items"][1]["transcript"] = ""
        archive["items"][2]["transcript"] = " \t\n\u2003"
        self.owner.post(
            "/import", json={"format": "json", "mode": "restore", "text": json.dumps(archive)}
        ).raise_for_status()
        items = self.owner.get("/library?sort=Oldest").json()["items"]
        saved, empty, blank, _ = [item["id"] for item in items]
        self.assertEqual(
            [bool(item["has_transcript"]) for item in items], [True, False, False, False]
        )
        self.assertTrue(
            all(
                item["transcript"] is None
                for item in self.owner.get("/export/json").json()["items"][1:]
            )
        )
        self.matches({saved}, captions="saved")
        self.matches({empty, blank}, captions="missing")
        with self.db.connect() as db:
            db.execute("UPDATE items SET transcript=? WHERE id=?", ("\t \n", blank))
            db.execute("UPDATE items SET transcript='' WHERE id=?", (empty,))
        self.matches({saved}, captions="saved")
        self.matches({empty, blank}, captions="missing")
        for item in self.call("sample_preferences", filters={"kind": "video"})["result"]:
            self.assertEqual(bool(item["has_transcript"]), item["id"] == saved)
        for key in (empty, blank):
            self.assertIsNone(self.owner.get(f"/items/{key}/transcript").json()["text"])
            self.assertIsNone(self.call("get_item", item_id=key)["transcript"])

    def test_duration_filter_uses_effective_duration_for_all_link_kinds(self):
        for i, medium in enumerate(("video", "film")):
            ids = []
            for urls in (
                [f"https://youtu.be/duration00{i}"],
                [f"https://example.org/{medium}"],
                [],
            ):
                added = self.owner.post(
                    "/items",
                    json={"urls": urls, "title": medium, "media_type": medium, "rating": "like"},
                )
                added.raise_for_status()
                item_id = added.json()[0]["id"]
                ids.append(item_id)
                self.owner.put(
                    f"/items/{item_id}/details",
                    json={
                        "title": medium,
                        "media_type": medium,
                        "corrections": {"duration_seconds": 720},
                    },
                ).raise_for_status()
            filters = dict(media_type=medium, min_minutes=12, max_minutes=12)
            self.matches(set(ids), **filters)
            self.matches({ids[0]}, **filters, captions="missing")
            self.matches({ids[1]}, **filters, kind="page")
            self.matches({ids[2]}, **filters, kind="work")
            self.matches(set(), media_type=medium, min_minutes=13)
        self.matches(set(), kind="page", max_minutes=11)
