import json
from threading import Event
from unittest.mock import patch

import metadata
from tests.support import PAGE, PICK, VIDEO, LibraryCase


class MetadataTests(LibraryCase):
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

    def test_interval_edit_does_not_change_automatic_setting(self):
        self.owner.patch(
            "/settings", json={"automatic": False, "days": 6, "retry_hours": 24}
        ).raise_for_status()
        self.owner.patch("/settings", json={"retry_hours": 9}).raise_for_status()
        settings = self.owner.get("/library").json()["settings"]
        self.assertEqual(
            (settings["automatic"], settings["days"], settings["retry_hours"]), (0, 6, 9)
        )

    def test_expired_claim_recovery_and_late_worker(self):
        self.owner.post("/items", json={"urls": [VIDEO], "rating": "like"}).raise_for_status()

        def slow_fetch(item):
            with self.db.transaction() as db:
                db.execute("UPDATE runtime SET claim_until=0")
            with patch("metadata.fetch", return_value={"title": "current"}):
                self.assertTrue(metadata.process_one(self.db))
            return {"title": "late"}

        with patch("metadata.fetch", side_effect=slow_fetch):
            self.assertTrue(metadata.process_one(self.db))
        self.assertEqual(self.db.items()[0]["metadata"]["title"], "current")
        self.assertFalse(self.owner.get("/queue").json()["active"])

    def test_traceback_classification(self):
        self.assertIn(
            "Dependency",
            metadata.failure(
                ValueError("/home/network/yt-recs/.venv/bin/python: No module named yt_dlp")
            ),
        )
        self.assertIn(
            "Extraction", metadata.failure(ValueError("in <module>\nValueError: Expected HTML"))
        )
        self.assertIn(
            "Dependency",
            metadata.failure(ValueError("ModuleNotFoundError: No module named yt_dlp")),
        )

    def test_completion_retries_persistence_after_pause(self):
        import sqlite3

        self.owner.post("/items", json={"urls": [VIDEO], "rating": "like"}).raise_for_status()
        complete = metadata.complete
        calls = []

        def busy(*args):
            calls.append(args)
            if len(calls) == 1:
                self.owner.patch("/settings", json={"automatic": False}).raise_for_status()
                exc = sqlite3.OperationalError("database is locked")
                exc.sqlite_errorcode = sqlite3.SQLITE_BUSY
                raise exc
            return complete(*args)

        with (
            patch("metadata.complete", side_effect=busy),
            patch("metadata.fetch", return_value={"title": "recovered"}) as fetch,
        ):
            self.assertTrue(metadata.process_one(self.db))
        fetch.assert_called_once()
        self.assertEqual(len(calls), 2)
        self.assertIsNone(self.owner.get("/queue").json()["active"])
        self.assertEqual(self.db.items()[0]["metadata"]["title"], "recovered")

    def test_worker_retries_first_claim(self):
        import sqlite3
        from unittest.mock import Mock

        stop = Mock()
        stop.is_set.side_effect = [False, False, True]
        with (
            self.assertLogs("metadata", level="ERROR"),
            patch(
                "metadata.process_one", side_effect=[sqlite3.OperationalError("busy"), False]
            ) as process,
        ):
            metadata.worker(self.db, stop)
        self.assertEqual(process.call_count, 2)
        self.assertEqual(stop.wait.call_count, 2)

    @patch("http.client.HTTPSConnection")
    def test_thumbnail_transient_failure_is_distinct_from_ineligible(self, connect):
        self.call("recommend_videos", videos=[PICK])
        response = connect.return_value.getresponse.return_value
        for status in (429, 503):
            response.status = status
            self.assertEqual(self.owner.get("/items/1/thumbnail").status_code, 503)
        response.status = 404
        self.assertEqual(self.owner.get("/items/1/thumbnail").status_code, 204)
        connect.return_value.request.side_effect = TimeoutError
        self.assertEqual(self.owner.get("/items/1/thumbnail").status_code, 503)
        self.owner.patch("/settings", json={"automatic": False}).raise_for_status()
        self.assertEqual(self.owner.get("/items/1/thumbnail").status_code, 204)
        self.assertEqual(connect.call_count, 4)
