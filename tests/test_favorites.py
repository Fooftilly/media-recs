import json
from pathlib import Path

import manage
from tests.support import PAGE, PICK, LibraryCase


class FavoritesTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.owner.post(
            "/items", json=dict(urls=[], title="Night", media_type="film", tags=["Space"])
        ).raise_for_status()
        self.call(
            "recommend_videos", videos=[dict(PICK, channel="Lab", channel_id="UC" + "x" * 22)]
        )

    def mark(self, ids, value="set", versions=None):
        return self.owner.post(
            "/bulk", json=dict(ids=ids, action="favorite", value=value, versions=versions or {})
        )

    def test_bulk_undo_filter_stale_rollback_and_owner_authority(self):
        self.owner.patch("/items/2", json=dict(rating="neutral")).raise_for_status()
        self.assertEqual(self.mark([1, 2], versions={1: 0, 2: 0}).status_code, 409)
        self.assertFalse(self.call("list_items", filters={"favorite": True})["items"])
        self.mark([1, 2], versions={1: 0, 2: 1}).raise_for_status()
        self.assertEqual(self.owner.get("/page?favorite=true&rating=unrated").json()["total"], 1)
        self.assertEqual(self.call("get_recommendation_stats")["totals"]["favorites"], 1)
        self.assertEqual(self.call("get_library_summary")["favorites"], 2)
        self.assertEqual(
            self.call("list_saved", view="library", filters=dict(favorite=False))["total"], 0
        )
        self.assertEqual(self.mark([1], "bad").status_code, 400)
        self.assertEqual(
            self.owner.patch("/items/1", json=dict(rating="like", edit_version=0)).status_code, 409
        )
        receipt = self.owner.get("/recycle").json()[0]
        self.assertEqual(receipt["action"], "favorite")
        self.owner.post(f"/recycle/{receipt['id']}").raise_for_status()
        self.assertEqual(
            [(r["favorite"], r["rating"], r["status"]) for r in self.db.items()],
            [(False, "neutral", "pending"), (False, None, "pending")],
        )
        self.assertEqual(
            self.owner.post(
                "/bulk",
                headers={"Authorization": "Bearer agent"},
                json=dict(ids=[1], action="favorite", value="set"),
            ).status_code,
            401,
        )
        for field, value in (
            ("favorite", True),
            ("feedback", ["Weak acting"]),
            ("rating", "like"),
            ("user_comment", "test"),
        ):
            result = self.rpc(
                "tools/call",
                name="edit_media",
                arguments=dict(item_id=1, edit_version=2, changes={field: value}),
            )
            self.assertTrue(result["isError"])
        self.assertFalse(self.call("get_item", item_id=1)["favorite"])

    def test_targeted_dislike_survives_reclassification(self):
        self.owner.patch("/items/1", json=dict(rating="dislike")).raise_for_status()
        self.owner.put(
            "/items/1/comment",
            json=dict(user_comment="Not the cast", feedback=["Weak story", "Weak acting"]),
        ).raise_for_status()
        self.assertEqual(
            self.owner.get("/page", params=dict(feedback_reason="Weak acting")).json()["total"], 1
        )
        self.assertEqual(
            self.call("list_items", filters={"feedback_reason": "Weak story"})["items"][0]["id"], 1
        )
        self.call("edit_media", item_id=1, edit_version=2, changes={"media_type": "book"})
        self.assertEqual(
            self.call("get_item", item_id=1)["feedback"], ["Weak story", "Weak acting"]
        )
        analysis = self.call("get_taste_analysis")
        self.assertEqual(analysis["feedback"]["Weak acting"], 1)
        self.assertEqual(analysis["patterns"]["topics"][0]["dislikes"], 0)
        self.owner.put(
            "/items/1/comment", json=dict(user_comment="", feedback=["Wrong topic", "Weak acting"])
        ).raise_for_status()
        self.assertEqual(self.call("get_taste_analysis")["patterns"]["topics"][0]["dislikes"], 1)
        self.owner.put(
            "/items/1/comment", json=dict(user_comment="", feedback=[])
        ).raise_for_status()
        self.assertFalse(self.call("get_taste_analysis")["feedback"])

    def test_favorite_is_evidence_without_like_and_never_bypasses_blocks(self):
        self.mark([1, 2]).raise_for_status()
        self.owner.post(
            "/rules", json=dict(kind="channel", value="UC" + "x" * 22)
        ).raise_for_status()
        context = self.call("get_recommendation_context")
        [example] = context["examples"]
        self.assertIs(example["favorite"], True)
        self.assertIsNone(example["rating"])
        self.assertEqual(context["topic_connections"][0]["favorites"], 1)
        topic = context["analysis"]["patterns"]["topics"][0]
        self.assertEqual((topic["favorites"], topic["likes"]), (1, 0))
        pick = dict(PICK, url=PAGE, media_type="article", inspired_by=[2])
        self.assertFalse(self.call("recommend_media", items=[pick])["result"][0]["inserted"])
        pick["inspired_by"] = [1]
        self.assertTrue(self.call("recommend_media", items=[pick])["result"][0]["inserted"])
        self.mark([1], "clear").raise_for_status()
        evidence = self.call("get_item", item_id=3)["evidence"]
        self.assertEqual(evidence["favorites"], [dict(id=1, title="Night")])
        self.assertFalse(evidence["likes"])

    def test_scope_resolution_and_candidate_validation(self):
        rules = [
            dict(media_type="book", topic="Routing", level="advanced"),
            dict(topic="Routing", level="intermediate", formats="Labs"),
            dict(media_type="book", level="beginner", languages="English"),
            dict(topic="Design", level="beginner"),
        ]
        for invalid in (
            [*rules, dict(topic=" routing ", level="any")],
            [dict(level="any")],
            [dict(topic="Routing")],
        ):
            self.assertEqual(
                self.owner.put(
                    "/taste", json=dict(revision=0, profile=dict(overrides=invalid))
                ).status_code,
                422,
            )
        self.owner.put(
            "/taste", json=dict(revision=0, profile=dict(overrides=rules, languages="Serbian"))
        ).raise_for_status()

        def profile(**kwargs):
            return self.call("get_recommendation_context", **kwargs)["profile"]

        self.assertEqual(profile(source_media="book", tag="routing")["level"], "any")
        self.assertEqual(profile(target_media="book")["level"], "beginner")
        self.assertEqual(profile(target_topics=["ROUTING"])["level"], "intermediate")
        self.assertEqual(profile(target_topics=["Design", "Routing"])["level"], "beginner")
        resolved = profile(target_topics=["Design", "routing"], target_media="book")
        self.assertEqual(
            (resolved["level"], resolved["formats"], resolved["languages"]),
            ("advanced", "Labs", "English"),
        )
        self.assertEqual(profile(target_media="film")["languages"], "Serbian")
        pick = dict(PICK, url=PAGE, media_type="book", preferences_used=["formats"])
        self.assertEqual(
            self.call("check_media_candidates", items=[pick])["result"][0]["status"], "blocked"
        )
        self.assertTrue(
            self.call("recommend_media", items=[dict(pick, topics=["Routing"])])["result"][0][
                "inserted"
            ]
        )

    def test_round_trip(self):
        self.mark([1]).raise_for_status()
        self.owner.put(
            "/items/1/comment", json=dict(user_comment="", feedback=["Strong story"])
        ).raise_for_status()
        self.owner.put(
            "/taste",
            json=dict(
                revision=0,
                profile=dict(overrides=[dict(media_type="film", topic="Space", level="advanced")]),
            ),
        ).raise_for_status()

        def verify():
            [film] = self.call("list_items", filters=dict(favorite=True))["items"]
            self.assertEqual(film["feedback"], ["Strong story"])
            self.assertEqual(
                self.call(
                    "get_recommendation_context", target_media="film", target_topics=["space"]
                )["profile"]["level"],
                "advanced",
            )

        path = Path(self.owner.post("/backups").json()["path"])
        self.mark([1], "clear").raise_for_status()
        manage.restore(self.db, path)
        verify()
        for fmt in ("csv", "json"):
            export = self.owner.get("/export/" + fmt).text
            self.owner.post(
                "/import", json=dict(format=fmt, mode="restore", text=export)
            ).raise_for_status()
            verify()
        data = self.owner.get("/export/json").json()
        data["items"][0]["favorite"] = "yes"
        self.assertEqual(
            self.owner.post(
                "/import", json=dict(format="json", mode="restore", text=json.dumps(data))
            ).status_code,
            400,
        )
        verify()
