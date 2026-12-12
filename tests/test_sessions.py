import json

from tests.support import PICK, VIDEO, LibraryCase

SECOND = dict(PICK, url="https://youtu.be/B0123456789")
THIRD = dict(PICK, url="https://youtu.be/C0123456789")
DETAILS = dict(
    mode="deep_dive", brief="Routing labs", signals="Practical examples", model="Example"
)


class SessionTests(LibraryCase):
    def test_only_new_picks_and_live_outcomes(self):
        self.owner.post("/rules", json={"kind": "video", "value": THIRD["url"]}).raise_for_status()
        rows = self.call("recommend_videos", videos=[PICK, PICK, THIRD, SECOND], session=DETAILS)[
            "result"
        ]
        self.assertEqual([r.get("session_id") for r in rows], [1, None, None, 1])
        self.call("recommend_videos", videos=[PICK, THIRD])
        self.owner.patch("/items/1", json={"rating": "like"}).raise_for_status()
        self.owner.post(
            "/bulk", json={"ids": [rows[3]["id"]], "action": "status", "value": "dismissed"}
        ).raise_for_status()
        result = self.call("list_recommendation_sessions")
        self.assertEqual(result, self.owner.get("/sessions").json())
        (row,) = result["sessions"]
        self.assertEqual({k: row[k] for k in DETAILS}, DETAILS)
        self.assertEqual([row[k] for k in ("picks", "rated", "liked", "dismissed")], [2, 1, 1, 1])
        self.owner.delete("/items/1").raise_for_status()
        self.assertEqual(self.owner.get("/sessions").json()["sessions"][0]["rated"], 0)
        self.owner.delete("/items/" + str(rows[3]["id"])).raise_for_status()
        self.assertEqual(self.owner.get("/export/json").json()["sessions"], [])

    def test_bounded_history_and_shared_filter(self):
        for pick in (PICK, SECOND, THIRD):
            self.call("recommend_videos", videos=[pick])
        first = self.call("list_recommendation_sessions", limit=2)
        self.assertEqual([r["id"] for r in first["sessions"]], [3, 2])
        self.call("recommend_videos", videos=[dict(PICK, url="https://youtu.be/D0123456789")])
        last = self.owner.get(
            "/sessions", params={"before": first["next_before"], "limit": 2}
        ).json()
        self.assertIsNone(last["next_before"])
        self.assertEqual([r["id"] for r in last["sessions"]], [1])
        self.assertEqual(self.owner.get("/page?session_id=2").json()["total"], 1)
        (match,) = self.call("search_library", query="Example", filters={"session_id": 2})["result"]
        self.assertEqual((match["id"], match["session_id"]), (2, 2))
        self.assertEqual(self.owner.get("/sessions?limit=51").status_code, 422)
        self.assertEqual(
            self.owner.get("/sessions", headers={"Authorization": "Bearer agent"}).status_code, 401
        )
        self.assertEqual(self.agent.get("/sessions").status_code, 404)

    def test_portable_sessions_and_merge_collisions(self):
        self.call("recommend_videos", videos=[PICK, SECOND], session=DETAILS)
        self.call("recommend_videos", videos=[THIRD])
        for fmt in ["json", "csv"]:
            previous = self.db.items()[0]["session_id"]
            archive = self.owner.get("/export/" + fmt).text
            body = dict(format=fmt, text=archive, mode="restore")
            self.owner.post("/import", json=body).raise_for_status()
            latest, earlier = self.owner.get("/sessions").json()["sessions"]
            self.assertGreater(earlier["id"], previous)
            self.assertEqual(
                (latest["picks"], earlier["picks"], earlier["brief"]), (1, 2, DETAILS["brief"])
            )
            self.owner.post("/import", json=dict(body, mode="merge")).raise_for_status()
            self.assertEqual(len(self.owner.get("/export/json").json()["sessions"]), 2)
        self.owner.delete("/items/" + str(self.db.items()[1]["id"])).raise_for_status()
        self.owner.post("/import", json=dict(body, mode="merge")).raise_for_status()
        self.assertEqual(
            [r["picks"] for r in self.owner.get("/sessions").json()["sessions"]], [1, 1, 1]
        )

    def test_invalid_archives_and_session_details_are_atomic(self):
        for invalid in [{"mode": "whatever"}, {"brief": "x" * 301}, {"secret": "no"}]:
            self.assertTrue(
                self.rpc(
                    "tools/call",
                    name="recommend_videos",
                    arguments=dict(videos=[PICK], session=invalid),
                )["isError"]
            )
        self.assertEqual(self.db.items(), [])
        self.call("recommend_videos", videos=[PICK, SECOND])
        data = self.owner.get("/export/json").json()
        item, other = data["items"]
        for changes in [
            dict(sessions=[]),
            dict(sessions=data["sessions"] * 2),
            dict(items=[dict(item, source="owner"), other]),
            dict(items=[dict(item, agent="different"), other]),
        ]:
            res = self.owner.post(
                "/import",
                json=dict(format="json", mode="restore", text=json.dumps(dict(data, **changes))),
            )
            self.assertEqual(res.status_code, 400)
            self.assertEqual(self.owner.get("/export/json").json(), data)
        self.assertEqual(self.call("lookup", url=VIDEO)["result"][0]["session_id"], 1)
