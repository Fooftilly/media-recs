import os
import runpy
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import launch_guard as guard
import library
from library import Library


def run_direct():
    """Run the real entry point and database setup without starting a listener."""
    sys.argv = sys.argv[1:]
    runner = "mcp.server.MCPServer.run" if sys.argv[0] == "agents.py" else "uvicorn.run"
    with (
        patch(runner) as serve,
        patch("library.prepare_database", wraps=library.prepare_database) as prepare,
    ):
        runpy.run_path(sys.argv[0], run_name="__main__")
        serve.assert_called_once()
        print(prepare.call_args.args[0])


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(self.folder)))
        os.environ.pop("YT_RECS_DB", None)
        self.path = self.folder / "custom.sqlite3"
        Library(self.path)

    def test_snapshot_retention_and_stop_on_incompatible_target(self):
        for _ in range(3):
            guard.before_update(self.path, 2, Path("schema.version").read_text())
        folder = next(self.folder.glob(".yt-recs-backups-*"))
        self.assertEqual(len(list(folder.iterdir())), 2)
        keep = folder / "manual.sqlite3"
        keep.touch()
        with self.assertRaisesRegex(ValueError, "Incoming"):
            guard.before_update(self.path, 1, "new")
        self.assertEqual(len(list(folder.iterdir())), 2)
        self.assertTrue(keep.exists())
        (last,) = folder.glob("update-*")
        with self.assertRaisesRegex(ValueError, "Incoming"):
            guard.before_update(self.path, 1, "other")
        self.assertFalse(last.exists())
        self.assertEqual(len(list(folder.iterdir())), 2)
        guard.before_update(self.path, 1, Path("schema.version").read_text())
        self.assertTrue(keep.exists())
        (path,) = folder.glob("update-*")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM items").fetchone()[0], 0)

    def remember_library(self):
        args = Namespace(
            database=self.path, remember=True, chatgpt=False, offline=False, keep_backups=None
        )
        guard.preferences(args)[2]()
        os.environ.pop("YT_RECS_DB")

    def test_maintenance_uses_remembered_library(self):
        self.remember_library()
        snapshot = self.folder / "snapshot.sqlite3"
        with Library(self.path).connect() as db:
            db.execute("INSERT INTO topics(name) VALUES('original')")
        subprocess.run([sys.executable, "manage.py", "backup", snapshot], check=True)
        with Library(self.path).connect() as db:
            db.execute("UPDATE topics SET name='changed'")
        subprocess.run([sys.executable, "manage.py", "restore", snapshot, "--replace"], check=True)
        (before,) = self.folder.glob("custom.sqlite3.before-restore-*.sqlite3")
        for path, value in ((self.path, "original"), (before, "changed")):
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT name FROM topics").fetchall(), [(value,)])
        self.assertFalse((self.folder / ".yt-recs/library.sqlite3").exists())

    def test_direct_servers_use_remembered_library(self):
        self.remember_library()

        def launch(*command):
            code = "from tests.test_launch_guard import run_direct; run_direct()"
            return subprocess.run(
                [sys.executable, "-c", code, *command], capture_output=True, text=True, timeout=20
            )

        commands = [("app.py",), ("app.py", "mcp"), ("app.py", "remote"), ("agents.py",)]
        for command in commands:
            with self.subTest(command=command):
                result = launch(*command)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines()[-1], str(self.path))

        self.path.unlink()
        for command in commands:
            with self.subTest(command=command, missing=True):
                result = launch(*command)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Saved library missing", result.stderr)
        self.assertFalse(self.path.exists())
        self.assertFalse((self.folder / ".yt-recs/library.sqlite3").exists())

        override = self.folder / "override.sqlite3"
        os.environ["YT_RECS_DB"] = str(override)
        result = launch("agents.py")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1], str(override))
        self.assertTrue(override.is_file())

    def test_explicit_paths_do_not_require_readable_preferences(self):
        config = self.folder / ".config/yt-recs/launcher.json"
        config.parent.mkdir(parents=True)
        config.write_text("{")
        override = self.folder / "override.sqlite3"
        os.environ["YT_RECS_DB"] = str(override)
        self.assertEqual(Library().path, override)
        self.assertEqual(Library(self.path).path, self.path)
        del os.environ["YT_RECS_DB"]
        self.assertEqual(Library(self.path).path, self.path)

    def test_launch_defaults_and_missing_saved_path(self):
        args = Namespace(
            database=self.path, remember=True, chatgpt=True, offline=False, keep_backups=3
        )
        guard.preferences(args)[2]()
        for missing in (False, True):
            os.environ.pop("YT_RECS_DB", None)
            args.database = args.chatgpt = args.keep_backups = None
            if missing:
                self.path.unlink()
                with self.assertRaisesRegex(SystemExit, "missing"):
                    guard.preferences(args)
            else:
                self.assertEqual(guard.selected_database(), self.path)
                path, keep, _ = guard.preferences(args)
                self.assertEqual((path, keep, args.chatgpt), (self.path, 3, True))
