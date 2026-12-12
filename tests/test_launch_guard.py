import os
import sqlite3
import tempfile
import unittest
from argparse import Namespace
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import launch_guard as guard
from library import Library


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
