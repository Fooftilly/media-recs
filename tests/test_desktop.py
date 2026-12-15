import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

import desktop
import start
from app import owner_app
from pairing import ORIGIN, URL, Pairing
from tests.support import LibraryCase


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(self.root), clear=True))

    def test_install_user_entry_without_setup(self):
        data = self.root / "my apps"
        os.environ["XDG_DATA_HOME"] = str(data)
        with (
            patch.object(sys, "argv", ["start.py", "--install-desktop"]),
            patch("start.checkout_lock") as lock,
        ):
            start.main()
        lock.assert_not_called()
        path = data / "applications/media-recs.desktop"
        self.assertIn(f'Exec=python3 "{start.ROOT}/start.py" --desktop', path.read_text())
        self.assertIn("Terminal=true", path.read_text())
        self.assertFalse((self.root / ".yt-recs").exists())
        self.assertEqual(desktop.install(self.root / "repo 100%"), path)
        self.assertIn("repo 100%%/start.py", path.read_text())
        if shutil.which("desktop-file-validate", path=os.defpath):
            subprocess.run(["desktop-file-validate", path], check=True)
        with self.assertRaises(SystemExit):
            desktop.install(self.root / "bad\nentry")

    def test_desktop_uses_saved_library_mode_and_checkout_lock(self):
        database = self.root / "selected.sqlite3"
        database.touch(mode=0o600)
        config = self.root / ".config/yt-recs/launcher.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"database":"' + str(database) + '","chatgpt":true}')
        with (
            contextlib.chdir(start.ROOT),
            patch.object(sys, "argv", ["start.py", "--desktop"]),
            patch("sys.stdin.isatty", return_value=True),
            patch("sys.stdout.isatty", return_value=True),
            patch("start.checkout_lock", return_value=4) as lock,
            patch("start.signal.signal"),
            patch("start.shutil.which", return_value="/bin/program"),
            patch("start.check_source"),
            patch("start.prepare_python"),
            patch("start.prepare_ui"),
            patch("start.run"),
            patch("start.chatgpt") as tunnel,
            patch("start.owner_service") as owner,
        ):
            start.main()
            lock.assert_called_once()
            tunnel.assert_called_once_with(4, False, False, desktop=True)
            self.assertEqual(os.environ["_YT_RECS_SAVED_DB"], str(database))
            config.write_text('{"chatgpt":false}')
            owner.return_value.__enter__.return_value.wait.return_value = 1
            with self.assertRaisesRegex(SystemExit, "owner app stopped"):
                start.main()
            owner.assert_called_once_with(4, desktop=True)
            database.unlink()
            with self.assertRaisesRegex(SystemExit, "Saved library missing"):
                start.main()

    def test_browser_failure_reports_manual_address(self):
        output = io.StringIO()
        with (
            contextlib.redirect_stdout(output),
            patch("desktop.subprocess.run", side_effect=FileNotFoundError) as run,
        ):
            desktop.open_browser(URL)
        self.assertEqual(run.call_args.args[0], ["xdg-open", ORIGIN + "/#/pair"])
        self.assertIn(URL, output.getvalue())


class PairingTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.challenge = Pairing()
        self.app = owner_app(self.db, "desktop-owner", pairing=self.challenge)
        self.client = self.enterContext(
            TestClient(self.app, base_url=ORIGIN, client=("127.0.0.1", 43210))
        )
        self.code = self.challenge.issue()

    def submit(self, code, **headers):
        return self.client.post(
            "/pair", headers={"Origin": ORIGIN, "Authorization": "Bearer " + code, **headers}
        )

    def test_exact_local_origin_only(self):
        for headers in (
            {"Origin": "null"},
            {"Origin": "https://example.org"},
            {"Host": "localhost"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            self.assertEqual(self.submit(self.code, **headers).status_code, 403)
        auth = {"Authorization": "Bearer " + self.code}
        self.assertEqual(self.client.post("/pair", headers=auth).status_code, 403)
        remote = TestClient(self.app, base_url=ORIGIN, client=("192.0.2.4", 4578))
        self.assertEqual(remote.post("/pair", headers={**auth, "Origin": ORIGIN}).status_code, 403)
        self.assertEqual(self.owner.post("/pair", headers=auth).status_code, 401)
        self.assertEqual(self.agent.post("/pair", headers=auth).status_code, 401)
        self.assertEqual(self.client.get("/library", headers=auth).status_code, 401)
        result = self.submit(self.code)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(result.json(), {"key": "desktop-owner"})
        self.assertEqual(self.submit(self.code).status_code, 401)
        self.assertEqual(
            self.client.get(
                "/library", headers={"Authorization": "Bearer desktop-owner"}
            ).status_code,
            200,
        )

    def test_expiry_new_launch_and_attempt_limit(self):
        with patch("pairing.time", Mock(monotonic=lambda: self.challenge.expires)):
            self.assertEqual(self.submit(self.code).status_code, 401)
        self.assertEqual(self.submit(self.code).status_code, 401)
        with patch("pairing.secrets.randbelow", return_value=42):
            code = self.challenge.issue()
        self.assertEqual(code, "0000000042")
        for _ in range(5):
            self.assertEqual(self.submit("incorrect").status_code, 401)
        self.assertEqual(self.submit(code).status_code, 401)

    def test_concurrent_redemption_is_single_use(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(self.submit, [self.code] * 2))
        self.assertEqual(sorted(r.status_code for r in responses), [200, 401])
