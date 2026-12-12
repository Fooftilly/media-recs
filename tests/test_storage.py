import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from library import Library
from manage import backup


def check_first_open():
    """Run in a child process so HOME, YT_RECS_DB and umask are isolated."""
    expected = Path(os.getenv("YT_RECS_DB", Path.home() / ".yt-recs/library.sqlite3"))
    connect = sqlite3.connect

    def first_open(*args, **kwargs):
        assert stat.S_IMODE(expected.stat().st_mode) == 0o600
        return connect(*args, **kwargs)

    with patch("library.sqlite3.connect", side_effect=first_open):
        Library()


@unittest.skipUnless(os.name == "posix", "POSIX permissions")
class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.shared = self.home / "shared"
        self.shared.mkdir()
        self.shared.chmod(0o755)
        self.path = self.shared / "library.sqlite3"

    def test_default_and_configured_paths_are_private_at_first_connection(self):
        code = "from tests.test_storage import check_first_open; check_first_open()"
        env = {**os.environ, "HOME": str(self.home)}
        env.pop("YT_RECS_DB", None)
        for custom in (False, True):
            if custom:
                env["YT_RECS_DB"] = str(self.path)
            subprocess.run([sys.executable, "-c", code], env=env, umask=0o022, check=True)
        self.assertEqual(stat.S_IMODE((self.home / ".yt-recs").stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.shared.stat().st_mode), 0o755)

    def test_existing_unsafe_files_are_preserved(self):
        for suffix in ("", "-journal", "-wal", "-shm"):
            with self.subTest(suffix=suffix):
                path = Path(str(self.path) + suffix)
                path.write_bytes(b"existing")
                path.chmod(0o644)
                with self.assertRaises(PermissionError):
                    Library(self.path)
                self.assertEqual(path.read_bytes(), b"existing")
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
                path.unlink()

    def test_reject_shared_write_access_without_creating_database(self):
        self.shared.chmod(0o777)
        with self.assertRaises(PermissionError):
            Library(self.path)
        self.assertFalse(self.path.exists())

    def test_database_symlink_is_not_followed(self):
        target = self.home / "other"
        target.touch(mode=0o600)
        self.path.symlink_to(target)
        with self.assertRaises(PermissionError):
            Library(self.path)
        self.assertEqual(target.read_bytes(), b"")

    def test_connection_does_not_recreate_a_missing_database(self):
        lib = Library(self.path)
        self.path.rename(self.shared / "moved")
        with self.assertRaises(sqlite3.OperationalError), lib.connect():
            self.fail("Missing database was reopened")
        self.assertFalse(self.path.exists())

    def test_backup_and_sqlite_sidecars_are_private(self):
        lib = Library(self.path)
        with lib.connect() as db:
            for mode, extensions in (("delete", ["-journal"]), ("wal", ["-wal", "-shm"])):
                self.assertEqual(db.execute("PRAGMA journal_mode=" + mode).fetchone()[0], mode)
                db.execute("BEGIN IMMEDIATE")
                db.execute("INSERT INTO topics(name) VALUES('private')")
                for ext in extensions:
                    self.assertEqual(stat.S_IMODE(Path(str(self.path) + ext).stat().st_mode), 0o600)
                db.rollback()
        target = self.shared / "snapshot"
        backup(lib, target)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

    def test_reject_writable_ancestor_above_private_directory(self):
        private = self.shared / "private"
        private.mkdir(mode=0o700)
        path = private / "library.sqlite3"
        for mode in (0o775, 0o777):
            with self.subTest(mode=mode):
                self.shared.chmod(mode)
                with self.assertRaises(PermissionError):
                    Library(path)
                self.assertFalse(path.exists())

    def test_sticky_ancestor_allows_private_directory_but_not_direct_storage(self):
        self.shared.chmod(0o1777)
        path = self.shared / "private" / "library.sqlite3"
        self.assertEqual(Library(path).items(), [])
        with self.assertRaises(PermissionError):
            Library(self.path)

    def test_directory_alias_uses_checked_target_for_later_connections(self):
        alias = self.home / "alias"
        alias.symlink_to(self.shared.name, target_is_directory=True)
        lib = Library(alias / self.path.name)
        alias.unlink()
        self.assertEqual(lib.items(), [])
        self.shared.chmod(0o777)
        alias.symlink_to(self.shared / "private", target_is_directory=True)
        with self.assertRaises(PermissionError):
            Library(alias / self.path.name)

    def test_symlink_loop_stops_before_database_creation(self):
        alias = self.home / "loop"
        alias.symlink_to(alias)
        with self.assertRaisesRegex(ValueError, "Too many symbolic links"):
            Library(alias / self.path.name)
