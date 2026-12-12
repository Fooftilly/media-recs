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
        self.owner = TestClient(
            owner_app(self.db, "owner"),
            base_url=f"http://127.0.0.1:{OWNER_PORT}",
            headers={"Authorization": "Bearer owner"},
        )
        self.agent = self.enterContext(
            TestClient(
                agent_app(self.db, "agent"),
                base_url="http://127.0.0.1:8792",
                headers={
                    "Authorization": "Bearer agent",
                    "Accept": "application/json, text/event-stream",
                },
            )
        )

    def rpc(self, method, **params):
        result = self.agent.post(
            "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        )
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()["result"]

    def call(self, tool, **args):
        result = self.rpc("tools/call", name=tool, arguments=args)
        self.assertFalse(result.get("isError"), result)
        return result["structuredContent"]

    def test_separate_authority(self):
        for path, method in [
            ("/library", "GET"),
            ("/items/1", "DELETE"),
            ("/groups/1", "DELETE"),
            ("/items/1", "PATCH"),
        ]:
            self.assertEqual(
                self.owner.request(
                    method, path, headers={"Authorization": "Bearer agent"}
                ).status_code,
                401,
            )
        self.assertEqual(self.agent.post("/mcp", headers={"Authorization": ""}).status_code, 401)
        self.assertEqual(
            self.owner.get("/library", headers={"Origin": "https://example.org"}).status_code, 403
        )
        self.assertEqual(
            {tool["name"] for tool in self.rpc("tools/list")["tools"]},
            {
                "lookup",
                "sample_preferences",
                "create_group",
                "list_groups",
                "recommend_videos",
                "add_to_group",
                "add_tags",
                "search_library",
                "preferences",
                "get_item",
            },
        )

    def test_history_failure_rolls_back_mutations_and_preserves_read_results(self):
        self.call("create_group", name="Existing")
        with self.db.connect() as db:
            db.execute("""CREATE TRIGGER reject_history BEFORE INSERT ON history
                          BEGIN SELECT RAISE(ABORT, 'history unavailable'); END""")
        for name, args in [
            ("recommend_videos", {"videos": [PICK]}),
            ("create_group", {"name": "New"}),
        ]:
            result = self.rpc("tools/call", name=name, arguments=args)
            self.assertTrue(result["isError"])
        self.assertEqual(self.db.items(), [])
        self.assertEqual(self.call("list_groups")["result"], [{"id": 1, "name": "Existing"}])
        error = self.rpc("tools/call", name="get_item", arguments={"item_id": 123})
        self.assertIn("Unknown item", error["content"][0]["text"])

    def test_rule_identity_across_updates_and_restore(self):
        channel_id = "UC" + "A" * 22
        for kind, value, preference in [
            ("channel", "École Réseau", "exclude"),
            ("channel", "école réseau", "prefer"),
            ("channel", channel_id, "exclude"),
            ("topic", "CAFÉ   Science", "exclude"),
            ("topic", "cafe\u0301 science", "exclude"),
            ("video", "abcdefghijK", "exclude"),
        ]:
            self.owner.post(
                "/rules", json={"kind": kind, "value": value, "preference": preference}
            ).raise_for_status()
        archive = self.owner.get("/export/json").json()
        self.assertEqual(len(archive["rules"]), 4)
        archive["rules"].insert(
            0, {"kind": "channel", "value": "ÉCOLE RÉSEAU", "preference": "exclude"}
        )
        self.owner.post(
            "/import", json={"mode": "restore", "format": "json", "text": json.dumps(archive)}
        ).raise_for_status()
        self.assertEqual(len(self.call("preferences")["result"]), 4)
        pick = dict(PICK, channel="École Réseau", channel_id=channel_id[:-1] + "a")
        blocked = dict(pick, channel_id=channel_id)
        self.assertIn("blocked", self.call("recommend_videos", videos=[blocked])["result"][0])
        self.assertTrue(self.call("recommend_videos", videos=[pick])["result"][0]["inserted"])
        self.assertFalse(self.db.items()[0]["excluded"])

    @patch("http.client.HTTPSConnection")
    def test_idle_tab_thumbnail_checks_saved_setting(self, connect):
        self.call("recommend_videos", videos=[PICK])
        with self.db.connect() as db:
            db.execute("UPDATE items SET next_refresh=unixepoch()+3600,metadata_status='ready'")
        tab = self.owner.get("/library").json()
        self.assertTrue(tab["settings"]["automatic"])
        self.assertFalse(tab["due"] or tab["manual"] or tab["active"])
        path = f"/items/{tab['items'][0]['id']}/thumbnail"
        self.assertEqual(
            self.owner.get(path, headers={"Authorization": "Bearer agent"}).status_code, 401
        )
        self.owner.patch("/settings", json={"automatic": False}).raise_for_status()
        self.assertEqual(self.owner.get(path).status_code, 204)
        connect.assert_not_called()
        self.owner.patch("/settings", json={"automatic": True}).raise_for_status()
        response = connect.return_value.getresponse.return_value
        response.status = 200
        response.getheader.return_value = "image/jpeg"
        response.read.return_value = b"jpeg"
        self.assertEqual(self.owner.get(path).content, b"jpeg")
        connect.return_value.request.assert_called_once_with("GET", "/vi/abcdefghijk/mqdefault.jpg")

    def test_pending_and_duplicate(self):
        self.call("recommend_videos", videos=[PICK])
        self.assertEqual(self.call("sample_preferences")["result"], [])
        self.owner.patch("/items/1", json={"rating": "dislike"}).raise_for_status()
        result = self.call("recommend_videos", videos=[dict(PICK, url=WATCH, title="Change")])
        self.assertFalse(result["result"][0]["inserted"])
        (row,) = self.call("lookup", url=VIDEO)["result"]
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
            result = self.rpc(
                "tools/call", name="recommend_videos", arguments={"videos": [PICK, invalid]}
            )
            self.assertTrue(result["isError"])
            self.assertEqual(self.db.items(), [])

    def test_balanced_sample(self):
        for rating, urls in [
            ("like", [VIDEO, WATCH, PAGE]),
            ("neutral", [PAGE + "2"]),
            ("dislike", [PAGE + "3"]),
        ]:
            self.owner.post("/items", json={"urls": urls, "rating": rating}).raise_for_status()
        self.assertEqual(len(self.db.items()), 4)
        rows = self.call("sample_preferences", limit=3)["result"]
        self.assertEqual({r["rating"] for r in rows}, {"like", "neutral", "dislike"})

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

    def test_metadata_cache_and_retry(self):
        self.call("recommend_videos", videos=[PICK])
        self.owner.patch("/items/1", json={"rating": "neutral"}).raise_for_status()
        info = {
            "id": "abcdefghijk",
            "title": "Publisher title",
            "channel": "Channel",
            "channel_id": "UC1",
            "description": "Content",
            "duration": 15,
            "categories": ["Music"],
            "tags": ["Piano"],
            "upload_date": "20240305",
            "language": "en",
            "thumbnail": "https://example.org/thumb",
            "view_count": 120,
        }
        with patch("metadata.run_bounded") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = json.dumps(info)
            self.assertTrue(metadata.process_one(self.db))
            self.assertIn("--skip-download", run.call_args.args[0])
            command = run.call_args.args[0]
            self.assertEqual(command[command.index("--js-runtimes") + 1], "node")
            self.assertFalse(metadata.process_one(self.db))
        (summary,) = self.call("sample_preferences")["result"]
        self.assertNotIn("description", summary["metadata"])
        saved = self.call("get_item", item_id=summary["id"])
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
            (row,) = self.db.items()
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
        (row,) = self.db.items()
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
            self.assertEqual(
                metadata.page_metadata(PAGE),
                {
                    "title": "A & B",
                    "description": "Details",
                    "author": "Author",
                    "published": "2025-05-01",
                },
            )
        with self.assertRaises(ValueError):
            metadata.page_metadata("http://127.0.0.1/article")

    def test_incompatible_database_is_untouched(self):
        import manage

        path = self.db.path.with_name("different.sqlite3")
        db = sqlite3.connect(path)
        with db:
            db.execute("CREATE TABLE items(id INTEGER PRIMARY KEY, url TEXT)")
            db.execute("INSERT INTO items VALUES(1, ?)", (VIDEO,))
        db.close()
        before = path.read_bytes()
        with self.assertRaisesRegex(ValueError, "YT_RECS_DB"):
            Library(path)
        self.owner.post("/items", json={"urls": [PAGE], "rating": "like"}).raise_for_status()
        with self.assertRaisesRegex(ValueError, "current schema"):
            manage.restore(self.db, path)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.db.items()[0]["url"], PAGE)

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
        (row,) = self.call("sample_preferences")["result"]
        self.assertEqual(row["rating"], "like")
        self.assertEqual(row["metadata"]["title"], "From worker")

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

    def test_search_sampling_and_corrected_metadata(self):
        group = self.call("create_group", name="Tech")
        self.owner.post(
            "/items",
            json={
                "urls": [VIDEO, PAGE],
                "rating": "like",
                "group_id": group["id"],
                "tags": ["routers"],
            },
        ).raise_for_status()
        self.owner.put(
            "/items/1/comment", json={"user_comment": "hands-on switching"}
        ).raise_for_status()
        self.owner.put(
            "/items/1/details",
            json={
                "title": "Lab",
                "corrections": {
                    "channel": "Example",
                    "description": "routing concepts",
                    "published": "2026-02-03",
                },
            },
        ).raise_for_status()
        self.owner.post(
            "/bulk", json={"action": "status", "value": "watched", "ids": [1]}
        ).raise_for_status()
        filters = {
            "rating": "like",
            "kind": "video",
            "channel": "example",
            "tag": "Routers",
            "group_id": 1,
            "since": "2026-02-03",
            "until": "2026-02-03",
            "date_field": "published",
            "status": "watched",
        }
        for query in ["lab", "switch", "routing", "example", "routers"]:
            (row,) = self.call("search_library", query=query, filters=filters)["result"]
            self.assertEqual(row["id"], 1)
        (row,) = self.call("sample_preferences", filters=filters)["result"]
        self.assertNotIn("description", row["metadata"])
        self.assertEqual(
            self.call("get_item", item_id=1)["metadata"]["description"], "routing concepts"
        )
        self.assertFalse(
            self.call("sample_preferences", filters=dict(filters, since="2026-03-01"))["result"]
        )
        self.owner.put("/items/1/comment", json={"user_comment": "revised"}).raise_for_status()
        self.assertFalse(self.call("search_library", query="switch")["result"])
        self.owner.delete("/items/1").raise_for_status()
        self.assertFalse(self.call("search_library", query="revised")["result"])

    def test_rules_and_named_access(self):
        from access import REMOTE_PORT
        from app import agent_app

        remote = self.enterContext(
            TestClient(agent_app(self.db), base_url=f"http://127.0.0.1:{REMOTE_PORT}")
        )
        credential = self.owner.post("/agents", json={"name": "Research"}).json()
        remote.headers.update(
            {
                "Authorization": "Bearer " + credential["token"],
                "Accept": "application/json, text/event-stream",
            }
        )
        self.assertEqual(remote.get("/library").status_code, 404)
        self.assertEqual(
            self.owner.delete(
                "/items/1", headers={"Authorization": remote.headers["Authorization"]}
            ).status_code,
            401,
        )
        self.agent = remote
        for kind, value, pref in [
            ("video", VIDEO, "exclude"),
            ("channel", "Avoid", "exclude"),
            ("topic", "politics", "exclude"),
            ("channel", "Good", "prefer"),
        ]:
            self.owner.post(
                "/rules", json={"kind": kind, "value": value, "preference": pref}
            ).raise_for_status()
        self.assertEqual(len(self.call("preferences")["result"]), 4)
        other = dict(PICK, url="https://youtu.be/abcdefghijK", channel="Good", channel_id="UCabc")
        for candidate in [
            PICK,
            dict(other, channel="Avoid"),
            dict(other, title="Politics today"),
            dict(other, topics=["politics"]),
        ]:
            self.assertIn("blocked", self.call("recommend_videos", videos=[candidate])["result"][0])
        self.assertTrue(self.call("recommend_videos", videos=[other])["result"][0]["inserted"])
        data = self.owner.get("/library").json()
        self.assertEqual(data["items"][0]["agent"], "Research")
        self.assertEqual(data["history"][0]["operation"], "recommend_videos")
        self.assertNotIn(credential["token"], json.dumps(data))
        self.owner.delete("/agents/1").raise_for_status()
        self.assertEqual(remote.post("/mcp", json={}).status_code, 401)

    def test_bulk_and_transfer(self):
        self.owner.post(
            "/items", json={"urls": [PAGE, VIDEO], "rating": "like", "tags": ["A", "B"]}
        ).raise_for_status()
        self.owner.post("/tags/merge", json={"old": "A", "new": "B"}).raise_for_status()
        self.owner.post("/groups", json={"name": "Old"}).raise_for_status()
        self.owner.put("/groups/1", json={"name": "New"}).raise_for_status()
        for action, params in [
            ("group", {"group_id": 1}),
            ("tag", {"tags": ["extra"]}),
            ("rate", {"value": "neutral"}),
        ]:
            self.owner.post(
                "/bulk", json={"ids": [1, 2], "action": action, **params}
            ).raise_for_status()
        self.owner.post("/rules", json={"kind": "topic", "value": "Gossip"}).raise_for_status()
        self.assertEqual(
            self.owner.post("/bulk", json={"ids": [1, 2, 99], "action": "delete"}).status_code, 400
        )
        for fmt in ("json", "csv"):
            data = self.owner.get("/export/" + fmt).text
            ids = [r["id"] for r in self.db.items()]
            self.owner.post("/bulk", json={"ids": ids, "action": "delete"}).raise_for_status()
            self.assertFalse(self.db.items())
            self.owner.post(
                "/import", json={"mode": "restore", "format": fmt, "text": data}
            ).raise_for_status()
            self.assertEqual(len(self.db.items()), 2)
            self.assertEqual(self.owner.get("/export/json").json()["groups"], ["New"])
            self.assertEqual(self.db.items()[0]["rating"], "neutral")
            self.assertEqual(self.db.items()[0]["tags"], ["B", "extra"])
            self.assertEqual(len(self.call("search_library", query="extra")["result"]), 2)
        bad = self.owner.get("/export/json").json()
        bad["items"][1]["url"] = "invalid"
        self.assertEqual(
            self.owner.post(
                "/import", json={"mode": "restore", "format": "json", "text": json.dumps(bad)}
            ).status_code,
            400,
        )
        self.assertEqual(len(self.db.items()), 2)

    def test_takeout_playlist_and_transcript(self):
        self.owner.post(
            "/import",
            json={
                "mode": "likes",
                "format": "csv",
                "text": "Video ID,Time Added\nabcdefghijk,2026",
            },
        ).raise_for_status()
        self.assertEqual(self.db.items()[0]["rating"], "like")
        with patch("transfer.run_bounded") as runner:
            runner.return_value.returncode = 0
            runner.return_value.stdout = (
                json.dumps({"id": "abcdefghijk", "title": "Duplicate"})
                + "\n"
                + json.dumps({"id": "12345678901", "title": "New"})
            )
            self.owner.post(
                "/playlist", json={"url": "https://www.youtube.com/playlist?list=PLxyz"}
            ).raise_for_status()
            self.assertEqual(len(self.db.items()), 2)
            self.assertEqual(self.db.items(url=VIDEO)[0]["rating"], "like")
            runner.return_value.stdout = "Specific caption content"
            self.owner.post("/items/1/transcript").raise_for_status()
        self.assertEqual(self.call("search_library", query="caption")["result"][0]["id"], 1)
        self.assertNotIn("transcript", self.call("lookup", url=VIDEO)["result"][0])
        self.assertEqual(self.call("get_item", item_id=1)["transcript"], "Specific caption content")

    def test_pause_and_inflight_refresh(self):
        self.owner.patch(
            "/settings", json={"automatic": False, "days": 3, "retry_hours": 2}
        ).raise_for_status()
        self.owner.post("/items", json={"urls": [PAGE], "rating": "like"}).raise_for_status()
        self.assertFalse(metadata.process_one(self.db))
        self.owner.post("/items/1/refresh").raise_for_status()

        def newer(item):
            self.owner.post("/items/1/refresh").raise_for_status()
            self.owner.post("/items/1/refresh").raise_for_status()
            raise TimeoutError

        with patch("metadata.fetch", side_effect=newer):
            self.assertTrue(metadata.process_one(self.db))
        self.assertEqual(self.db.items()[0]["metadata_status"], "queued")
        with patch("metadata.fetch", side_effect=TimeoutError):
            self.assertTrue(metadata.process_one(self.db))
        self.assertIn("Timeout", self.db.items()[0]["failure"])
        self.assertEqual(self.owner.post("/retry").json()["queued"], 1)
        with patch("metadata.fetch", return_value={"title": "Updated"}):
            self.assertTrue(metadata.process_one(self.db))
        self.assertEqual(self.db.items()[0]["metadata_status"], "ready")

    def test_worker_finishes_before_shutdown(self):
        from threading import Thread

        self.owner.post("/items", json={"urls": [VIDEO], "rating": "like"}).raise_for_status()
        started, release, closed = Event(), Event(), Event()

        def blocked(item):
            started.set()
            release.wait(5)
            return {"title": "Finished"}

        def lifecycle():
            with self.owner:
                started.wait(3)
            closed.set()

        with patch("metadata.fetch", side_effect=blocked):
            thread = Thread(target=lifecycle)
            thread.start()
            try:
                self.assertTrue(started.wait(3))
                self.assertFalse(closed.wait(1.2))
            finally:
                release.set()
                thread.join(4)
            self.assertTrue(closed.is_set())
            self.assertEqual(self.db.items()[0]["metadata"]["title"], "Finished")

    def test_snapshot_and_tunnel(self):
        import manage
        from access import OWNER_PORT, REMOTE_PORT

        path = self.db.path.with_suffix(".backup")
        self.owner.post("/items", json={"urls": [VIDEO], "rating": "like"}).raise_for_status()
        self.owner.post("/agents", json={"name": "Old"}).raise_for_status()
        manage.backup(self.db, path)
        self.owner.delete("/items/1").raise_for_status()
        manage.restore(self.db, path)
        self.assertEqual(self.db.items()[0]["rating"], "like")
        self.assertEqual(self.owner.get("/library").json()["agents"], [])
        config = manage.tunnel("mcp.example.org", "a" * 36, path)
        self.assertEqual(config["ingress"][0]["path"], "^/mcp$")
        self.assertEqual(config["ingress"][0]["service"], f"http://127.0.0.1:{REMOTE_PORT}")
        self.assertNotIn(str(OWNER_PORT), json.dumps(config))

    def test_article_fallback(self):
        import socket
        from unittest.mock import Mock
        from urllib.parse import urlsplit

        addresses = [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:4700:4700::1111", 80, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 80)),
        ]
        first, second = Mock(), Mock()
        first.connect.side_effect = OSError("IPv6 unavailable")
        with (
            patch("metadata.socket.getaddrinfo", return_value=addresses),
            patch("metadata.socket.socket", side_effect=[first, second]),
        ):
            conn = metadata.public_connection(urlsplit("http://example.org/"))
            conn.connect()
            first.close.assert_called_once()
            second.connect.assert_called_once_with(addresses[1][-1])
            conn.close()

    def test_manual_refresh_archive_with_automatic_requests_paused(self):
        self.owner.patch(
            "/settings", json={"automatic": False, "days": 7, "retry_hours": 24}
        ).raise_for_status()
        self.owner.post("/items", json={"urls": [PAGE, VIDEO], "rating": "like"}).raise_for_status()
        self.owner.post("/items/1/refresh").raise_for_status()
        exports = {fmt: self.owner.get("/export/" + fmt).text for fmt in ("json", "csv")}
        for fmt, text in exports.items():
            with self.subTest(fmt=fmt):
                self.owner.post(
                    "/import", json={"mode": "restore", "format": fmt, "text": text}
                ).raise_for_status()
                with patch("metadata.fetch", return_value={"title": "Manual"}) as fetch:
                    self.assertTrue(metadata.process_one(self.db))
                    self.assertEqual(fetch.call_args.args[0]["url"], PAGE)
                    self.assertFalse(metadata.process_one(self.db))

    def test_failed_credential_cleanup_does_not_publish_snapshot(self):
        import manage

        path = self.db.path.with_suffix(".backup")
        self.owner.post("/agents", json={"name": "Retired"}).raise_for_status()
        manage.backup(self.db, path)
        self.owner.delete("/agents/1").raise_for_status()
        self.owner.post("/items", json={"urls": [VIDEO], "rating": "like"}).raise_for_status()
        snapshot = sqlite3.connect(path)
        with snapshot:
            snapshot.execute("""CREATE TRIGGER stop_cleanup BEFORE DELETE ON credentials
                BEGIN SELECT RAISE(ABORT,'interrupted cleanup'); END""")
        snapshot.close()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "interrupted cleanup"):
            manage.restore(self.db, path)
        self.assertEqual(self.owner.get("/library").json()["agents"], [])
        self.assertEqual(self.db.items()[0]["rating"], "like")

    def test_normalized_topic_exclusions(self):
        self.owner.post(
            "/rules", json={"kind": "topic", "value": "Café science"}
        ).raise_for_status()
        for fields in [
            {"topics": ["Cafe\u0301   science"]},
            {"title": "CAFÉ   SCIENCE lab"},
            {"reason": "More Cafe\u0301\tscience"},
        ]:
            with self.subTest(fields=fields):
                result = self.call("recommend_videos", videos=[dict(PICK, **fields)])["result"][0]
                self.assertEqual(result.get("blocked"), "Excluded topic")
        self.assertEqual(self.db.items(), [])

    def test_interval_edit_does_not_change_automatic_setting(self):
        self.owner.patch(
            "/settings", json={"automatic": False, "days": 6, "retry_hours": 24}
        ).raise_for_status()
        self.owner.patch("/settings", json={"retry_hours": 9}).raise_for_status()
        settings = self.owner.get("/library").json()["settings"]
        self.assertEqual(
            (settings["automatic"], settings["days"], settings["retry_hours"]), (0, 6, 9)
        )

    def test_invalid_archive_creation_date_is_atomic(self):
        self.owner.post("/items", json={"urls": [PAGE], "rating": "like"}).raise_for_status()
        archive = self.owner.get("/export/json").json()
        archive["items"][0]["created"] = "2026-02-31 04:05:06"
        response = self.owner.post(
            "/import", json={"mode": "restore", "format": "json", "text": json.dumps(archive)}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.db.items()[0]["id"], 1)
