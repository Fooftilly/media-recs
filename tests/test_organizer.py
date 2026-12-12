from tests.support import PAGE, PICK, LibraryCase


class OrganizerTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.call("recommend_videos", videos=[dict(PICK, channel="Lab", topics=["Art", "Demo"])])
        self.owner.post(
            "/items", json={"urls": [PAGE], "rating": "like", "title": "Example", "tags": ["Art"]}
        ).raise_for_status()
        self.owner.post("/groups", json={"name": "Art"}).raise_for_status()
        self.owner.post("/groups/1/1").raise_for_status()

    def revert(self):
        change = self.owner.get("/recycle").json()[0]
        return self.owner.post("/recycle/" + str(change["id"]))

    def test_cursor_health_and_context(self):
        page = self.call("list_items", limit=1)
        self.assertEqual(page["items"][0]["id"], 2)
        self.owner.post(
            "/items", json={"urls": ["https://example.org/new"], "rating": "neutral"}
        ).raise_for_status()
        self.assertEqual(
            [i["id"] for i in self.call("list_items", before=page["next_before"])["items"]], [1]
        )
        self.assertEqual(self.call("get_library_summary")["ungrouped"], 2)
        self.assertEqual(self.call("get_library_health")["duplicates"], 2)
        self.assertEqual(self.call("get_channel_profile", creator="Lab")["history"][0]["id"], 1)
        self.assertEqual(
            self.call("suggest_organization")["proposals"][-1]["groups"][0]["name"], "Art"
        )
        with self.db.connect() as db:
            db.execute("UPDATE items SET transcript=? WHERE id=1", ("t" * 200 + "End",))
        self.assertIn(
            "End", self.call("get_transcript_excerpt", item_id=1, query="end", length=100)["text"]
        )
        self.assertEqual(
            self.call("list_items", filters={"tags_all": "art,demo"})["items"][0]["id"], 1
        )
        self.assertEqual(self.owner.get("/page?tags_any=art,lab&tags_none=demo").json()["total"], 1)

    def test_undo_and_queue(self):
        for i in (1, 2):
            self.owner.post(f"/later/{i}", json={"action": "add"}).raise_for_status()
        self.owner.post("/later/2", json={"action": "before", "target": 1}).raise_for_status()
        self.assertEqual(
            [r["id"] for r in self.owner.get("/page?later=true").json()["items"]], [2, 1]
        )
        self.owner.delete("/items/1").raise_for_status()
        self.assertFalse(self.call("list_recommendation_sessions")["sessions"])
        self.revert().raise_for_status()
        self.assertEqual(self.call("list_recommendation_sessions")["sessions"][0]["picks"], 1)
        self.assertEqual(self.owner.get("/page?later=true").json()["total"], 2)
        self.owner.delete("/groups/1").raise_for_status()
        self.revert().raise_for_status()
        self.assertEqual(self.db.items(item_id=1)[0]["groups"], [1])
        self.owner.post(
            "/bulk", json={"action": "rate", "value": "neutral", "ids": [1, 2]}
        ).raise_for_status()
        self.revert().raise_for_status()
        self.assertEqual([r["rating"] for r in self.db.items()], ["like", None])
        self.owner.delete("/tags?tag=Art").raise_for_status()
        self.revert().raise_for_status()
        self.assertEqual(self.owner.get("/page?tag=art").json()["total"], 2)

    def test_stale_undo_and_view(self):
        for value in ("like", "neutral"):
            self.owner.patch("/items/1", json={"rating": value}).raise_for_status()
        change = self.owner.get("/recycle").json()[1]
        self.assertEqual(change["action"], "rate")
        self.assertEqual(self.owner.post(f"/recycle/{change['id']}").status_code, 400)
        spec = {"group_id": "ungrouped", "tags_any": "Art,Lab"}
        self.owner.post(
            "/views", json={"name": "My view", "kind": "smart", "spec": spec}
        ).raise_for_status()
        self.assertEqual(self.owner.get("/views/1").json(), spec)
        self.assertEqual(self.agent.get("/recycle").status_code, 404)

    def test_exact_channel_id_and_refresh_history(self):
        with self.db.connect() as db:
            db.execute(
                "UPDATE items SET channel_id_hint='UCabc',metadata_status='failed',failure='offline',next_refresh=83 WHERE id=1"
            )
        self.assertEqual(
            [r["id"] for r in self.call("list_items", filters={"channel": "UCabc"})["items"]], [1]
        )
        for _ in range(2):
            self.owner.post("/items/1/refresh").raise_for_status()
        self.revert().raise_for_status()
        with self.db.connect() as db:
            self.assertEqual(
                tuple(
                    db.execute(
                        "SELECT metadata_status,failure,next_refresh FROM items WHERE id=1"
                    ).fetchone()
                ),
                ("failed", "offline", 83),
            )

    def test_incomplete_schema_is_never_upgraded(self):
        from library import Library

        with self.db.connect() as db:
            db.execute("DROP TABLE saved_views")
        with self.assertRaisesRegex(ValueError, "schema"):
            Library(self.db.path)
        with self.db.connect() as db:
            self.assertFalse(
                db.execute("SELECT 1 FROM sqlite_schema WHERE name='saved_views'").fetchone()
            )

    def test_undo_batch_preserves_queue_and_detach_is_reversible(self):
        self.owner.post(
            "/items", json={"urls": [PAGE + str(i) for i in range(3)], "rating": "neutral"}
        ).raise_for_status()
        order = [5, 2, 3, 4, 1]
        for item in order:
            self.owner.post(f"/later/{item}", json={"action": "add"}).raise_for_status()
        self.owner.post("/bulk", json={"action": "delete", "ids": [5, 3]}).raise_for_status()
        self.revert().raise_for_status()
        self.assertEqual(
            [r["id"] for r in self.owner.get("/page?later=true").json()["items"]], order
        )
        self.owner.delete("/groups/1/1").raise_for_status()
        self.assertEqual(self.db.items(item_id=1)[0]["groups"], [])
        self.revert().raise_for_status()
        self.assertEqual(self.db.items(item_id=1)[0]["groups"], [1])

    def test_exact_profile_is_not_lost_in_substring_results(self):
        with self.db.connect() as db:
            db.executemany(
                """INSERT INTO items(youtube_id,kind,title,reason,source,channel_hint)
              VALUES(?,'video','Course','','owner',?)""",
                [(f"{i:011d}", f"Lab {i // 2}") for i in range(210)],
            )
        self.assertEqual(self.call("get_channel_profile", creator="  lab ")["history"][0]["id"], 1)
        self.assertEqual(self.call("get_channel_profile", creator="Lab")["history"][0]["id"], 1)
