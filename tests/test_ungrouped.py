from tests.support import PAGE, PICK, VIDEO, LibraryCase


class UngroupedTests(LibraryCase):
    def test_browse_uses_current_memberships_and_keeps_groups_separate(self):
        self.owner.post(
            "/items", json={"urls": [VIDEO, PAGE], "rating": "like", "tags": ["demo"]}
        ).raise_for_status()
        self.owner.post(
            "/items", json={"urls": ["https://example.org/other"], "rating": "neutral"}
        ).raise_for_status()
        for name in ("Ungrouped", "Reading"):
            self.owner.post("/groups", json={"name": name}).raise_for_status()
        for group in (1, 2):
            self.owner.post(f"/groups/{group}/3").raise_for_status()
        scope = {"group_id": "ungrouped"}
        result = self.owner.get("/library", params={**scope, "size": 1, "sort": "Oldest"}).json()
        self.assertEqual(result["scope"], "ungrouped")
        self.assertEqual([r["id"] for r in result["items"]], [1])
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["counts"]["like"], 2)
        self.assertEqual(result["counts"]["neutral"], 0)
        self.assertEqual(result["stats"]["total"], 3)
        self.assertEqual(len(result["groups"]), 2)
        page = self.owner.get(
            "/page", params={**scope, "kind": "page", "tag": "demo", "query": "article"}
        ).json()
        self.assertEqual([r["id"] for r in page["items"]], [2])
        self.assertEqual(self.owner.get("/library?group_id=1").json()["total"], 1)
        self.owner.delete("/groups/1/3").raise_for_status()
        self.assertEqual(self.owner.get("/page", params=scope).json()["total"], 2)
        self.owner.delete("/groups/2").raise_for_status()
        self.assertEqual(self.owner.get("/page", params=scope).json()["total"], 3)
        self.owner.post("/groups/1/1").raise_for_status()
        self.assertEqual(self.owner.get("/page", params=scope).json()["total"], 2)
        self.assertEqual(self.owner.get("/library").json()["total"], 3)

    def test_ungrouped_reports_and_samples_are_read_only(self):
        group = self.call("create_group", name="Demo")
        self.call("recommend_videos", videos=[PICK])
        self.call(
            "recommend_videos",
            videos=[dict(PICK, url="https://youtu.be/12345678901")],
            group_id=group["id"],
        )
        scope = {"group_id": "ungrouped"}
        report = self.owner.get("/insights", params=scope).json()
        self.assertEqual(report["totals"]["picks"], 1)
        self.assertEqual(self.call("get_recommendation_stats", filters=scope), report)
        self.owner.patch("/items/1", json={"rating": "like"}).raise_for_status()
        self.owner.patch("/items/2", json={"rating": "like"}).raise_for_status()
        sample = self.call("sample_preferences", filters=scope)["result"]
        self.assertEqual([i["id"] for i in sample], [1])
        self.assertEqual(
            self.owner.post("/items", json={**scope, "urls": [PAGE], "rating": "like"}).status_code,
            422,
        )
