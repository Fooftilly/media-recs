from unittest.mock import patch

from tests.support import PAGE, PICK, LibraryCase


class ContinueTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.channel = "UC" + "x" * 22
        self.call(
            "recommend_videos",
            videos=[dict(PICK, channel="Lab", channel_id=self.channel, topics=["Routing"])],
        )
        for data in (
            dict(urls=[], media_type="book", title="Routing", creator="J North", release_year=2025),
            dict(
                urls=[],
                media_type="tv_show",
                title="Networks",
                screen=dict(
                    provider="TMDB",
                    source_id="42",
                    tmdb_type="tv",
                    title="Networks",
                    runtime_minutes=27,
                    watched_episodes=[[1, 1], [1, 3]],
                ),
            ),
            dict(urls=[PAGE], title="Older article", media_type="article"),
        ):
            self.owner.post("/items", json=data).raise_for_status()
        with self.db.transaction() as db:
            db.execute("UPDATE items SET created='2026-01-01 00:00:00'")
            db.execute("UPDATE items SET status='in_progress' WHERE id IN (2,3)")
            db.execute(
                """UPDATE items SET metadata='{"duration_seconds":3000}', corrections='{"duration_seconds":600}' WHERE id=1"""
            )
            db.execute("INSERT INTO playback VALUES(1,105,1)")
        for i in (3, 1):
            self.move(i, "add")

    def move(self, i, action):
        self.owner.post(f"/later/{i}", json=dict(action=action)).raise_for_status()

    def compare(self, view, ids, **filters):
        owner = (
            self.owner.get("/page", params=dict(continue_view=view, **filters))
            .raise_for_status()
            .json()
        )
        agent = self.call("list_saved", view=view, filters=filters)
        self.assertEqual(set(agent), {"total", "items", "next_page"})
        for result in (owner, agent):
            self.assertEqual(result["total"], len(ids))
            self.assertEqual([i["id"] for i in result["items"]], ids)
        for lhs, rhs in zip(owner["items"], agent["items"], strict=True):
            for field in (
                "queue_position",
                "playback_seconds",
                "duration_seconds",
                "status",
                "url",
                "rating",
                "youtube_id",
                "excluded",
            ):
                self.assertEqual(lhs[field], rhs[field])
        return agent["items"]

    def test_offline_identity_progress_and_no_side_effects(self):
        original = self.owner.get("/export/json").json()
        with patch("socket.socket.connect", side_effect=AssertionError("offline")):
            show, video, book = self.compare("next", [3, 1, 2])
            self.assertEqual(show["screen"]["episodes_watched"], 2)
            self.assertEqual(show["screen"]["source_id"], "42")
            self.assertEqual(show["duration_seconds"], 1620)
            self.assertEqual(
                (video["youtube_id"], video["duration_seconds"], video["playback_seconds"]),
                ("abcdefghijk", 600, 105),
            )
            self.assertEqual(
                (book["creator"], book["release_year"], book["url"], book["queue_position"]),
                ("J North", 2025, None, None),
            )
            self.compare("next", [1], media_type="video", tag="routing", max_minutes=10)
            self.compare("next", [], max_minutes=9)
            self.compare("library", [2], media_type="reading", status="in_progress")
            self.compare("revisit", [1, 4])
            self.compare("queue", [3, 1])
        self.assertEqual(self.owner.get("/export/json").json(), original)
        with self.db.connect() as db:
            self.assertEqual(
                [tuple(r) for r in db.execute("SELECT * FROM playback")], [(1, 105, 1)]
            )
            self.assertEqual(
                [tuple(r) for r in db.execute("SELECT * FROM watch_later ORDER BY position")],
                [(3, 1), (1, 2)],
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM history WHERE operation='list_saved' AND outcome='ok'"
                ).fetchone()[0],
                6,
            )

    def test_live_queue_and_stale_page(self):
        first = self.call("list_saved", limit=1)
        self.assertEqual((first["next_page"], first["items"][0]["id"]), (2, 3))
        second = self.call("list_saved", limit=1, page=2)
        self.assertIsNone(second["next_page"])
        self.assertEqual(second["items"][0]["id"], 1)
        self.move(1, "up")
        self.compare("next", [1, 3, 2])
        self.move(3, "remove")
        self.assertEqual(self.call("list_saved", limit=1, page=2)["items"], [])
        self.compare("next", [1, 3, 2])
        self.owner.delete("/items/1").raise_for_status()
        self.compare("queue", [])
        self.compare("next", [3, 2])
        for invalid in (
            dict(limit=51),
            dict(page=0),
            dict(view="blocked"),
            dict(filters={"blocked": True}),
        ):
            self.assertTrue(self.rpc("tools/call", name="list_saved", arguments=invalid)["isError"])

    def test_hidden_before_paging_and_finished_queue(self):
        self.move(1, "up")
        self.owner.post("/rules", json=dict(kind="channel", value=self.channel)).raise_for_status()
        self.compare("library", [4, 3, 2])
        self.compare("revisit", [4])
        self.compare("next", [3, 2])
        page = self.call("list_saved", limit=1)
        self.assertEqual((page["total"], page["items"][0]["id"], page["next_page"]), (1, 3, None))
        for status in ("watched", "dismissed"):
            self.owner.post(
                "/bulk", json=dict(action="status", ids=[3], value=status)
            ).raise_for_status()
            self.compare("queue", [3], status=status)
            self.compare("next", [2])
        self.assertEqual(self.owner.get("/page?continue_view=queue&blocked=true").status_code, 422)
