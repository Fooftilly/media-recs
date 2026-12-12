import fcntl
import json
import os
import runpy
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import chatgpt_setup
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
        os.environ.pop("_YT_RECS_SAVED_DB", None)
        self.enterContext(patch("tunnel_keys.SECRET_TOOL", self.folder / "absent-secret-tool"))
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

    def test_two_checkouts_retain_one_verified_snapshot(self):
        with Library(self.path).connect() as db:
            db.execute("INSERT INTO topics(name) VALUES('Shared library')")
        incoming = Path("schema.version").read_text()
        env = {**os.environ, "YT_RECS_DB": str(self.path), "PYTHONPATH": str(Path.cwd())}

        def launch(name):
            checkout = self.folder / name
            checkout.mkdir()
            for file in ("launch_guard.py", "schema.version"):
                shutil.copy(file, checkout)
            result = subprocess.run(
                [sys.executable, "launch_guard.py", "1", incoming],
                cwd=checkout,
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            return Path(result.stdout.strip().removeprefix("Verified backup saved to "))

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(launch, ("checkout-a", "checkout-b"))
        self.assertNotEqual(first, second)
        (snapshot,) = self.folder.glob(".yt-recs-backups-*/update-*.sqlite3")
        self.assertEqual(snapshot, max(first, second))
        with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            self.assertEqual(
                db.execute("SELECT name FROM topics").fetchall(), [("Shared library",)]
            )

    def test_backup_directory_stays_locked_from_publication_through_pruning(self):
        incoming = Path("schema.version").read_text()
        guard.before_update(self.path, 1, incoming)
        (folder,) = self.folder.glob(".yt-recs-backups-*")
        lock = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, lock)
        link, unlink = os.link, Path.unlink

        def publish(stage, target):
            with self.assertRaises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            link(stage, target)

        def prune(old):
            with self.assertRaises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            unlink(old)

        with (
            patch("os.link", side_effect=publish) as publish_call,
            patch.object(Path, "unlink", autospec=True, side_effect=prune) as prune_call,
        ):
            guard.before_update(self.path, 1, incoming)
        publish_call.assert_called_once()
        prune_call.assert_called_once()
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def remember_library(self):
        args = Namespace(
            database=self.path, remember=True, chatgpt=False, offline=False, keep_backups=None
        )
        guard.preferences(args)[2]()
        os.environ.pop("_YT_RECS_SAVED_DB")

    def test_retention_save_preserves_another_launchers_newer_selection(self):
        self.remember_library()
        args = Namespace(database=None, remember=False, chatgpt=None, offline=False, keep_backups=3)
        selection, _, finish = guard.preferences(args)
        other = self.folder / "second.sqlite3"
        Library(other)
        with patch.dict(os.environ):
            second = Namespace(
                database=other, remember=True, chatgpt=True, offline=False, keep_backups=7
            )
            guard.preferences(second)[2]()
        finish()
        config = self.folder / ".config/yt-recs/launcher.json"
        self.assertEqual(
            json.loads(config.read_text()), dict(database=str(other), chatgpt=True, keep=3)
        )
        self.assertEqual(guard.selected_database(), selection)

    def test_launch_children_cannot_recreate_a_lost_library(self):
        self.remember_library()
        args = Namespace(
            database=None, remember=False, chatgpt=None, offline=False, keep_backups=None
        )
        guard.preferences(args)
        (self.folder / ".config/yt-recs/launcher.json").unlink()
        guard.preferences(args)  # A launcher restart inherits its previous selection.
        with (
            patch("chatgpt_setup.choose_client", return_value=chatgpt_setup.MANAGED),
            patch("chatgpt_setup.tunnel_id", return_value="tunnel_" + "a" * 32),
            patch("chatgpt_setup.runtime_key", return_value="sk-example"),
        ):
            command, env = chatgpt_setup.configure(3, lambda *a, **kw: None, False)
        stdio = command[command.index("--mcp.command") + 1].split()
        stdio[stdio.index(".venv/bin/python")] = sys.executable
        existing = Library()
        self.assertEqual(existing.path, self.path)
        self.path.rename(self.folder / "unmounted.sqlite3")
        for cmd, child_env in (([sys.executable, "manage.py", "doctor"], None), (stdio, env)):
            with self.subTest(cmd=cmd):
                result = subprocess.run(
                    cmd, env=child_env, input="", text=True, capture_output=True, timeout=20
                )
                self.assertFalse(self.path.exists())
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Saved library missing", result.stderr)
        with self.assertRaises(sqlite3.OperationalError), existing.connect():
            self.fail("A replacement database was opened")

    def test_new_explicit_library_can_be_created_once_then_pinned(self):
        self.remember_library()
        self.path.unlink()
        new = self.folder / "new/library.sqlite3"
        args = Namespace(
            database=new, remember=True, chatgpt=False, offline=False, keep_backups=None
        )
        selection, _, remember = guard.preferences(args)
        self.assertEqual(Library().path, new)
        guard.require_existing(selection.path)
        remember()
        new.parent.rename(self.folder / "disconnected")
        with self.assertRaisesRegex(SystemExit, "Saved library missing"):
            Library()
        self.assertFalse(new.parent.exists())

    def test_existing_explicit_and_default_paths_survive_reexec(self):
        for explicit in (True, False):
            with self.subTest(explicit=explicit), patch.dict(os.environ):
                path = self.path if explicit else self.folder / ".yt-recs/library.sqlite3"
                Library(path)
                args = Namespace(
                    database=path if explicit else None,
                    remember=False,
                    chatgpt=False,
                    offline=False,
                    keep_backups=None,
                )
                selection, _, _ = guard.preferences(args)
                self.assertTrue(selection.must_exist)
                self.assertEqual(os.environ["_YT_RECS_SAVED_DB"], str(path))
                moved = path.with_suffix(".moved")
                path.rename(moved)
                try:
                    with self.assertRaisesRegex(SystemExit, "missing"):
                        guard.preferences(args)
                    with self.assertRaisesRegex(SystemExit, "missing"):
                        Library()
                    self.assertFalse(path.exists())
                finally:
                    moved.rename(path)

    def test_directory_loss_before_and_after_preflight_stops_update(self):
        incoming = Path("schema.version").read_text()
        for after in (False, True):
            with self.subTest(after=after), patch.dict(os.environ):
                path = self.folder / str(after) / "library.sqlite3"
                Library(path)
                args = Namespace(
                    database=path, remember=True, chatgpt=False, offline=False, keep_backups=None
                )
                selection, _, _ = guard.preferences(args)
                self.assertTrue(selection.must_exist)
                preflight = [sys.executable, "launch_guard.py", "1", incoming]
                if after:
                    subprocess.run(preflight, check=True, capture_output=True, timeout=15)
                path.parent.rename(self.folder / f"detached-{after}")
                command = [sys.executable, "manage.py", "doctor"] if after else preflight
                result = subprocess.run(command, capture_output=True, text=True, timeout=15)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Saved library missing", result.stderr)
                with self.assertRaisesRegex(SystemExit, "missing"):
                    guard.preferences(args)
                self.assertFalse(path.parent.exists())

    def test_existing_library_receives_history_index(self):
        with Library(self.path).connect() as db:
            db.execute("DROP INDEX mcp_history")
            db.executemany(
                "INSERT INTO history(operation) VALUES(?)",
                [("list_groups",), ("save_video",), ("lookup",), ("save_video",)],
            )
            library.check_schema(db)
            self.assertIsNone(
                db.execute("SELECT 1 FROM sqlite_schema WHERE name='mcp_history'").fetchone()
            )
        for _ in range(2):
            with Library(self.path).connect() as db:
                query = (
                    "SELECT * FROM history WHERE operation != 'save_video' ORDER BY id DESC LIMIT 1"
                )
                self.assertEqual(db.execute(query).fetchone()["operation"], "lookup")
                self.assertIn(
                    "mcp_history", db.execute("EXPLAIN QUERY PLAN " + query).fetchone()[3]
                )
                self.assertEqual(db.execute("SELECT count(*) FROM history").fetchone()[0], 4)

    def test_loss_between_selection_and_file_preparation(self):
        self.remember_library()
        prepare = library.prepare_database

        def remove_before_open(path, **kwargs):
            path.unlink()
            return prepare(path, **kwargs)

        with patch("library.prepare_database", side_effect=remove_before_open):
            with self.assertRaises(FileNotFoundError):
                Library()
        self.assertFalse(self.path.exists())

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
            os.environ.pop("_YT_RECS_SAVED_DB", None)
            args.database = args.chatgpt = args.keep_backups = None
            if missing:
                self.path.unlink()
                with self.assertRaisesRegex(SystemExit, "missing"):
                    guard.preferences(args)
            else:
                self.assertEqual(guard.selected_database().path, self.path)
                selection, keep, _ = guard.preferences(args)
                self.assertEqual((selection.path, keep, args.chatgpt), (self.path, 3, True))

    def test_retargeted_directory_alias_cannot_switch_library_after_backup(self):
        first, second = self.folder / "a", self.folder / "b"
        for folder in (first, second):
            with Library(folder / "library.sqlite3").connect() as db:
                db.execute("INSERT INTO topics(name) VALUES(?)", (folder.name,))
        alias = self.folder / "current"
        alias.symlink_to(first.name, target_is_directory=True)
        args = Namespace(
            database=alias / "library.sqlite3",
            remember=True,
            chatgpt=False,
            offline=False,
            keep_backups=None,
        )
        selection, _, remember = guard.preferences(args)
        guard.before_update(selection.path, 1, Path("schema.version").read_text())
        swap = self.folder / "swap"
        swap.symlink_to(second.name, target_is_directory=True)
        swap.replace(alias)
        args.database = selection.path  # start.py carries the resolved override across exec.
        guard.preferences(args)
        owner = Library()
        remember()
        with (
            patch("chatgpt_setup.choose_client", return_value=chatgpt_setup.MANAGED),
            patch("chatgpt_setup.tunnel_id", return_value="tunnel_" + "a" * 32),
            patch("chatgpt_setup.runtime_key", return_value="sk-example"),
        ):
            _, env = chatgpt_setup.configure(3, lambda *a, **kw: None, False)
        with patch.dict(os.environ, env, clear=True):
            agent = Library()
        (snapshot,) = first.glob(".yt-recs-backups-*/update-*.sqlite3")
        for path in (snapshot, owner.path, agent.path):
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                self.assertEqual(db.execute("SELECT name FROM topics").fetchall(), [("a",)])
        config = json.loads((self.folder / ".config/yt-recs/launcher.json").read_text())
        self.assertEqual(config["database"], str(first / "library.sqlite3"))
        self.assertEqual(guard.selected_database(args.database).path, first / "library.sqlite3")
        self.assertEqual(
            guard.selected_database(alias / "library.sqlite3").path, second / "library.sqlite3"
        )

    def test_new_library_resolves_parent_alias_before_creation(self):
        first, second = self.folder / "first", self.folder / "second"
        first.mkdir()
        second.mkdir()
        alias = self.folder / "alias"
        alias.symlink_to(first)
        args = Namespace(
            database=alias / "new" / "library.sqlite3",
            remember=False,
            chatgpt=False,
            offline=False,
            keep_backups=None,
        )
        guard.preferences(args)
        self.assertFalse((first / "new").exists())
        alias.unlink()
        alias.symlink_to(second)
        self.assertEqual(Library().path, first / "new" / "library.sqlite3")
        self.assertFalse((second / "new").exists())
