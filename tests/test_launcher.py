import contextlib
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import start


class LauncherTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(contextlib.chdir(root))

    def test_build_reused_until_inputs_or_published_assets_change(self):
        Path(".venv").mkdir()
        Path("web").mkdir()
        Path("web/main.js").write_text("first")
        Path("package-lock.json").write_text("{}")

        def build(*cmd):
            if cmd == ("npm", "run", "build"):
                Path("dist").mkdir(exist_ok=True)
                Path("dist/index.html").touch()
                Path("dist/site.js").write_text("built")

        with patch("start.run", side_effect=build) as run:
            start.prepare_ui()
            self.assertIn("--ignore-scripts", run.call_args_list[0].args)
            self.assertEqual(run.call_count, 2)
            start.prepare_ui()
            self.assertEqual(run.call_count, 2)
            Path("web/main.js").write_text("second")
            start.prepare_ui()
            self.assertEqual(run.call_count, 4)
            Path("dist/site.js").unlink()
            start.prepare_ui()
            self.assertEqual(run.call_count, 6)
            Path("package-lock.json").write_text('{"lockfileVersion": 3}')
            run.side_effect = subprocess.CalledProcessError(1, "npm")
            with self.assertRaises(subprocess.CalledProcessError):
                start.prepare_ui()
            run.side_effect = build
            start.prepare_ui()
            self.assertEqual(run.call_count, 9)

    def test_existing_broken_environment_is_preserved(self):
        Path(".venv").mkdir()
        marker = Path(".venv/keep")
        marker.touch()
        with patch("start.run") as run, self.assertRaisesRegex(SystemExit, "Incomplete"):
            start.prepare_python()
        run.assert_not_called()
        self.assertTrue(marker.exists())

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_check_then_fast_forward_only_on_clean_main(self):
        def commit(repo, value):
            Path(repo, "file").write_text(value)
            start.git("-C", repo, "add", ".")
            start.git(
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

        start.git("init", "-q", "-b", "main", "upstream")
        Path("upstream/start.py").touch()
        commit("upstream", "one")
        start.git("clone", "-q", "upstream", "checkout")
        commit("upstream", "two")
        with contextlib.chdir("checkout"):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                start.check_source(False)
            self.assertIn("1 behind", output.getvalue())
            self.assertEqual(Path("file").read_text(), "one")
            Path("file").write_text("my changes")
            with self.assertRaisesRegex(SystemExit, "clean main"):
                start.check_source(True)
            self.assertEqual(Path("file").read_text(), "my changes")
            start.git("restore", "file")
            start.git("switch", "-qc", "work")
            with self.assertRaisesRegex(SystemExit, "clean main"):
                start.check_source(True)
            start.git("switch", "-q", "main")
            start.check_source(True)
            self.assertEqual(Path("file").read_text(), "two")
            commit(".", "local")
            commit("../upstream", "remote")
            with self.assertRaisesRegex(SystemExit, "Local commits"):
                start.check_source(True)
            self.assertEqual(Path("file").read_text(), "local")

    def test_failed_fetch_allows_local_start_but_stops_explicit_update(self):
        Path(".git").mkdir()
        with (
            patch("start.shutil.which", return_value="git"),
            patch("start.subprocess.run", side_effect=subprocess.TimeoutExpired("git", 15)),
            contextlib.redirect_stderr(io.StringIO()) as error,
        ):
            start.check_source(False)
            self.assertIn("Using the local checkout", error.getvalue())
            with self.assertRaisesRegex(SystemExit, "Update cancelled"):
                start.check_source(True)
