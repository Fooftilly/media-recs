import sqlite3
import subprocess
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
        version = manage.version
        for value in ("2026.12.06", "2026.12.6"):
            with patch(
                "manage.version",
                side_effect=lambda name, v=value: v if name == "yt-dlp" else version(name),
            ):
                self.assertEqual(manage.diagnostics(self.db)["yt-dlp"], value)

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
