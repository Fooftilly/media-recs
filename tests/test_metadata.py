import json
import subprocess
import time
from threading import Event
from unittest.mock import patch

import metadata
from library import Library
from tests.support import PAGE, PICK, VIDEO, LibraryCase


class MetadataTests(LibraryCase):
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
            "uploader": "Piano Studio",
            "uploader_id": "@piano",
            "like_count": 12,
            "comment_count": 0,
            "channel_follower_count": 321,
            "availability": "public",
            "license": "Creative Commons",
            "live_status": "was_live",
            "formats": [{"url": "not-for-storage"}],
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
        self.assertEqual(saved["metadata"]["author"], "Piano Studio")
        self.assertNotIn("formats", saved["metadata"])
        for key in (
            "like_count",
            "comment_count",
            "channel_follower_count",
            "uploader_id",
            "license",
            "live_status",
            "availability",
        ):
            self.assertEqual(saved["metadata"][key], info[key])
            self.assertNotIn(key, summary["metadata"])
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

    def test_owner_sees_updated_defaults_only_for_overrides(self):
        self.owner.post("/items", json={"urls": [VIDEO], "rating": "like"}).raise_for_status()
        with patch("metadata.fetch", return_value={"title": "First", "duration_seconds": 0}):
            self.assertTrue(metadata.process_one(self.db))
        row = self.owner.get("/library").json()["items"][0]
        self.assertNotIn("defaults", row)
        overrides = {"title": "My correction", "duration_seconds": 12, "channel": "Manually named"}
        self.owner.put(
            "/items/1/details",
            json={"title": "Local", "corrections": overrides, "edit_version": row["edit_version"]},
        ).raise_for_status()
        self.owner.post("/items/1/refresh").raise_for_status()
        with patch(
            "metadata.fetch",
            return_value={"title": "Updated", "duration_seconds": 0, "description": "Notes"},
        ):
            self.assertTrue(metadata.process_one(self.db))
        edited = self.owner.get("/page").json()["items"][0]
        self.assertEqual(
            edited["defaults"], {"title": "Updated", "duration_seconds": 0, "channel": None}
        )
        self.assertEqual(edited["metadata"]["title"], "My correction")
        self.assertEqual(edited["title"], "Local")
        self.assertNotIn("defaults", self.call("get_item", item_id=1))
        self.owner.put(
            "/items/1/details",
            json={"title": "", "corrections": {}, "edit_version": edited["edit_version"]},
        ).raise_for_status()
        self.assertEqual(self.db.items()[0]["metadata"]["title"], "Updated")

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
                    "thumbnail": None,
                },
            )
            for tag, expected in (
                (
                    'property="og:image" content="/a.png?x=1&amp;y=2"',
                    "https://example.org/a.png?x=1&y=2",
                ),
                (
                    'property="og:image:url" content="//cdn.example.org/a"',
                    "https://cdn.example.org/a",
                ),
                ('name="twitter:image" content="http://a.example/b"', "http://a.example/b"),
                ('property="og:image" content="data:image/png;base64,AAAA"', None),
                ('property="og:image" content="javascript:alert(1)"', None),
                ('property="og:image" content="https://u:p@example.org/a"', None),
            ):
                response.read.return_value = f"<title>A</title><meta {tag}>".encode()
                self.assertEqual(metadata.page_metadata(PAGE)["thumbnail"], expected)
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

    def add_videos(self, count):
        urls = [f"https://youtu.be/{n:011d}" for n in range(count)]
        self.owner.post("/items", json={"urls": urls}).raise_for_status()

    def limited(self, message="ERROR: HTTP Error 429: Too Many Requests"):
        def fetch(item):
            if item["youtube_id"]:
                raise ValueError(message)
            return {"title": "Page"}

        return patch("metadata.fetch", side_effect=fetch)

    def end_pause(self):
        """Shift every attempt and deadline as if the longest pause had passed."""
        with self.db.transaction() as db:
            db.execute(
                """UPDATE items SET last_attempt=last_attempt-shift,next_refresh=next_refresh-shift
                FROM (SELECT max(next_refresh)-unixepoch()+1 AS shift FROM items WHERE failure=?)
                WHERE last_attempt IS NOT NULL""",
                (metadata.RATE_LIMITED,),
            )

    def pause(self):
        return self.owner.get("/queue").json()["paused"]

    def test_rate_limit_pauses_only_its_source_and_survives_restart(self):
        self.add_videos(5)
        self.owner.post("/items", json={"urls": [PAGE]}).raise_for_status()
        with self.limited() as fetch:
            self.assertTrue(metadata.process_one(self.db))
            self.assertTrue(metadata.process_one(self.db))
            self.assertFalse(metadata.process_one(self.db))
            self.assertEqual(fetch.call_count, 2)
            restarted = Library(self.db.path)
            self.assertFalse(metadata.process_one(restarted))
            self.assertEqual(fetch.call_count, 2)
        queue = self.owner.get("/queue").json()
        self.assertEqual(queue["queue"], {"failed": 1, "queued": 4, "ready": 1})
        self.assertEqual(list(queue["paused"]), ["youtube.com"])
        self.assertAlmostEqual(queue["paused"]["youtube.com"], time.time() + 3600, delta=30)
        # Changing the ordinary retry interval does not shorten a pause.
        self.owner.patch("/settings", json={"retry_hours": 1, "days": 1}).raise_for_status()
        self.assertEqual(self.pause(), queue["paused"])

        self.end_pause()
        self.assertEqual(self.pause(), {})
        with patch("metadata.fetch", return_value={"title": "Video"}) as fetch:
            while metadata.process_one(self.db):
                pass
        self.assertEqual(fetch.call_count, 5)
        self.assertEqual(self.owner.get("/queue").json()["queue"], {"ready": 6})

    def test_repeated_rate_limits_back_off_until_a_lookup_succeeds(self):
        self.add_videos(8)
        lengths = []
        with self.limited():
            for _ in range(7):
                self.assertTrue(metadata.process_one(self.db))
                lengths.append(round((self.pause()["youtube.com"] - time.time()) / 3600))
                self.end_pause()
        self.assertEqual(lengths, [1, 2, 4, 8, 16, 24, 24])
        with self.db.transaction() as db:
            db.execute("UPDATE items SET last_attempt=last_attempt-5 WHERE last_attempt>0")
        with patch("metadata.fetch", return_value={"title": "Video"}):
            self.assertTrue(metadata.process_one(self.db))
        with self.limited():
            self.assertTrue(metadata.process_one(self.db))
        self.assertAlmostEqual(self.pause()["youtube.com"], time.time() + 3600, delta=30)

    def test_retry_ends_a_pause_but_stops_at_the_next_rate_limit(self):
        self.add_videos(3)
        with self.limited() as fetch:
            metadata.process_one(self.db)
            self.owner.post("/items/2/refresh").raise_for_status()
            self.assertFalse(metadata.process_one(self.db))
            self.owner.post("/retry").raise_for_status()
            self.assertEqual(self.pause(), {})
            self.assertTrue(metadata.process_one(self.db))
            self.assertFalse(metadata.process_one(self.db))
        self.assertEqual(fetch.call_count, 2)

    def test_rate_limit_classification(self):
        for text in (
            "ERROR: unable to download: HTTP Error 429: Too Many Requests",
            "ERROR: [youtube] x: Sign in to confirm you\u2019re not a bot.",
            "ValueError: HTTP 429",
            self.SESSION_LIMIT,
            "ERROR: [youtube] x: Video unavailable. " + self.SESSION_LIMIT,
            "ERROR: [youtube] x: YouTube is requiring a captcha challenge before playback",
        ):
            self.assertEqual(metadata.failure(ValueError(text)), metadata.RATE_LIMITED)
        self.assertIn("Access", metadata.failure(ValueError("Sign in to confirm your age")))
        self.assertIn("Extraction", metadata.failure(ValueError("[youtube] a429b-42900: Failed")))

    SESSION_LIMIT = (
        "This content isn't available, try again later. The current session has been "
        "rate-limited by YouTube for up to an hour. It is recommended to use `-t sleep`"
    )

    def test_session_limit_pauses_working_videos(self):
        self.add_videos(3)
        for prefix in ("", "Video unavailable. "):
            text = "ERROR: [youtube] x: " + prefix + self.SESSION_LIMIT
            result = subprocess.CompletedProcess([], 1, "", text)
            with self.subTest(prefix=prefix), patch("metadata.run_bounded", return_value=result):
                with self.assertRaises(ValueError) as caught:
                    metadata.video_metadata("abcdefghijk")
                self.assertNotIsInstance(caught.exception, metadata.Unavailable)
        with patch("metadata.run_bounded", return_value=result) as run:
            self.assertTrue(metadata.process_one(self.db))
            self.assertFalse(metadata.process_one(self.db))
        run.assert_called_once()
        self.assertEqual(list(self.pause()), ["youtube.com"])
        removed = subprocess.CompletedProcess([], 1, "", "ERROR: [youtube] x: Video unavailable")
        with (
            patch("metadata.run_bounded", return_value=removed),
            self.assertRaises(metadata.Unavailable),
        ):
            metadata.video_metadata("abcdefghijk")

    def page(self, body, charset=None, status=200):
        with patch("metadata.public_connection") as connect:
            response = connect.return_value.getresponse.return_value.__enter__.return_value
            response.status = status
            response.headers.get_content_type.return_value = "text/html"
            response.headers.get_content_charset.return_value = charset
            response.read.return_value = body
            return metadata.page_metadata(PAGE)

    def test_page_rate_limit_is_recognized(self):
        with self.assertRaises(ValueError) as caught:
            self.page(b"", status=429)
        self.assertEqual(metadata.failure(caught.exception), metadata.RATE_LIMITED)

    def test_page_charset_sources_and_priority(self):
        title = "Živa reč"
        text = "<title>" + title + "</title>"
        meta = "<meta charset=windows-1250>"
        legacy = '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=windows-1250">'
        for name, body, header in (
            ("meta", (meta + text).encode("cp1250"), None),
            ("legacy meta", (legacy + text).encode("cp1250"), None),
            ("header first", (meta + text).encode(), "utf-8"),
            ("header only", text.encode("cp1250"), "windows-1250"),
            ("no declaration", text.encode(), None),
            ("invalid meta", ("<meta charset='no-such'>" + text).encode(), None),
            ("not a text codec", ("<meta charset=hex>" + text).encode(), None),
            ("wide declaration", ("<meta charset=utf-16>" + text).encode(), None),
            ("invalid header", text.encode(), "no-such"),
            ("commented", ("<!-- " + meta + " -->" + text).encode(), None),
            ("utf-8 mark", b"\xef\xbb\xbf" + (meta + text).encode(), None),
            ("utf-16 mark", text.encode("utf-16"), None),
        ):
            with self.subTest(name):
                self.assertEqual(self.page(body, header)["title"], title)

    def test_only_the_document_title_is_saved(self):
        icons = "<svg><title>Facebook</title><g></g></svg><svg><title>Share icon</title></svg>"
        page = "<title>My article</title>"
        self.assertEqual(self.page((page + icons).encode())["title"], "My article")
        self.assertEqual(self.page((icons + page).encode())["title"], "My article")
        self.assertEqual(self.page((page + "<title>Two</title>").encode())["title"], "My article")
        social = '<meta property="og:title" content="Social">'
        self.assertEqual(self.page((page + icons + social).encode())["title"], "Social")
