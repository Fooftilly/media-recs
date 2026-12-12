import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from fastapi.testclient import TestClient

import metadata
from app import OWNER_PORT, agent_app, owner_app
from library import Library, normalize

VIDEO = "https://youtu.be/abcdefghijk"
WATCH = "https://www.youtube.com/watch?v=abcdefghijk&t=30"
PAGE = "https://example.org/article"
PICK = {"url": VIDEO, "title": "Example", "reason": "Topic match"}


class LibraryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Library(Path(tmp.name) / "test.sqlite3")
        self.owner = TestClient(owner_app(self.db, "owner"), base_url=f"http://127.0.0.1:{OWNER_PORT}",
                                headers={"Authorization": "Bearer owner"})
        self.agent = self.enterContext(TestClient(
            agent_app(self.db, "agent"), base_url="http://127.0.0.1:8792",
            headers={"Authorization": "Bearer agent", "Accept": "application/json, text/event-stream"}
        ))

    def rpc(self, method, **params):
        result = self.agent.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                              "method": method, "params": params})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["result"]

    def call(self, tool, **args):
        result = self.rpc("tools/call", name=tool, arguments=args)
        self.assertFalse(result.get("isError"), result)
        return result["structuredContent"]

    def test_separate_authority(self):
        for path, method in [("/library", "GET"), ("/items/1", "DELETE"),
                             ("/groups/1", "DELETE"), ("/items/1", "PATCH")]:
            self.assertEqual(self.owner.request(method, path, headers={
                "Authorization": "Bearer agent"}).status_code, 401)
        self.assertEqual(self.agent.post("/mcp", headers={"Authorization": ""}).status_code, 401)
        self.assertEqual(self.owner.get("/library", headers={"Origin": "https://example.org"}).status_code, 403)
        self.assertEqual({tool["name"] for tool in self.rpc("tools/list")["tools"]},
                         {"lookup", "sample_preferences", "create_group", "list_groups",
                          "recommend_videos", "add_to_group", "add_tags"})

    def test_pending_and_duplicate(self):
        self.call("recommend_videos", videos=[PICK])
        self.assertEqual(self.call("sample_preferences")["result"], [])
        self.owner.patch("/items/1", json={"rating": "dislike"}).raise_for_status()
        result = self.call("recommend_videos", videos=[dict(PICK, url=WATCH, title="Change")])
        self.assertFalse(result["result"][0]["inserted"])
        row, = self.call("lookup", url=VIDEO)["result"]
        self.assertEqual((row["title"], row["rating"]), ("Example", "dislike"))
        self.assertEqual(self.call("sample_preferences")["result"], [row])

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
            result = self.rpc("tools/call", name="recommend_videos", arguments={"videos": [PICK, invalid]})
            self.assertTrue(result["isError"])
            self.assertEqual(self.db.items(), [])

    def test_balanced_sample(self):
        for rating, urls in [("like", [VIDEO, WATCH, PAGE]), ("neutral", [PAGE+"2"]),
                             ("dislike", [PAGE+"3"])]:
            self.owner.post("/items", json={"urls": urls, "rating": rating}).raise_for_status()
        self.assertEqual(len(self.db.items()), 4)
        rows = self.call("sample_preferences", limit=3)["result"]
        self.assertEqual({r["rating"] for r in rows}, {"like", "neutral", "dislike"})

    def test_video_identity_and_invalid_batch(self):
        for url in [WATCH, VIDEO + "?si=share", "https://youtube.com/shorts/abcdefghijk/",
                    "https://www.youtube-nocookie.com/embed/abcdefghijk"]:
            self.assertEqual(normalize(url), ("abcdefghijk", "video"))
        self.owner.post("/items", json={"urls": [WATCH], "rating": "like"}).raise_for_status()
        with self.db.connect() as db:
            row = db.execute("SELECT youtube_id,url FROM items").fetchone()
            self.assertEqual(tuple(row), ("abcdefghijk", None))
        for url in [VIDEO + "/not-a-video", WATCH.replace("watch", "watch/other"),
                    WATCH.replace(".com", ".com:12345"), WATCH + "&v=abcdefghijk",
                    "https://youtu.be/other/../abcdefghijk", VIDEO + "//"]:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    self.db.items(url=url)
                response = self.owner.post("/items", json={
                    "urls": [VIDEO, PAGE, url], "rating": "dislike"})
                self.assertEqual(response.status_code, 400)
                saved, = self.db.items()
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

    def test_metadata_cache_and_retry(self):
        self.call("recommend_videos", videos=[PICK])
        self.owner.patch("/items/1", json={"rating": "neutral"}).raise_for_status()
        info = {"id": "abcdefghijk", "title": "Publisher title", "channel": "Channel",
                "channel_id": "UC1", "description": "Content", "duration": 15,
                "categories": ["Music"], "tags": ["Piano"], "upload_date": "20240305",
                "language": "en", "thumbnail": "https://example.org/thumb", "view_count": 120}
        with patch("metadata.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = json.dumps(info)
            self.assertTrue(metadata.process_one(self.db))
            self.assertIn("--skip-download", run.call_args.args[0])
            self.assertFalse(metadata.process_one(self.db))
        saved, = self.call("sample_preferences")["result"]
        self.assertEqual(saved["metadata_status"], "ready")
        self.assertEqual(saved["metadata"]["published"], "2024-03-05")
        self.assertEqual(saved["metadata"]["duration_seconds"], 15)
        self.assertEqual(saved["metadata"]["title"], "Publisher title")
        self.assertEqual(saved["title"], PICK["title"])
        self.assertEqual(saved["reason"], PICK["reason"])
        self.assertEqual(saved["rating"], "neutral")
        for failure, status in [(TimeoutError, "failed"), (metadata.Unavailable, "unavailable")]:
            self.owner.post("/items/1/refresh").raise_for_status()
            with patch("metadata.fetch", side_effect=failure):
                self.assertTrue(metadata.process_one(self.db))
            row, = self.db.items()
            self.assertEqual(row["metadata_status"], status)
            self.assertEqual(row["refreshed_at"], saved["refreshed_at"])
            self.assertEqual(row["metadata"], saved["metadata"])
        self.db.owner_change("UPDATE items SET next_refresh=1 WHERE id=?", (1,))
        with patch("metadata.fetch", return_value={"title": "New title"}):
            self.assertTrue(metadata.process_one(self.db))
        self.assertEqual(self.db.items()[0]["metadata"]["title"], "New title")

    def test_delete_during_fetch(self):
        self.owner.post("/items", json={"urls": [PAGE], "rating": "like"}).raise_for_status()

        def remove_and_replace(item):
            self.owner.delete("/items/1").raise_for_status()
            self.owner.post("/items", json={"urls": [PAGE], "rating": "neutral"}).raise_for_status()
            return {"title": "Old page"}

        with patch("metadata.fetch", side_effect=remove_and_replace):
            metadata.process_one(self.db)
        row, = self.db.items()
        self.assertEqual((row["id"], row["metadata"], row["rating"]), (2, {}, "neutral"))

    def test_article_fields(self):
        with patch("metadata.public_connection") as connect:
            response = connect.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.headers.get_content_type.return_value = "text/html"
            response.headers.get_content_charset.return_value = "utf-8"
            response.read.return_value = b"""<title>A &amp; B</title>
                <meta property="og:description" content="Details">
                <meta name="author" content="Author">
                <meta property="article:published_time" content="2025-05-01">"""
            self.assertEqual(metadata.page_metadata(PAGE), {
                "title": "A & B", "description": "Details",
                "author": "Author", "published": "2025-05-01",
            })
        with self.assertRaises(ValueError):
            metadata.page_metadata("http://127.0.0.1/article")

    def test_migrate_original_database(self):
        path = self.db.path.with_name("original.sqlite3")
        with sqlite3.connect(path) as db:
            db.executescript("""
                CREATE TABLE items(id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT UNIQUE NOT NULL,
                    kind TEXT, title TEXT, reason TEXT, source TEXT, rating TEXT, created TEXT);
                CREATE TABLE topics(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT UNIQUE);
                CREATE TABLE memberships(item_id INTEGER REFERENCES items ON DELETE CASCADE,
                    group_id INTEGER REFERENCES topics ON DELETE CASCADE, PRIMARY KEY(item_id,group_id));
                INSERT INTO topics VALUES(1,'Music');
                INSERT INTO items VALUES(4,'https://www.youtube.com/watch?v=abcdefghijk',
                    'video','Title','Why','agent','like','2026-01-01');
                INSERT INTO items VALUES(6,'https://example.org/article',
                    'page','Page','','owner','neutral','2026-01-01');
                INSERT INTO memberships VALUES(4,1);
            """)
        db.close()
        migrated = Library(path)
        self.assertEqual(migrated.items(), Library(path).items())
        page, video = migrated.items()
        self.assertEqual(page["url"], PAGE)
        self.assertEqual(video["groups"], [1])
        self.assertEqual(video["youtube_id"], "abcdefghijk")
        self.assertEqual(video["rating"], "like")
        self.assertEqual(video["reason"], "Why")
        self.assertEqual(video["metadata_status"], "queued")

    def test_owner_worker_processes_pending_mcp_insert(self):
        self.call("recommend_videos", videos=[PICK])
        started = Event()
        resume = Event()

        def fetch(item):
            started.set()
            if not resume.wait(5):
                raise TimeoutError
            return {"title": "From worker"}

        with patch("metadata.fetch", side_effect=fetch), self.owner:
            try:
                self.assertTrue(started.wait(3))
                self.owner.patch("/items/1", json={"rating": "like"}).raise_for_status()
            finally:
                resume.set()
        row, = self.call("sample_preferences")["result"]
        self.assertEqual(row["rating"], "like")
        self.assertEqual(row["metadata"]["title"], "From worker")

    def test_video_comment_is_independent_owner_feedback(self):
        self.call("recommend_videos", videos=[PICK])
        path = "/items/1/comment"
        note = "Keep the topic, but prefer hands-on demos."
        body = {"user_comment": note}
        self.assertEqual(self.owner.put(path, json=body, headers={
            "Authorization": "Bearer agent"}).status_code, 401)
        rejected = self.rpc("tools/call", name="recommend_videos",
                            arguments={"videos": [dict(PICK, **body)]})
        self.assertTrue(rejected["isError"])
        self.owner.put(path, json=body).raise_for_status()
        row, = self.call("sample_preferences")["result"]
        self.assertIsNone(row["rating"])
        self.assertEqual(row["user_comment"], note)
        self.assertEqual(row["reason"], PICK["reason"])
        self.owner.patch("/items/1", json={"rating": "dislike"}).raise_for_status()
        self.call("recommend_videos", videos=[PICK])
        with patch("metadata.fetch", return_value={"title": "Updated"}):
            metadata.process_one(self.db)
        self.assertEqual(self.call("lookup", url=WATCH)["result"][0]["user_comment"], note)
        self.owner.put(path, json={"user_comment": "  Too much theory.  "}).raise_for_status()
        row, = Library(self.db.path).items()
        self.assertEqual((row["rating"], row["user_comment"]), ("dislike", "Too much theory."))
        self.owner.put(path, json={"user_comment": " "}).raise_for_status()
        self.assertEqual(self.db.items()[0]["user_comment"], "")
        self.owner.patch("/items/1", json={"rating": None}).raise_for_status()
        self.assertEqual(self.call("sample_preferences")["result"], [])

    def test_comment_migration_and_scope(self):
        self.owner.post("/items", json={"urls": [PAGE, VIDEO], "rating": "neutral"}).raise_for_status()
        with self.db.connect() as db:
            db.execute("ALTER TABLE items DROP COLUMN user_comment")
        migrated = Library(self.db.path)
        self.assertEqual([item["user_comment"] for item in migrated.items()], ["", ""])
        self.assertEqual(self.owner.put("/items/1/comment", json={"user_comment": "Page"}).status_code, 400)
        self.assertEqual(self.owner.put("/items/2/comment", json={
            "user_comment": "x" * 2001}).status_code, 422)
        self.assertEqual(self.owner.put("/items/2/comment", json={}).status_code, 422)

    def test_shared_tags_and_owner_removal(self):
        self.call("recommend_videos", videos=[PICK])
        self.assertEqual(self.call("add_tags", item_id=1, tags=["Piano", "piano", "Jazz"]),
                         {"added": ["Piano", "Jazz"]})
        self.assertEqual(self.call("sample_preferences", tag="PIANO")["result"], [])
        self.owner.put("/items/1/comment", json={"user_comment": "More live music"}).raise_for_status()
        self.owner.post("/items/1/tags", json={"tags": ["PIANO", "Live   music"]}).raise_for_status()
        self.owner.post("/items", json={"urls": [PAGE], "rating": "like", "tags": ["Theory"]}).raise_for_status()
        self.call("add_tags", item_id=2, tags=["Jazz"])
        row, = self.call("sample_preferences", tag="live music")["result"]
        self.assertEqual(row["tags"], ["Jazz", "Live music", "Piano"])
        self.assertEqual(len(self.call("sample_preferences", tag="Jazz")["result"]), 2)
        self.assertEqual(self.call("lookup", url=PAGE)["result"][0]["tags"], ["Jazz", "Theory"])
        self.assertEqual(self.owner.delete("/items/1/tags?tag=jazz", headers={
            "Authorization": "Bearer agent"}).status_code, 401)
        self.owner.delete("/items/1/tags?tag=Jazz").raise_for_status()
        self.assertEqual(self.call("sample_preferences", tag="Jazz")["result"][0]["url"], PAGE)
        with patch("metadata.fetch", return_value={"tags": ["Publisher"]}):
            metadata.process_one(self.db)
        video, = self.db.items(url=VIDEO)
        self.assertEqual(video["tags"], ["Live music", "Piano"])
        self.assertEqual(video["metadata"]["tags"], ["Publisher"])
        self.owner.delete("/items/1").raise_for_status()
        with self.db.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM item_tags WHERE item_id=1").fetchone()[0], 0)

    def test_invalid_tags_rollback(self):
        self.call("recommend_videos", videos=[PICK])
        for tags in [[], ["ok", " "], ["ok", "x" * 61], ["a,b"], ["a"] * 26]:
            result = self.rpc("tools/call", name="add_tags", arguments={"item_id": 1, "tags": tags})
            self.assertTrue(result["isError"])
        self.assertEqual(self.db.items()[0]["tags"], [])
