import json

from tests.support import PAGE, PICK, VIDEO, WATCH, LibraryCase


class TasteTests(LibraryCase):
    def test_profile_owner_only_and_stale_edits(self):
        initial = self.owner.get("/library").json()
        original = initial["taste"]
        body = {
            "revision": original["revision"],
            "profile": {"interests": "  Networking  ", "min_minutes": 12, "max_minutes": 45},
        }
        self.assertEqual(
            self.owner.put(
                "/taste", json=body, headers={"Authorization": "Bearer agent"}
            ).status_code,
            401,
        )
        self.assertEqual(self.agent.put("/taste", json=body).status_code, 404)
        for bad in [
            {"max_minutes": 0},
            {"min_minutes": 25, "max_minutes": 10},
            {"discovery": "unknown"},
            {"unknown": "bad"},
        ]:
            self.assertEqual(
                self.owner.put("/taste", json=dict(body, profile=bad)).status_code, 422
            )
        self.owner.put("/taste", json=body).raise_for_status()
        updated = self.owner.get("/library").json()
        self.assertGreater(updated["overview_version"], initial["overview_version"])
        self.assertEqual(self.owner.put("/taste", json=original).status_code, 409)
        context = self.call("get_recommendation_context")
        self.assertEqual(context["profile"]["interests"], "Networking")
        self.assertEqual(context["profile"], updated["taste"]["profile"])
        self.assertEqual(context["examples"], [])
        self.assertEqual(context["sample_scope"], "global")
        self.assertEqual(context["recent_picks"], [])

    def test_reasons_without_rating_are_searchable_and_independent(self):
        self.call("recommend_videos", videos=[PICK])
        path = "/items/1/comment"
        body = {
            "edit_version": 0,
            "feedback": ["Practical examples", "Too long"],
            "user_comment": "",
        }
        for invalid in [["Good pacing"] * 2, ["custom label"]]:
            self.assertEqual(
                self.owner.put(path, json=dict(body, feedback=invalid)).status_code, 422
            )
        self.owner.put(path, json=body).raise_for_status()
        self.assertEqual(self.owner.put(path, json=body).status_code, 409)
        item = self.call("get_item", item_id=1)
        self.assertEqual(item["edit_version"], 1)
        self.assertIsNone(item["rating"])
        self.assertEqual(item["feedback"], body["feedback"])
        self.assertEqual(item["tags"], [])
        self.assertEqual(item["status"], "pending")
        self.assertEqual(self.owner.get("/page?query=practical").json()["total"], 1)
        self.assertEqual(
            self.call("search_library", query="practical")["result"][0]["feedback"],
            body["feedback"],
        )
        self.assertEqual(self.call("sample_preferences")["result"][0]["id"], 1)
        self.owner.put(path, json={"user_comment": "Note"}).raise_for_status()
        self.assertEqual(self.db.items()[0]["feedback"], body["feedback"])
        self.owner.put(
            path, json={"user_comment": "", "feedback": [], "edit_version": 2}
        ).raise_for_status()
        self.assertEqual(self.call("search_library", query="practical")["result"], [])
        self.assertEqual(self.call("sample_preferences")["result"], [])

    def test_context_scope_recent_and_fallback(self):
        group = self.call("create_group", name="Labs")
        self.owner.post(
            "/items",
            json={
                "urls": [PAGE],
                "rating": "like",
                "title": "Routing",
                "tags": ["OSPF"],
                "group_id": group["id"],
            },
        ).raise_for_status()
        self.owner.post(
            "/items", json={"urls": [VIDEO], "rating": "dislike", "title": "Cooking"}
        ).raise_for_status()
        self.owner.post("/rules", json={"kind": "topic", "value": "Gossip"}).raise_for_status()
        self.call(
            "recommend_videos",
            videos=[
                dict(PICK, url=f"https://youtu.be/{i:011d}", title="Routing") for i in range(12)
            ],
        )
        context = self.call(
            "get_recommendation_context", query="rout", tag="ospf", group_id=group["id"]
        )
        self.assertEqual(context["sample_scope"], "matched")
        self.assertEqual([row["url"] for row in context["examples"]], [PAGE])
        self.assertEqual(context["groups"], [group])
        self.assertEqual(context["rules"], self.call("preferences")["result"])
        self.assertEqual([row["id"] for row in context["recent_picks"]], list(range(14, 4, -1)))
        fallback = self.call("get_recommendation_context", query="Nothing", limit=2)
        self.assertEqual(fallback["sample_scope"], "global_fallback")
        self.assertEqual({r["rating"] for r in fallback["examples"]}, {"like", "dislike"})
        self.assertEqual(
            self.owner.get("/library").json()["history"][0]["operation"],
            "get_recommendation_context",
        )

    def test_lookup_many_canonical_order_and_batch_validation(self):
        self.call("recommend_videos", videos=[PICK])
        urls = [VIDEO, PAGE, WATCH, PAGE]
        rows = self.call("lookup_many", urls=urls)["result"]
        self.assertEqual([r["known"] for r in rows], [True, False, True, False])
        self.assertEqual([r["repeated"] for r in rows], [False, False, True, True])
        self.assertEqual([r["id"] for r in rows], [1, None, 1, None])
        self.assertEqual(rows[0]["url"], rows[2]["url"])
        for bad in [[], [PAGE] * 26, [VIDEO, "bad"]]:
            self.assertTrue(
                self.rpc("tools/call", name="lookup_many", arguments={"urls": bad})["isError"]
            )
        self.assertEqual(len(self.db.items()), 1)

    def test_archive_round_trip_merge_and_atomic_rollback(self):
        self.owner.put(
            "/taste", json={"revision": 0, "profile": {"languages": "English"}}
        ).raise_for_status()
        self.owner.post("/items", json={"urls": [PAGE], "rating": "like"}).raise_for_status()
        self.owner.put(
            "/items/1/comment",
            json={"feedback": ["Good pacing"], "user_comment": "Note", "edit_version": 0},
        ).raise_for_status()
        for fmt in ("json", "csv"):
            export = self.owner.get("/export/" + fmt).text
            state = self.owner.get("/library").json()["taste"]
            self.owner.put("/taste", json=dict(state, profile={})).raise_for_status()
            body = {"text": export, "format": fmt}
            self.owner.post("/import", json=dict(body, mode="merge")).raise_for_status()
            self.assertEqual(self.call("get_recommendation_context")["profile"]["languages"], "")
            self.owner.post("/import", json=dict(body, mode="restore")).raise_for_status()
            self.assertEqual(
                self.call("get_recommendation_context")["profile"]["languages"], "English"
            )
            self.assertEqual(self.db.items()[0]["feedback"], ["Good pacing"])
            self.assertEqual(self.owner.put("/taste", json=state).status_code, 409)
        archive = self.owner.get("/export/json").json()
        archive["profile"]["languages"] = "French"
        archive["items"][0]["feedback"] = ["bad"]
        self.assertEqual(
            self.owner.post(
                "/import", json={"format": "json", "mode": "restore", "text": json.dumps(archive)}
            ).status_code,
            400,
        )
        self.assertEqual(self.call("get_recommendation_context")["profile"]["languages"], "English")
        self.assertEqual(self.db.items()[0]["feedback"], ["Good pacing"])

    def test_owner_search_only_matches_feedback_values(self):
        self.owner.post("/items", json={"urls": [VIDEO, PAGE], "rating": "like"}).raise_for_status()
        self.owner.post(
            "/items", json={"urls": [PAGE + "2"], "title": "Array syntax []", "rating": "like"}
        ).raise_for_status()
        self.owner.put(
            "/items/1/comment", json={"user_comment": "", "feedback": ["Well researched"]}
        ).raise_for_status()
        for q, ids in [("[", [3]), ("[]", [3]), ('"', []), ("well researched", [1])]:
            result = self.owner.get("/page", params={"query": q}).json()
            self.assertEqual([r["id"] for r in result["items"]], ids)
