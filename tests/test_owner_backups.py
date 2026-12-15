import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import launch_guard
import manage
import owner_backups
from tests.support import PAGE, VIDEO, LibraryCase


class OwnerBackupTests(LibraryCase):
    def create(self):
        response = self.owner.post("/backups")
        response.raise_for_status()
        return response.json()

    def test_full_round_trip_and_preview(self):
        self.owner.post("/items", json={"urls": [VIDEO, PAGE]}).raise_for_status()
        self.owner.post("/agents", json={"name": "Reader"}).raise_for_status()
        self.owner.post("/companion/keys", json={"name": "Browser"}).raise_for_status()
        with self.db.transaction() as db:
            db.executemany("INSERT INTO watch_later VALUES(?,?)", [(1, 2), (2, 1)])
            db.execute("INSERT INTO playback VALUES(1,44,2)")
            db.execute(
                "INSERT INTO history(agent,operation,outcome) VALUES('Reader','sample','ok')"
            )
            db.executemany(
                "INSERT INTO saved_views(name,kind,spec) VALUES(?,?,'{}')",
                [("Study", "smart"), ("Recent", "search")],
            )
        saved = self.create()
        file = Path(saved["path"])
        self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(file.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.owner.get("/backups").json()[0]["path"], str(file))
        self.owner.delete("/items/1").raise_for_status()
        preview = self.owner.post(f"/backups/{file.name}/preview").json()
        self.assertEqual(
            [preview[k] for k in ("items", "queued", "history", "views")], [2, 2, 1, 2]
        )
        self.assertIn("--replace", preview["restore"])
        cli = subprocess.run(
            [sys.executable, "manage.py", "preview-restore", file],
            env={**os.environ, "YT_RECS_DB": str(self.db.path)},
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertIn("Compatible", cli.stdout)
        self.assertEqual(len(self.db.items()), 1)
        with self.db.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM credentials").fetchone()[0], 2)
        manage.restore(self.db, file)
        with self.db.connect() as db:
            self.assertEqual(
                [r[0] for r in db.execute("SELECT item_id FROM watch_later ORDER BY position")],
                [2, 1],
            )
            self.assertEqual(db.execute("SELECT seconds FROM playback").fetchone()[0], 44)
            for table, n in [
                ("credentials", 0),
                ("browser_grants", 0),
                ("saved_views", 2),
                ("history", 1),
            ]:
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], n)

    def test_owner_only_and_no_live_restore(self):
        key = self.owner.post("/companion/keys", json={"name": "Browser"}).json()["token"]
        for token in ("agent", key, ""):
            for method, path in [
                ("GET", "/backups"),
                ("POST", "/backups"),
                ("POST", "/backups/manual-123.sqlite3/preview"),
                ("POST", "/import/preview"),
            ]:
                self.assertEqual(
                    self.owner.request(
                        method, path, headers={"Authorization": "Bearer " + token}
                    ).status_code,
                    401,
                )
        self.assertEqual(self.agent.post("/backups").status_code, 404)
        self.assertEqual(self.owner.post("/backups/x/restore").status_code, 404)
        self.assertEqual(self.owner.post("/backups/test.sqlite3/preview").status_code, 400)
        self.assertEqual(self.owner.get("/backups").json(), [])

    def test_failures_are_bounded_and_leave_no_partial_copy(self):
        for field in ("MAX_BYTES", "MAX_SECONDS"):
            with patch.object(owner_backups, field, 0):
                self.assertEqual(self.owner.post("/backups").status_code, 400)
        with patch("manage.verify_snapshot", side_effect=ValueError("Invalid backup.")):
            self.assertEqual(self.owner.post("/backups").status_code, 400)
        self.assertEqual(self.owner.get("/backups").json(), [])
        file = Path(self.create()["path"])
        with launch_guard.directory_lock(file.parent):
            self.assertEqual(self.owner.post("/backups").status_code, 409)
        with patch.object(owner_backups, "MAX_COPIES", 1):
            self.assertEqual(self.owner.post("/backups").status_code, 400)
        self.assertEqual(list(file.parent.iterdir()), [file])

    def test_rejected_sources_leave_current_database_intact(self):
        self.owner.post("/items", json={"urls": [PAGE]}).raise_for_status()
        file = Path(self.create()["path"])
        preview = "/backups/" + file.name + "/preview"
        file.chmod(0o644)
        self.assertEqual(self.owner.post(preview).status_code, 400)
        with self.assertRaises(PermissionError):
            manage.restore(self.db, file)
        file.unlink()
        file.symlink_to(self.db.path)
        self.assertEqual(self.owner.post(preview).status_code, 400)
        file.unlink()
        file.write_bytes(b"invalid")
        file.chmod(0o600)
        self.assertEqual(self.owner.post(preview).status_code, 400)
        with self.assertRaises(sqlite3.DatabaseError):
            manage.restore(self.db, file)
        self.assertEqual(self.db.items()[0]["url"], PAGE)

    def test_invalid_cli_restore_does_not_create_a_destination(self):
        source = self.db.path.with_name("bad.sqlite3")
        source.touch(mode=0o600)
        target = self.db.path.with_name("missing.sqlite3")
        result = subprocess.run(
            [sys.executable, "manage.py", "restore", source, "--replace"],
            env={**os.environ, "YT_RECS_DB": str(target)},
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("current schema", result.stderr)
        self.assertFalse(target.exists())

    def test_portable_preview_checks_records_without_writing(self):
        for fmt in ("json", "csv"):
            text = self.owner.get("/export/" + fmt).text
            self.owner.post("/items", json={"urls": [PAGE]}).raise_for_status()
            data = {"mode": "restore", "format": fmt, "text": text}
            self.assertEqual(self.owner.post("/import/preview", json=data).json()["items"], 0)
            data["text"] = "{}"
            self.assertEqual(self.owner.post("/import/preview", json=data).status_code, 400)
            self.assertEqual(self.db.items()[0]["url"], PAGE)
            self.owner.delete("/items/" + str(self.db.items()[0]["id"])).raise_for_status()
