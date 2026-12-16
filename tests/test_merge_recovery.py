from tests.support import PAGE, LibraryCase

ALT = "https://example.net/second"
SHOW = dict(provider="TMDB", tmdb_type="tv", source_id="24", title="Signals")
PROGRESS = dict(unit="page", position=18, edition="First")


class MergeRecoveryTests(LibraryCase):
    def add(self, url, *, screen=None, progress=None, **extra):
        item = (
            self.owner.post(
                "/items",
                json=dict(
                    urls=[url],
                    title="Signals",
                    media_type="tv_show" if screen else "book",
                    screen=screen,
                    **extra,
                ),
            )
            .raise_for_status()
            .json()[0]["id"]
        )
        if progress:
            self.owner.put(
                f"/items/{item}/progress",
                json=dict(edit_version=0, media_type="book", progress=progress),
            ).raise_for_status()
        return item

    def review(self, keep, drop):
        return self.owner.get(f"/items/{keep}/merge/{drop}").raise_for_status().json()

    def merge(self, keep, drop, review):
        return self.owner.post(f"/items/{keep}/merge/{drop}", json=dict(review=review))

    def restore(self, key):
        self.owner.post(f"/recycle/{key}").raise_for_status()

    def archive_pair(self, fmt, **values):
        self.add(PAGE, **values)
        self.owner.post(
            "/import",
            json=dict(
                mode="restore",
                format=fmt,
                text=self.owner.get("/export/" + fmt).raise_for_status().text,
            ),
        ).raise_for_status()
        first = self.db.items(url=PAGE)[0]["id"]
        second = self.add(ALT, **values)
        before = self.owner.get("/export/json").json()["items"]
        for keep, drop in ((first, second), (second, first)):
            review = self.review(keep, drop)
            self.assertNotIn("conflict", review)
            result = self.merge(keep, drop, review["review"]).raise_for_status().json()
            self.assertEqual(len(self.db.items()), 1)
            self.restore(result["undo_id"])
            self.assertEqual(self.owner.get("/export/json").json()["items"], before)

    def test_json_progress(self):
        self.archive_pair("json", progress=PROGRESS)

    def test_csv_progress(self):
        self.archive_pair("csv", progress=PROGRESS)

    def test_json_screen(self):
        self.archive_pair("json", screen=SHOW)

    def test_csv_screen(self):
        self.archive_pair("csv", screen=SHOW)

    def test_progress_and_screen_conflicts_remain(self):
        a = self.add(PAGE, progress=PROGRESS)
        b = self.add(ALT, screen=SHOW)
        for i, different in enumerate((dict(position=19), dict(edition="Second"))):
            c = self.add(PAGE + str(i), progress=PROGRESS | different)
            self.assertIn("Conflicting progress", self.review(a, c)["conflict"])
        for i, different in enumerate((dict(source_id="25"), dict(watched_episodes=[[1, 1]]))):
            c = self.add(ALT + str(i), screen=SHOW | different)
            self.assertIn("Conflicting screen", self.review(b, c)["conflict"])

    def cited(self, favorite=False):
        self.add(PAGE)
        self.add(ALT, rating="like")
        if favorite:
            self.owner.post(
                "/bulk", json=dict(ids=[2], action="favorite", value="set", versions={"2": 0})
            ).raise_for_status()
        token = self.review(1, 2)["review"]
        self.recommend("read", [2])
        self.assertIn("evidence", self.review(1, 2)["conflict"])
        return token

    def recommend(self, title, refs):
        pick = dict(
            url=f"https://example.net/{title}",
            media_type="book",
            title=title,
            reason="Related",
            inspired_by=refs,
        )
        result = self.call("recommend_media", items=[pick])
        self.assertTrue(result["result"][0]["inserted"])

    def blocked(self, token):
        before = self.db.items()
        history = self.owner.get("/recycle").json()
        self.assertIn("evidence", self.review(1, 2)["conflict"])
        result = self.merge(1, 2, token)
        self.assertEqual(result.status_code, 400)
        self.assertIn("evidence", result.json()["detail"])
        self.assertEqual(before, self.db.items())
        self.assertEqual(history, self.owner.get("/recycle").json())
        return history[0]["id"]

    def test_like_in_owner_deletion_survives_reverse_merge(self):
        token = self.cited()
        self.owner.delete("/items/3").raise_for_status()
        key = self.blocked(token)
        self.merge(2, 1, self.review(2, 1)["review"]).raise_for_status()
        self.restore(key)
        self.assertEqual(self.call("get_item", item_id=3)["evidence"]["likes"][0]["id"], 2)

    def test_agent_deletion_protects_favorite_until_purge(self):
        token = self.cited(favorite=True)
        item = self.call("get_item", item_id=3)
        self.call("recycle_media", item_id=3, edit_version=item["edit_version"])
        key = self.blocked(token)
        self.owner.delete(f"/recycle/{key}").raise_for_status()
        self.merge(1, 2, self.review(1, 2)["review"]).raise_for_status()

    def test_later_evidence_in_bulk_delete(self):
        token = self.cited()
        self.recommend("other", [])
        self.recommend("more", [2])
        self.owner.delete("/items/3").raise_for_status()
        key = self.owner.get("/recycle").json()[0]["id"]
        self.owner.post("/bulk", json=dict(ids=[4, 5], action="delete")).raise_for_status()
        self.owner.delete(f"/recycle/{key}").raise_for_status()
        self.blocked(token)


class GroupRecoveryTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.owner.post("/groups", json={"name": "Reading"}).raise_for_status()
        self.owner.post(
            "/items", json=dict(urls=[PAGE, ALT, PAGE + "3"], group_id=1)
        ).raise_for_status()
        self.owner.post("/items", json=dict(urls=[PAGE + "4"])).raise_for_status()
        self.owner.delete("/groups/1").raise_for_status()
        self.path = self.receipt()

    def receipt(self):
        return "/recycle/" + str(self.owner.get("/recycle").json()[0]["id"])

    def members(self):
        return {v["id"] for v in self.db.items() if v["groups"] == [1]}

    def test_purge_and_resave_does_not_adopt_replacement(self):
        self.owner.delete("/items/1").raise_for_status()
        self.owner.delete(self.receipt()).raise_for_status()
        self.owner.post("/items", json=dict(urls=[PAGE])).raise_for_status()
        self.owner.post(self.path).raise_for_status()
        self.assertEqual(self.members(), {2, 3})
        self.assertGreater(self.db.items(url=PAGE)[0]["id"], 4)

    def test_bulk_purge(self):
        self.owner.post("/bulk", json=dict(action="delete", ids=[1, 2])).raise_for_status()
        self.owner.delete(self.receipt()).raise_for_status()
        self.owner.post(self.path).raise_for_status()
        self.assertEqual(self.members(), {3})

    def test_unrelated_purge_and_name_conflict(self):
        self.owner.delete("/items/4").raise_for_status()
        self.owner.delete(self.receipt()).raise_for_status()
        self.owner.post("/groups", json=dict(name="READING")).raise_for_status()
        self.assertEqual(self.owner.post(self.path).status_code, 409)
        self.assertFalse(self.members())
        self.owner.delete("/groups/2").raise_for_status()
        self.owner.post(self.path).raise_for_status()
        self.assertEqual(self.members(), {1, 2, 3})

    def test_group_undo_waits_for_recoverable_merge_then_skips_purged_id(self):
        path = "/items/1/merge/2"
        review = self.owner.get(path).raise_for_status().json()["review"]
        receipt = (
            self.owner.post(path, json=dict(review=review)).raise_for_status().json()["undo_id"]
        )
        self.assertEqual(self.owner.post(self.path).status_code, 409)
        self.owner.delete(f"/recycle/{receipt}").raise_for_status()
        self.owner.post(self.path).raise_for_status()
        self.assertEqual(self.members(), {1, 3})

    def test_recoverable_member_must_be_restored_first(self):
        self.owner.delete("/items/1").raise_for_status()
        self.assertEqual(self.owner.post(self.path).status_code, 409)
        self.assertFalse(self.members())
        self.owner.post(self.receipt()).raise_for_status()
        self.owner.post(self.path).raise_for_status()
        self.assertEqual(self.members(), {1, 2, 3})
