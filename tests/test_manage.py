import sqlite3
import subprocess
import tomllib
from pathlib import Path
from unittest.mock import MagicMock, patch

import manage
from tests.support import LibraryCase


class ManagementTests(LibraryCase):
    def test_broken_node_does_not_hide_other_checks(self):
        with (
            patch("manage.shutil.which", return_value="node"),
            patch(
                "manage.subprocess.check_output",
                side_effect=subprocess.CalledProcessError(1, "node"),
            ),
        ):
            report = self.owner.get("/health").json()
        self.assertTrue(report["Node"].startswith("Expected"))
        self.assertEqual(report["SQLite"], "ok")
        self.assertIn("FTS5", report)

    def test_equivalent_distribution_versions(self):
        lock = tomllib.loads(Path(manage.__file__).with_name("uv.lock").read_text())
        pin = next(pkg["version"] for pkg in lock["package"] if pkg["name"] == "yt-dlp")
        # Test a padded release component even when the day already has two digits.
        prefix, day = pin.rsplit(".", 1)
        version = manage.version
        for value in (pin, f"{prefix}.0{day}"):
            with patch(
                "manage.version",
                side_effect=lambda name, v=value: v if name == "yt-dlp" else version(name),
            ):
                self.assertEqual(manage.diagnostics(self.db)["yt-dlp"], value)

    def test_doctor_checks_transitive_pins_and_current_platform_offline(self):
        pins = (
            "anyio==1.0\nmissing-package==1.0\n"
            'other-platform==1.0 ; sys_platform == "nonexistent"\n'
        )

        def installed(name):
            if name == "anyio":
                return "2.0"
            raise manage.PackageNotFoundError(name)

        with (
            patch("manage.subprocess.check_output", return_value=pins) as export,
            patch("manage.version", side_effect=installed),
        ):
            checks = manage.python_checks()
        command = export.call_args.args[0]
        for flag in ("--locked", "--offline", "--no-dev"):
            self.assertIn(flag, command)
        self.assertIn("Expected ==1.0, found 2.0", checks["anyio"])
        self.assertTrue(checks["missing-package"].startswith("Missing"))
        self.assertNotIn("other-platform", checks)

    def test_stale_lock_reports_failure_separately_from_database_health(self):
        with patch(
            "manage.subprocess.check_output", side_effect=subprocess.CalledProcessError(1, "uv")
        ):
            report = manage.diagnostics(self.db)
        self.assertIn("uv lock --check", report["uv.lock"])
        self.assertTrue(report["uv.lock"].startswith("Expected"))
        self.assertEqual(report["SQLite"], "ok")

    def test_failed_backup_does_not_publish_or_overwrite(self):
        target = self.db.path.with_suffix(".backup")
        mock = MagicMock()
        mock.connect.return_value.__enter__.return_value.backup.side_effect = (
            sqlite3.OperationalError("disk full")
        )
        with self.assertRaises(sqlite3.OperationalError):
            manage.backup(mock, target)
        self.assertFalse(target.exists())
        manage.backup(self.db, target)
        original = target.read_bytes()
        with self.assertRaises(FileExistsError):
            manage.backup(self.db, target)
        self.assertEqual(target.read_bytes(), original)
