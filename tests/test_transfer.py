import json
import sqlite3
from unittest.mock import patch

import metadata
from library import Library
from tests.support import PAGE, VIDEO, LibraryCase


class TransferTests(LibraryCase):
    def test_incompatible_database_is_untouched(self):
        import manage

        path = self.db.path.with_name("different.sqlite3")
        path.touch(mode=0o600, exist_ok=False)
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

    def test_direct_csv_import_decodes_array_tags(self):
        body = dict(format="csv", text='url,tags\nhttps://example.org/test,"[""Alpha"",""Beta""]"')
        self.owner.post("/import", json=body).raise_for_status()
        self.assertEqual(self.db.items()[0]["tags"], ["Alpha", "Beta"])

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

    def test_publisher_stats_round_trip_separately_from_owner_feedback(self):
        self.owner.post("/items", json={"urls": [VIDEO], "rating": "dislike"}).raise_for_status()
        stats = {
            "like_count": 300,
            "comment_count": 0,
            "channel_follower_count": 100,
            "license": "Creative Commons",
            "uploader_id": "@studio",
        }
        with patch("metadata.fetch", return_value=stats):
            self.assertTrue(metadata.process_one(self.db))
        for fmt in ("json", "csv"):
            data = self.owner.get("/export/" + fmt).text
            self.owner.post(
                "/import", json={"mode": "restore", "format": fmt, "text": data}
            ).raise_for_status()
            (row,) = self.db.items()
            self.assertEqual(row["metadata"], stats)
            self.assertEqual(row["rating"], "dislike")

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

    def test_caption_language_codes_are_validated_before_fetch(self):
        self.owner.post("/items", json={"urls": [VIDEO], "rating": None}).raise_for_status()
        with patch("transfer.run_bounded") as runner:
            runner.return_value.returncode = 0
            for language in (
                "en",
                "pt-BR",
                "es-419",
                "zh-Hant-TW",
                "en-x-test",
                "en-u-ca-gregory",
                "en-a-foo-b-bar",
                "EN-x-A",
                "x-private",
                "i-klingon",
            ):
                with self.subTest(language=language):
                    runner.return_value.stdout = f"Captions for {language}"
                    self.owner.post(
                        "/items/1/transcript", params={"language": language}
                    ).raise_for_status()
                    self.assertEqual(runner.call_args.args[0][-1], language)
                    self.assertEqual(
                        self.owner.get("/items/1/transcript").json()["text"],
                        f"Captions for {language}",
                    )
            runner.reset_mock()
            for language in (
                "",
                "-en",
                "en-",
                "en--US",
                "en_419",
                "123",
                "en-!",
                "en-1234567890123456789",
                "en-x",
                "en-u",
                "en-u-x-test",
                "en-a-foo-b",
                "x",
                "en-x-",
                "en-KK",
            ):
                with self.subTest(language=language):
                    self.assertEqual(
                        self.owner.post(
                            "/items/1/transcript", params={"language": language}
                        ).status_code,
                        400,
                    )
            runner.assert_not_called()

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

    def test_invalid_archive_creation_date_is_atomic(self):
        self.owner.post("/items", json={"urls": [PAGE], "rating": "like"}).raise_for_status()
        archive = self.owner.get("/export/json").json()
        archive["items"][0]["created"] = "2026-02-31 04:05:06"
        response = self.owner.post(
            "/import", json={"mode": "restore", "format": "json", "text": json.dumps(archive)}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.db.items()[0]["id"], 1)

    def test_restore_validates_same_corrections_as_editor(self):
        self.owner.post("/items", json={"urls": [VIDEO], "rating": "like"}).raise_for_status()
        data = self.owner.get("/export/json").json()
        for bad in ({"duration_seconds": 1.1}, {"description": True}, {"unexpected": "extra"}):
            data["items"][0]["corrections"] = bad
            self.assertEqual(
                self.owner.put(
                    "/items/1/details", json={"title": "", "corrections": bad}
                ).status_code,
                400,
            )
            self.assertEqual(
                self.owner.post(
                    "/import", json={"mode": "restore", "format": "json", "text": json.dumps(data)}
                ).status_code,
                400,
            )
            self.assertEqual(self.db.items()[0]["corrections"], {})

    def test_large_csv_field_and_offline_archives(self):
        import transfer

        self.owner.post("/items", json={"urls": [VIDEO], "rating": "like"}).raise_for_status()
        text = "x" * (17 * 1024 * 1024)
        self.db.owner_change("UPDATE items SET transcript=? WHERE id=1", (text,))
        archive = transfer.snapshot(self.db)
        csv = transfer.csv_archive(archive)
        transfer.apply_archive(self.db, transfer.Transfer(format="csv", text=csv, mode="restore"))
        self.assertEqual(self.db.items()[0]["transcript"], text)
        del csv
        entry = archive["items"][0]
        archive["items"] = [dict(entry, url=f"https://youtu.be/abcdefghij{i}") for i in range(3)]
        archive["count"] = 3
        for fmt in ("json", "csv"):
            path = self.db.path.with_suffix("." + fmt)
            path.write_text(json.dumps(archive) if fmt == "json" else transfer.csv_archive(archive))
            self.assertGreater(path.stat().st_size, transfer.WEB_LIMIT)
            self.assertEqual(transfer.restore_file(self.db, path)["added"], 3)
            with self.db.connect() as db:
                self.assertEqual(
                    db.execute("SELECT sum(length(transcript)) FROM items").fetchone()[0],
                    3 * len(text),
                )
            path.unlink()
