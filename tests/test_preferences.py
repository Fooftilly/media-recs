import json

from tests.support import PAGE, PICK, VIDEO, WATCH, LibraryCase


class PreferencesTests(LibraryCase):
    def test_rule_identity_across_updates_and_restore(self):
        channel_id = "UC" + "A" * 22
        for kind, value, preference in [
            ("channel", "École Réseau", "exclude"),
            ("channel", "école réseau", "prefer"),
            ("channel", channel_id, "exclude"),
            ("topic", "CAFÉ   Science", "exclude"),
            ("topic", "cafe\u0301 science", "exclude"),
            ("video", "abcdefghijK", "exclude"),
        ]:
            self.owner.post(
                "/rules", json={"kind": kind, "value": value, "preference": preference}
            ).raise_for_status()
        archive = self.owner.get("/export/json").json()
        self.assertEqual(len(archive["rules"]), 4)
        archive["rules"].insert(
            0, {"kind": "channel", "value": "ÉCOLE RÉSEAU", "preference": "exclude"}
        )
        self.owner.post(
            "/import", json={"mode": "restore", "format": "json", "text": json.dumps(archive)}
        ).raise_for_status()
        self.assertEqual(len(self.call("preferences")["result"]), 4)
        pick = dict(PICK, channel="École Réseau", channel_id=channel_id[:-1] + "a")
        blocked = dict(pick, channel_id=channel_id)
        self.assertIn("blocked", self.call("recommend_videos", videos=[blocked])["result"][0])
        self.assertTrue(self.call("recommend_videos", videos=[pick])["result"][0]["inserted"])
        self.assertFalse(self.db.items()[0]["excluded"])

    def test_balanced_sample(self):
        for rating, urls in [
            ("like", [VIDEO, WATCH, PAGE]),
            ("neutral", [PAGE + "2"]),
            ("dislike", [PAGE + "3"]),
        ]:
            self.owner.post("/items", json={"urls": urls, "rating": rating}).raise_for_status()
        self.assertEqual(len(self.db.items()), 4)
        rows = self.call("sample_preferences", limit=3)["result"]
        self.assertEqual({r["rating"] for r in rows}, {"like", "neutral", "dislike"})

    def test_search_sampling_and_corrected_metadata(self):
        group = self.call("create_group", name="Tech")
        self.owner.post(
            "/items",
            json={
                "urls": [VIDEO, PAGE],
                "rating": "like",
                "group_id": group["id"],
                "tags": ["routers"],
            },
        ).raise_for_status()
        self.owner.put(
            "/items/1/comment", json={"user_comment": "hands-on switching"}
        ).raise_for_status()
        self.owner.put(
            "/items/1/details",
            json={
                "title": "Lab",
                "corrections": {
                    "channel": "Example",
                    "description": "routing concepts",
                    "published": "2026-02-03",
                },
            },
        ).raise_for_status()
        self.owner.post(
            "/bulk", json={"action": "status", "value": "watched", "ids": [1]}
        ).raise_for_status()
        filters = {
            "rating": "like",
            "kind": "video",
            "channel": "example",
            "tag": "Routers",
            "group_id": 1,
            "since": "2026-02-03",
            "until": "2026-02-03",
            "date_field": "published",
            "status": "watched",
        }
        for query in ["lab", "switch", "routing", "example", "routers"]:
            (row,) = self.call("search_library", query=query, filters=filters)["result"]
            self.assertEqual(row["id"], 1)
        (row,) = self.call("sample_preferences", filters=filters)["result"]
        self.assertNotIn("description", row["metadata"])
        self.assertEqual(
            self.call("get_item", item_id=1)["metadata"]["description"], "routing concepts"
        )
        self.assertFalse(
            self.call("sample_preferences", filters=dict(filters, since="2026-03-01"))["result"]
        )
        self.owner.put("/items/1/comment", json={"user_comment": "revised"}).raise_for_status()
        self.assertFalse(self.call("search_library", query="switch")["result"])
        self.owner.delete("/items/1").raise_for_status()
        self.assertFalse(self.call("search_library", query="revised")["result"])

    def test_normalized_topic_exclusions(self):
        self.owner.post(
            "/rules", json={"kind": "topic", "value": "Café science"}
        ).raise_for_status()
        for fields in [
            {"topics": ["Cafe\u0301   science"]},
            {"title": "CAFÉ   SCIENCE lab"},
            {"reason": "More Cafe\u0301\tscience"},
        ]:
            with self.subTest(fields=fields):
                result = self.call("recommend_videos", videos=[dict(PICK, **fields)])["result"][0]
                self.assertEqual(result.get("blocked"), "Excluded topic")
        self.assertEqual(self.db.items(), [])

    def test_exact_channel_id_and_decomposed_search(self):
        first = "UC" + "A" * 22
        second = "UCa" + "A" * 21
        for video, channel in [(VIDEO, first), (VIDEO[:-1] + "L", second)]:
            self.call(
                "recommend_videos",
                videos=[
                    dict(PICK, url=video, channel="École", channel_id=channel, title="naïve_lab")
                ],
            )
        result = self.call("search_library", query="nai\u0308ve_lab", filters={"channel": first})[
            "result"
        ]
        self.assertEqual([r["id"] for r in result], [1])
        self.assertEqual(
            len(self.call("search_library", query="lab", filters={"channel": "éCOLE"})["result"]), 2
        )
