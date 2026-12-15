from unittest.mock import patch

import metadata
from library import Library, normalize
from tests.support import PAGE, PICK, VIDEO, WATCH, LibraryCase


class LibraryTests(LibraryCase):
    def test_pending_and_duplicate(self):
        self.call("recommend_videos", videos=[PICK])
        self.assertEqual(self.call("sample_preferences")["result"], [])
        self.owner.patch("/items/1", json={"rating": "dislike"}).raise_for_status()
        result = self.call("recommend_videos", videos=[dict(PICK, url=WATCH, title="Change")])
        self.assertFalse(result["result"][0]["inserted"])
        (row,) = self.call("lookup", url=VIDEO)["result"]
        self.assertEqual((row["title"], row["rating"]), ("Example", "dislike"))
        self.assertEqual(self.call("sample_preferences")["result"], [row])

    def test_default_owner_save_preserves_feedback_and_provenance(self):
        self.call("recommend_videos", videos=[PICK])
        self.owner.patch("/items/1", json={"rating": "like"}).raise_for_status()
        self.owner.put("/items/1/comment", json={"user_comment": "Keep this"}).raise_for_status()
        self.owner.post("/groups", json={"name": "Training"}).raise_for_status()
        self.owner.post("/groups/1/1").raise_for_status()
        self.owner.post("/items/1/tags", json={"tags": ["saved tag"]}).raise_for_status()
        self.owner.post(
            "/bulk", json={"ids": [1], "action": "status", "value": "watched"}
        ).raise_for_status()
        before = self.db.items(item_id=1)[0]
        result = self.owner.post("/items", json={"urls": [WATCH, PAGE, PAGE + "/second"]})
        result.raise_for_status()
        self.assertEqual([r["inserted"] for r in result.json()], [False, True, True])
        self.assertEqual(self.db.items(item_id=1)[0], before)
        for entry in result.json()[1:]:
            row = self.db.items(item_id=entry["id"])[0]
            self.assertIsNone(row["rating"])
            self.assertEqual(row["status"], "pending")
        work = self.owner.post(
            "/items", json={"urls": [], "title": "Saved book", "media_type": "book"}
        )
        work.raise_for_status()
        self.assertIsNone(self.db.items(item_id=work.json()[0]["id"])[0]["rating"])
        self.owner.post("/items", json={"urls": [PAGE], "rating": "like"}).raise_for_status()
        self.assertEqual(self.db.items(url=PAGE)[0]["rating"], "like")
        self.owner.post("/items", json={"urls": [PAGE], "rating": None}).raise_for_status()
        self.assertEqual(self.db.items(url=PAGE)[0]["rating"], "like")

    def test_groups(self):
        group = self.call("create_group", name="Music")
        self.assertEqual(self.call("create_group", name="music"), group)
        self.owner.post("/items", json={"urls": [PAGE], "rating": "like"}).raise_for_status()
        self.call("add_to_group", group_id=group["id"], item_id=1)
        self.assertEqual(self.call("sample_preferences", group_id=1)["result"][0]["url"], PAGE)
        self.owner.delete("/groups/1").raise_for_status()
        self.assertEqual(self.db.items()[0]["groups"], [])
        self.owner.delete("/items/1").raise_for_status()
        self.assertEqual(self.db.items(), [])

    def test_atomic_import(self):
        for invalid in ["javascript:alert(1)", "https://youtube.com/watch?v=bad", "not a URL"]:
            response = self.owner.post("/items", json={"urls": [PAGE, invalid], "rating": "like"})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(self.db.items(), [])
        for invalid in [dict(PICK, url=PAGE), dict(PICK, rating="like")]:
            result = self.rpc(
                "tools/call", name="recommend_videos", arguments={"videos": [PICK, invalid]}
            )
            self.assertTrue(result["isError"])
            self.assertEqual(self.db.items(), [])

    def test_video_identity_and_invalid_batch(self):
        for url in [
            WATCH,
            VIDEO + "?si=share",
            "https://youtube.com/shorts/abcdefghijk/",
            "https://www.youtube-nocookie.com/embed/abcdefghijk",
        ]:
            self.assertEqual(normalize(url), ("abcdefghijk", "video"))
        self.owner.post("/items", json={"urls": [WATCH], "rating": "like"}).raise_for_status()
        with self.db.connect() as db:
            row = db.execute("SELECT youtube_id,url FROM items").fetchone()
            self.assertEqual(tuple(row), ("abcdefghijk", None))
        for url in [
            VIDEO + "/not-a-video",
            WATCH.replace("watch", "watch/other"),
            WATCH.replace(".com", ".com:12345"),
            WATCH + "&v=abcdefghijk",
            "https://youtu.be/other/../abcdefghijk",
            VIDEO + "//",
        ]:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    self.db.items(url=url)
                response = self.owner.post(
                    "/items", json={"urls": [VIDEO, PAGE, url], "rating": "dislike"}
                )
                self.assertEqual(response.status_code, 400)
                (saved,) = self.db.items()
                self.assertEqual(saved["rating"], "like")
                self.assertEqual(saved["url"], WATCH.split("&")[0])

    def test_page_polarity(self):
        expected = {}
        for rating in ["like", "neutral", "dislike"]:
            url = PAGE + "/" + rating
            self.owner.post("/items", json={"urls": [url], "rating": rating}).raise_for_status()
            expected[url] = rating
        sample = self.call("sample_preferences")["result"]
        self.assertEqual({r["url"]: r["rating"] for r in sample}, expected)

    def test_video_comment_is_independent_owner_feedback(self):
        self.call("recommend_videos", videos=[PICK])
        path = "/items/1/comment"
        note = "Keep the topic, but prefer hands-on demos."
        body = {"user_comment": note}
        self.assertEqual(
            self.owner.put(path, json=body, headers={"Authorization": "Bearer agent"}).status_code,
            401,
        )
        rejected = self.rpc(
            "tools/call", name="recommend_videos", arguments={"videos": [dict(PICK, **body)]}
        )
        self.assertTrue(rejected["isError"])
        self.owner.put(path, json=body).raise_for_status()
        (row,) = self.call("sample_preferences")["result"]
        self.assertIsNone(row["rating"])
        self.assertEqual(row["user_comment"], note)
        self.assertEqual(row["reason"], PICK["reason"])
        self.owner.patch("/items/1", json={"rating": "dislike"}).raise_for_status()
        self.call("recommend_videos", videos=[PICK])
        with patch("metadata.fetch", return_value={"title": "Updated"}):
            metadata.process_one(self.db)
        self.assertEqual(self.call("lookup", url=WATCH)["result"][0]["user_comment"], note)
        self.owner.put(path, json={"user_comment": "  Too much theory.  "}).raise_for_status()
        (row,) = Library(self.db.path).items()
        self.assertEqual((row["rating"], row["user_comment"]), ("dislike", "Too much theory."))
        self.owner.put(path, json={"user_comment": " "}).raise_for_status()
        self.assertEqual(self.db.items()[0]["user_comment"], "")
        self.owner.patch("/items/1", json={"rating": None}).raise_for_status()
        self.assertEqual(self.call("sample_preferences")["result"], [])

    def test_comment_defaults_and_scope(self):
        self.owner.post(
            "/items", json={"urls": [PAGE, VIDEO], "rating": "neutral"}
        ).raise_for_status()
        reopened = Library(self.db.path)
        self.assertEqual([item["user_comment"] for item in reopened.items()], ["", ""])
        self.owner.put("/items/1/comment", json={"user_comment": "Page"}).raise_for_status()
        self.assertEqual(self.call("lookup", url=PAGE)["result"][0]["user_comment"], "Page")
        self.assertEqual(
            self.owner.put("/items/2/comment", json={"user_comment": "x" * 2001}).status_code, 422
        )
        self.assertEqual(self.owner.put("/items/2/comment", json={}).status_code, 422)

    def test_shared_tags_and_owner_removal(self):
        self.call("recommend_videos", videos=[PICK])
        self.assertEqual(
            self.call("add_tags", item_id=1, tags=["Piano", "piano", "Jazz"]),
            {"added": ["Piano", "Jazz"]},
        )
        self.assertEqual(self.call("sample_preferences", tag="PIANO")["result"], [])
        self.owner.put(
            "/items/1/comment", json={"user_comment": "More live music"}
        ).raise_for_status()
        self.owner.post(
            "/items/1/tags", json={"tags": ["PIANO", "Live   music"]}
        ).raise_for_status()
        self.owner.post(
            "/items", json={"urls": [PAGE], "rating": "like", "tags": ["Theory"]}
        ).raise_for_status()
        self.call("add_tags", item_id=2, tags=["Jazz"])
        (row,) = self.call("sample_preferences", tag="live music")["result"]
        self.assertEqual(row["tags"], ["Jazz", "Live music", "Piano"])
        self.assertEqual(len(self.call("sample_preferences", tag="Jazz")["result"]), 2)
        self.assertEqual(self.call("lookup", url=PAGE)["result"][0]["tags"], ["Jazz", "Theory"])
        self.assertEqual(
            self.owner.delete(
                "/items/1/tags?tag=jazz", headers={"Authorization": "Bearer agent"}
            ).status_code,
            401,
        )
        self.owner.delete("/items/1/tags?tag=Jazz").raise_for_status()
        self.assertEqual(self.call("sample_preferences", tag="Jazz")["result"][0]["url"], PAGE)
        with patch("metadata.fetch", return_value={"tags": ["Publisher"]}):
            metadata.process_one(self.db)
        (video,) = self.db.items(url=VIDEO)
        self.assertEqual(video["tags"], ["Live music", "Piano"])
        self.assertEqual(video["metadata"]["tags"], ["Publisher"])
        self.owner.delete("/items/1").raise_for_status()
        with self.db.connect() as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM item_tags WHERE item_id=1").fetchone()[0], 0
            )

    def test_invalid_tags_rollback(self):
        self.call("recommend_videos", videos=[PICK])
        for tags in [[], ["ok", " "], ["ok", "x" * 61], ["a,b"], ["a"] * 26]:
            result = self.rpc("tools/call", name="add_tags", arguments={"item_id": 1, "tags": tags})
            self.assertTrue(result["isError"])
        self.assertEqual(self.db.items()[0]["tags"], [])

    def test_conflicting_owner_edits_rollback_selection(self):
        self.owner.post("/items", json={"urls": [VIDEO, PAGE], "rating": "like"}).raise_for_status()
        self.owner.put(
            "/items/2/comment", json={"edit_version": 0, "user_comment": "new"}
        ).raise_for_status()
        self.assertEqual(
            self.owner.put(
                "/items/2/comment", json={"edit_version": 0, "user_comment": "stale"}
            ).status_code,
            409,
        )
        self.assertEqual(
            self.owner.post(
                "/bulk", json={"ids": [1, 2], "versions": {"1": 0, "2": 0}, "action": "delete"}
            ).status_code,
            409,
        )
        self.assertEqual(len(self.db.items()), 2)
        self.assertEqual(self.db.items()[0]["user_comment"], "new")
