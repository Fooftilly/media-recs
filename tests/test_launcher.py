import contextlib
import io
import os
import select
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import launch_guard as guard
import start
from library import Library


class LauncherTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(contextlib.chdir(root))
        self.lock = os.open(root, os.O_RDONLY)
        self.addCleanup(os.close, self.lock)

    def test_build_reused_until_inputs_or_published_assets_change(self):
        Path(".venv").mkdir()
        Path("web").mkdir()
        Path("web/main.js").write_text("first")
        Path("package-lock.json").write_text("{}")

        def build(lock, *cmd):
            self.assertEqual(lock, self.lock)
            if cmd == ("npm", "run", "build"):
                Path("dist").mkdir(exist_ok=True)
                Path("dist/index.html").touch()
                Path("dist/site.js").write_text("built")

        with patch("start.run", side_effect=build) as run:
            start.prepare_ui(self.lock)
            self.assertIn("--ignore-scripts", run.call_args_list[0].args)
            self.assertEqual(run.call_count, 2)
            start.prepare_ui(self.lock)
            self.assertEqual(run.call_count, 2)
            Path("web/main.js").write_text("second")
            start.prepare_ui(self.lock)
            self.assertEqual(run.call_count, 4)
            Path("dist/site.js").unlink()
            start.prepare_ui(self.lock)
            self.assertEqual(run.call_count, 6)
            Path("package-lock.json").write_text('{"lockfileVersion": 3}')
            run.side_effect = subprocess.CalledProcessError(1, "npm")
            with self.assertRaises(subprocess.CalledProcessError):
                start.prepare_ui(self.lock)
            run.side_effect = build
            start.prepare_ui(self.lock)
            self.assertEqual(run.call_count, 9)

    def test_repeat_offline_setup_checks_lock_and_preserves_environment(self):
        # Use a local project with no required downloads or external package server.
        project = Path("pyproject.toml")
        project.write_text(
            '[project]\nname = "fixture"\nversion = "1"\nrequires-python = "==3.12.*"\n'
        )
        self.enterContext(
            patch.dict(
                os.environ,
                UV_OFFLINE="1",
                UV_PYTHON_DOWNLOADS="never",
                UV_CACHE_DIR=str(Path.cwd() / "cache"),
                UV_PROJECT_ENVIRONMENT=str(Path.cwd() / "elsewhere"),
            )
        )
        start.run(self.lock, "uv", "lock", "--python", sys.executable)
        lock = Path("uv.lock")
        original = lock.read_bytes()
        start.prepare_python(self.lock)
        marker = Path(".venv/ui-build")
        marker.write_text("saved")
        start.prepare_python(self.lock)
        self.assertFalse(Path("elsewhere").exists())
        self.assertEqual(marker.read_text(), "saved")

        project.write_text(project.read_text() + 'dependencies = ["example==1"]\n')
        with self.assertRaisesRegex(SystemExit, "Locked Python setup failed"):
            start.prepare_python(self.lock)
        self.assertEqual(lock.read_bytes(), original)
        lock.unlink()
        with self.assertRaisesRegex(SystemExit, "Restore pyproject.toml and uv.lock"):
            start.prepare_python(self.lock)
        self.assertFalse(lock.exists())

    def test_offline_setup_reports_empty_cache_without_changing_lock(self):
        for name in ("pyproject.toml", "uv.lock"):
            shutil.copy(start.ROOT / name, name)
        with (
            patch.dict(
                os.environ,
                UV_OFFLINE="1",
                UV_PYTHON_DOWNLOADS="never",
                UV_CACHE_DIR=str(Path.cwd() / "empty-cache"),
            ),
            self.assertRaisesRegex(SystemExit, "run ./start.py --prepare online"),
        ):
            start.prepare_python(self.lock)
        self.assertEqual(Path("uv.lock").read_bytes(), (start.ROOT / "uv.lock").read_bytes())

    def test_wrong_python_stops_before_sync(self):
        Path(".venv/bin").mkdir(parents=True)
        Path(".venv/bin/python").touch()
        Path(".venv/pyvenv.cfg").touch()
        with (
            patch("start.run", return_value="Python 3.13.1") as run,
            self.assertRaisesRegex(SystemExit, "Expected Python 3.12"),
        ):
            start.prepare_python(self.lock)
        run.assert_called_once_with(self.lock, start.PYTHON, "--version", capture=True)

    def test_existing_broken_environment_is_preserved(self):
        Path(".venv").mkdir()
        marker = Path(".venv/keep")
        marker.touch()
        with patch("start.run") as run, self.assertRaisesRegex(SystemExit, "Incomplete"):
            start.prepare_python(self.lock)
        run.assert_not_called()
        self.assertTrue(marker.exists())

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_check_then_fast_forward_only_on_clean_main(self):
        def git(*args):
            return start.run(self.lock, "git", *args, capture=True)

        def commit(repo, value):
            Path(repo, "file").write_text(value)
            git("-C", repo, "add", ".")
            git(
                "-C",
                repo,
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.org",
                "commit",
                "-qm",
                value,
            )

        git("init", "-q", "-b", "main", "upstream")
        Path("upstream/start.py").touch()
        commit("upstream", "one")
        git("clone", "-q", "upstream", "checkout")
        commit("upstream", "two")
        with contextlib.chdir("checkout"):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                start.check_source(self.lock, False)
            self.assertIn("1 behind", output.getvalue())
            self.assertEqual(Path("file").read_text(), "one")
            Path("file").write_text("my changes")
            with self.assertRaisesRegex(SystemExit, "clean main"):
                start.check_source(self.lock, True)
            self.assertEqual(Path("file").read_text(), "my changes")
            git("restore", "file")
            git("switch", "-qc", "work")
            with self.assertRaisesRegex(SystemExit, "clean main"):
                start.check_source(self.lock, True)
            git("switch", "-q", "main")
            start.check_source(self.lock, True)
            self.assertEqual(Path("file").read_text(), "two")
            commit(".", "local")
            commit("../upstream", "remote")
            with self.assertRaisesRegex(SystemExit, "Local commits"):
                start.check_source(self.lock, True)
            self.assertEqual(Path("file").read_text(), "local")

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_cancelled_snapshot_does_not_block_the_next_update(self):
        def git(*args):
            return start.run(self.lock, "git", *args, capture=True)

        def commit(message):
            git(
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.org",
                "commit",
                "-qm",
                message,
            )

        git("init", "-q", "-b", "main")
        for name in (".gitignore", "schema.version", "start.py"):
            shutil.copy(start.ROOT / name, name)
        git("add", ".")
        commit("initial")
        git("clone", "-q", ".", "checkout")
        Path("update").touch()
        git("add", "update")
        commit("next")

        # Pause the real preflight between the SQLite copy and publication.
        script = """
import runpy, signal, sys
import library
def pause(db):
    print("copied", flush=True)
    signal.pause()
library.check_schema = pause
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
        with contextlib.chdir("checkout"):
            path = Path("dev.sqlite3").absolute()
            with Library(path).connect() as db:
                db.execute("INSERT INTO topics(name) VALUES('Original')")
            incoming = Path("schema.version").read_text()
            guard.before_update(path, 1, incoming)
            (folder,) = Path.cwd().glob(".yt-recs-backups-*")
            manual = folder / "manual.sqlite3"
            manual.write_bytes(b"keep")
            original = set(folder.iterdir())
            for sig in (signal.SIGTERM, signal.SIGKILL):
                with subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        script,
                        str(start.ROOT / "launch_guard.py"),
                        "1",
                        incoming,
                    ],
                    env={**os.environ, "PYTHONPATH": str(start.ROOT), "YT_RECS_DB": str(path)},
                    stdout=subprocess.PIPE,
                    text=True,
                ) as child:
                    try:
                        self.assertTrue(select.select([child.stdout], [], [], 10)[0])
                        self.assertEqual(child.stdout.readline().strip(), "copied")
                        child.send_signal(sig)
                        self.assertEqual(
                            child.wait(timeout=5), 128 + sig if sig == signal.SIGTERM else -sig
                        )
                    finally:
                        if child.poll() is None:
                            child.kill()
                self.assertEqual(git("status", "--porcelain"), "")
                if sig == signal.SIGTERM:
                    self.assertEqual(set(folder.iterdir()), original)
                else:
                    self.assertEqual(len(set(folder.iterdir()) - original), 1)

            start.check_source(
                self.lock,
                True,
                lambda ref, git: guard.before_update(path, 1, git("show", ref + ":schema.version")),
            )
            self.assertTrue(Path("update").exists())
            self.assertEqual(git("status", "--porcelain"), "")
            (snapshot,) = folder.glob("update-*.sqlite3")
            self.assertNotIn(snapshot, original)
            self.assertEqual(set(folder.iterdir()), {snapshot, manual})
            self.assertEqual(manual.read_bytes(), b"keep")
            for source in (path, snapshot):
                with contextlib.closing(
                    sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
                ) as db:
                    self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                    self.assertEqual(
                        db.execute("SELECT name FROM topics").fetchall(), [("Original",)]
                    )

    def test_failed_fetch_allows_local_start_but_stops_explicit_update(self):
        Path(".git").mkdir()
        with (
            patch("start.shutil.which", return_value="git"),
            patch("start.run", side_effect=subprocess.TimeoutExpired("git", 15)),
            contextlib.redirect_stderr(io.StringIO()) as error,
        ):
            start.check_source(self.lock, False)
            self.assertIn("Using the local checkout", error.getvalue())
            with self.assertRaisesRegex(SystemExit, "Update cancelled"):
                start.check_source(self.lock, True)

    def test_interrupted_setup_keeps_lock_until_child_cleanup(self):
        shutil.copy(start.__file__, "start.py")
        shutil.copy(start.ROOT / "launch_guard.py", "launch_guard.py")
        # The child pauses during cleanup until we complete a competing launch.
        uv = Path("uv")
        uv.write_text("""#!/usr/bin/env python3
