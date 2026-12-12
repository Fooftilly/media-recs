from tests.support import PAGE, PICK, VIDEO, WATCH, LibraryCase


class CandidateTests(LibraryCase):
    def test_preview_matches_save_and_is_read_only(self):
        self.owner.post("/rules", json={"kind": "topic", "value": "Politics"}).raise_for_status()
        videos = [
            dict(PICK, topics=["Politics"]),
            dict(PICK, topics=["Routing"]),
            dict(PICK, url=WATCH),
            dict(PICK, url="https://youtu.be/12345678901", title="Politics now"),
        ]
        rows = self.call("check_candidates", videos=videos)["result"]
        self.assertEqual(
            [r["status"] for r in rows], ["blocked", "eligible", "repeated", "blocked"]
        )
        self.assertEqual(self.db.items(), [])
        self.assertEqual(self.call("list_tags")["result"], [])
        saved = self.call("recommend_videos", videos=videos)["result"]
        self.assertEqual([r["inserted"] for r in saved], [False, True, False, False])
        self.assertEqual(rows[0]["blocked"], saved[0]["blocked"])
        known = self.call("check_candidates", videos=[PICK])["result"][0]
        self.assertEqual((known["status"], known["existing_id"]), ("known", 1))
        self.assertEqual(len(self.db.items()), 1)

    def test_preview_can_be_invalidated_and_honors_group_and_channel(self):
        group = self.call("create_group", name="Politics")
        for kind, value in [("topic", "Politics"), ("channel", "Skip")]:
            self.owner.post("/rules", json={"kind": kind, "value": value}).raise_for_status()
        pick = dict(PICK, channel="Lab", channel_id="UC" + "a" * 22)
        self.assertEqual(
            self.call("check_candidates", videos=[pick], group_id=group["id"])["result"][0][
                "blocked"
            ],
            "Excluded topic",
        )
        rows = self.call("check_candidates", videos=[PICK, dict(pick, channel="Skip"), pick])[
            "result"
        ]
        self.assertEqual([r["status"] for r in rows], ["blocked", "blocked", "eligible"])
        self.owner.post("/rules", json={"kind": "video", "value": VIDEO}).raise_for_status()
        self.assertEqual(
            self.call("recommend_videos", videos=[pick])["result"][0]["blocked"], "Excluded video"
        )
        for args in [
            {"videos": []},
            {"videos": [pick] * 26},
            {"videos": [dict(pick, url=PAGE)]},
            {"videos": [pick], "group_id": 999},
        ]:
            self.assertTrue(
                self.rpc("tools/call", name="check_candidates", arguments=args)["isError"]
            )
        self.assertEqual(self.db.items(), [])

    def test_reuse_tags_with_counts_prefix_and_pagination(self):
        self.owner.post(
            "/items",
            json={"urls": [PAGE, VIDEO], "rating": "neutral", "tags": ["Café   Labs", "100%"]},
        ).raise_for_status()
        self.call("add_tags", item_id=1, tags=["Cafe\u0301 Labs", "Cable"])
        self.assertEqual(
            self.call("list_tags", prefix="CA", limit=1)["result"],
            [{"name": "Café Labs", "uses": 2}],
        )
        self.assertEqual(
            self.call("list_tags", prefix="ca", offset=1)["result"], [{"name": "Cable", "uses": 1}]
        )
        self.assertEqual(self.call("list_tags", prefix="%")["result"], [])
