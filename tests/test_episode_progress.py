from tests.support import LibraryCase
from tests.test_tmdb import MATCH

BATCH = dict(edit_version=0, provider="TMDB", source_id="10", episodes=[[1, 1], [2, 1]])
EXISTING = [[0, 1], [2, 4]]
EXPECTED = [[0, 1], [1, 1], [2, 1], [2, 4]]


class EpisodeProgressTests(LibraryCase):
    def setUp(self):
        super().setUp()
        screen = dict(MATCH, watched_episodes=EXISTING, seasons=[dict(number=1, count=3)])
        self.owner.post(
            "/items",
            json=dict(urls=[], title="Signals", media_type="tv_show", rating="like", screen=screen),
        ).raise_for_status()

    def mark(self, **changes):
        return self.owner.put("/items/1/episodes/bulk", json=dict(BATCH, **changes))

    def test_refresh_undo_preserves_metadata_and_feedback(self):
        result = self.mark().json()
        self.assertEqual(result["added"], 2)
        [item] = self.db.items()
        self.assertEqual(item["screen"]["watched_episodes"], EXPECTED)
        self.assertEqual(item["status"], "in_progress")
        self.assertEqual(item["rating"], "like")
        self.assertEqual(self.mark().status_code, 409)
        self.call(
            "edit_media",
            item_id=1,
            edit_version=1,
            changes=dict(screen=dict(MATCH, network="Test")),
        )
        self.assertEqual(self.mark(edit_version=1, episodes=[[1, 2]]).status_code, 409)
        self.owner.patch("/items/1", json=dict(rating="neutral")).raise_for_status()
        self.owner.put("/items/1/comment", json=dict(user_comment="Keep this")).raise_for_status()
        self.owner.post(f"/recycle/{result['undo_id']}").raise_for_status()
        [item] = self.db.items()
        self.assertEqual(item["screen"]["watched_episodes"], EXISTING)
        self.assertEqual(item["screen"]["network"], "Test")
        self.assertEqual(item["status"], "pending")
        self.assertEqual(item["rating"], "neutral")
        self.assertEqual(item["user_comment"], "Keep this")

    def test_invalid_batch_cannot_partially_apply(self):
        before = self.db.items()
        for fields, code in [
            (dict(source_id="11"), 409),
            (dict(provider="TVmaze"), 409),
            (dict(episodes=[[1, 1], [1, 1]]), 400),
            (dict(episodes=[[1, 1], [0, 1]]), 400),
            (dict(episodes=[[1, 1], [1, False]]), 422),
            (dict(episodes=[]), 422),
            (dict(episodes=[[1, e] for e in range(1, 20000)]), 400),
        ]:
            self.assertEqual(self.mark(**fields).status_code, code)
            self.assertEqual(self.db.items(), before)
        self.assertTrue(
            self.rpc(
                "tools/call",
                name="edit_media",
                arguments=dict(
                    item_id=1,
                    edit_version=0,
                    changes=dict(screen=dict(MATCH, watched_episodes=EXPECTED)),
                ),
            )["isError"]
        )
        self.assertEqual(self.db.items(), before)

    def test_conflicting_undo_leaves_newer_progress_and_status(self):
        undo = self.mark().json()["undo_id"]
        self.owner.post(
            "/bulk", json=dict(ids=[1], action="status", value="watched")
        ).raise_for_status()
        self.assertEqual(self.owner.post(f"/recycle/{undo}").status_code, 400)
        self.owner.post(
            "/bulk", json=dict(ids=[1], action="status", value="in_progress")
        ).raise_for_status()
        self.owner.put(
            "/items/1/episodes",
            json=dict(
                edit_version=self.db.items()[0]["edit_version"], season=1, episode=3, watched=True
            ),
        ).raise_for_status()
        before = self.db.items()
        self.assertEqual(self.owner.post(f"/recycle/{undo}").status_code, 400)
        self.assertEqual(self.db.items(), before)

    def test_preserve_explicit_status_and_archive_progress(self):
        self.owner.post(
            "/bulk", json=dict(ids=[1], action="status", value="watched")
        ).raise_for_status()
        self.mark(edit_version=self.db.items()[0]["edit_version"]).raise_for_status()
        for fmt in ("json", "csv"):
            archive = self.owner.get("/export/" + fmt).text
            self.owner.post(
                "/import", json=dict(mode="restore", format=fmt, text=archive)
            ).raise_for_status()
            [item] = self.db.items()
            self.assertEqual(item["screen"]["watched_episodes"], EXPECTED)
            self.assertEqual(item["status"], "watched")
            self.assertEqual(item["rating"], "like")