import os, signal, sys

def stop(*args):
    print("cleaning", flush=True)
    sys.stdin.readline()
    sys.exit(0)

signal.signal(signal.SIGTERM, stop)
print(os.getpid(), flush=True)
signal.pause()
""")
        uv.chmod(0o755)
        for tool in ("node", "npm"):
            Path(tool).symlink_to(uv)
        cmd = [sys.executable, "start.py", "--offline", "--prepare"]
        env = {**os.environ, "PATH": f"{Path.cwd()}:{os.environ['PATH']}"}
        with subprocess.Popen(
            cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        ) as launcher:

            def read():
                self.assertTrue(select.select([launcher.stdout], [], [], 5)[0])
                return launcher.stdout.readline().strip()

            pid = None
            try:
                pid = int(read())
                launcher.terminate()
                self.assertEqual(read(), "cleaning")
                second = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=3)
                self.assertNotEqual(second.returncode, 0)
                self.assertIn("already running", second.stderr)
                launcher.stdin.close()
                self.assertEqual(launcher.wait(timeout=5), 128 + signal.SIGTERM)
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)
                pid = None
                os.close(start.checkout_lock())
            finally:
                if launcher.poll() is None:
                    launcher.kill()
                if pid is not None:
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(pid, signal.SIGKILL)

    def test_normal_exit_reaps_a_still_running_tunnel(self):
        with start.process(self.lock, sys.executable, "-c", "import time; time.sleep(5)") as child:
            self.assertIsNone(child.poll())
        self.assertLess(child.returncode, 0)

    def test_launcher_reexec_has_no_unlocked_window(self):
        shutil.copy(start.__file__, "launcher.py")
        # Check the lock before any setup code in the replacement interpreter.
        Path("start.py").write_text("""
