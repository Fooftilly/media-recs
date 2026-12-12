from unittest.mock import patch

import metadata
from tests.support import VIDEO, LibraryCase


class BrowseTests(LibraryCase):
    def test_filtered_pages_and_selection(self):
        links = [f"https://example.org/lab/{i}" for i in range(21)]
        self.owner.post("/groups", json={"name": "Demo"}).raise_for_status()
        self.owner.post(
            "/items", json={"urls": links, "tags": ["LAB"], "rating": "like", "group_id": 1}
        ).raise_for_status()
        self.owner.post(
            "/bulk", json={"action": "status", "value": "watched", "ids": list(range(1, 22, 2))}
        ).raise_for_status()
        self.owner.post("/items", json={"urls": [VIDEO], "rating": "neutral"}).raise_for_status()
        params = dict(
            size=10,
            tag="lab",
            status="watched",
            group_id=1,
            rating="like",
            since="2000-01-01",
            until="2100-01-01",
            sort="Oldest",
            query="example.org/lab",
            kind="page",
            source="owner",
            metadata_status="queued",
        )
        first = self.owner.get("/library", params=params).json()
        self.assertEqual(
            (first["total"], first["counts"]["all"], first["stats"]["total"]), (11, 21, 22)
        )
        self.assertEqual([i["id"] for i in first["items"]], list(range(1, 20, 2)))
        last = self.owner.get("/page", params={**params, "page": 3}).json()
        self.assertEqual(last["page"], 2)
        self.assertNotIn("history", last)
        self.assertEqual([i["id"] for i in last["items"]], [21])
        ids = [first["items"][0]["id"], last["items"][0]["id"]]
        self.owner.post(
            "/bulk", json={"action": "rate", "value": "neutral", "ids": ids}
        ).raise_for_status()
        self.assertEqual(self.owner.get("/library", params=params).json()["total"], 9)
        self.assertEqual(
            self.owner.get("/library", params={"query": "watch?v=abc"}).json()["total"], 1
        )
        for bad in [{"size": 101}, {"page": 0}, {"sort": "Unknown"}]:
            self.assertEqual(self.owner.get("/library", params=bad).status_code, 422)

    def test_sort_ties_channel_and_corrections(self):
        with self.db.transaction() as db:
            for n in (1, 2, 3):
                self.db.insert(
                    [(f"https://example.org/{n}", "", "")], source="owner", rating="like"
                )
            db.execute("UPDATE items SET created='2026-01-01 00:00:00'")
            db.execute("UPDATE items SET created='2025-12-31 23:59:59' WHERE id=3")
        for n, value in enumerate(["Zoo", "Alpha", "École"], 1):
            self.owner.put(
                f"/items/{n}/details",
                json={
                    "title": value,
                    "corrections": {"channel": value, "published": f"2026-01-0{n}"},
                },
            ).raise_for_status()
        for order, expected in {
            "Oldest": [3, 1, 2],
            "Newest": [2, 1, 3],
            "Published": [3, 2, 1],
            "Title": [2, 1, 3],
            "Channel": [2, 1, 3],
        }.items():
            data = self.owner.get("/page", params={"sort": order}).json()
            self.assertEqual([r["id"] for r in data["items"]], expected)
        self.assertEqual(self.owner.get("/page?channel=éco").json()["total"], 1)

    def test_queue_projection_and_worker_claim(self):
        self.owner.post("/items", json={"urls": [VIDEO], "rating": "like"}).raise_for_status()
        before = self.owner.get("/queue").json()
        self.assertNotIn("items", before)
        self.assertEqual(before["due"], 1)

        def fetch(item):
            self.assertFalse(metadata.process_one(self.db))
            self.owner.put(
                "/items/1/comment", json={"user_comment": "concurrent"}
            ).raise_for_status()
            return {"title": "updated"}

        with patch("metadata.fetch", side_effect=fetch):
            self.assertTrue(metadata.process_one(self.db))
        after = self.owner.get("/queue").json()
        self.assertGreater(after["metadata_version"], before["metadata_version"])
        self.assertEqual(after["due"], 0)
        self.assertEqual(self.db.items()[0]["user_comment"], "concurrent")