import fcntl, os
from launcher import checkout_lock

try:
    fcntl.flock(os.open('.', os.O_RDONLY), fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    checkout_lock()
else:
    raise SystemExit("lost the checkout lock during exec")
""")
        script = """
import launcher
launcher.restart(launcher.checkout_lock())
"""
        subprocess.run([sys.executable, "-c", script], check=True, timeout=5)

    def test_tunnel_wrapper_exit_releases_child_lock(self):
        # A surviving process inherits this pipe. EOF proves the group was stopped.
        reader, writer = os.pipe()
        self.addCleanup(os.close, reader)
        with start.process(
            writer,
            sys.executable,
            "-c",
            "import os,time; time.sleep(20) if not os.fork() else None",
            cleanup_group=True,
        ) as proc:
            proc.wait(timeout=3)
        os.close(writer)
        self.assertTrue(select.select([reader], [], [], 2)[0])
        self.assertEqual(os.read(reader, 1), b"")

    def test_relative_database_survives_checkout_switch_and_restart(self):
        caller = Path.cwd()
        repo = caller / "repo"
        repo.mkdir()
        for options in (
            ["--database", "custom.db"],
            ["--database=custom.db"],
            ["--database", "default.db", "--database", "custom.db"],
            ["--database=default.db", "--database", "custom.db"],
            ["--database", "default.db", "--database=custom.db"],
            ["--database=default.db", "--database=custom.db"],
        ):
            with (
                contextlib.chdir(caller),
                patch.dict(os.environ, HOME=str(caller)),
                patch.object(start, "ROOT", repo),
                patch.object(sys, "argv", ["start.py", "--update", "--remember", *options]),
                patch.object(start, "checkout_lock", side_effect=RuntimeError("stop")),
            ):
                with self.assertRaisesRegex(RuntimeError, "stop"):
                    start.main()
                self.assertEqual(os.environ["YT_RECS_DB"], str(caller / "custom.db"))
                self.assertEqual(sys.argv[-1].split("=")[-1], str(caller / "custom.db"))
                with patch("os.execve") as execute:
                    start.restart(self.lock)
                _, argv, env = execute.call_args.args
                self.assertNotIn("--update", argv)
                self.assertIn("--remember", argv)
                self.assertEqual(env["YT_RECS_DB"], str(caller / "custom.db"))
                # Parse again in the checkout, exactly as the new interpreter will.
                with patch.object(sys, "argv", argv[1:]), patch.dict(os.environ, env):
                    with self.assertRaisesRegex(RuntimeError, "stop"):
                        start.main()
                    self.assertEqual(os.environ["YT_RECS_DB"], str(caller / "custom.db"))
