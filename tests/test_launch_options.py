"""Exercise the installed launcher entry point and the desktop keyring boundary."""

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import chatgpt_setup as setup
import start

ID = "tunnel_" + "x" * 32
SECOND = "tunnel_" + "y" * 32
KEY = "sk-test-key"


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.root)}, clear=True))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_menu_lists_options_and_uses_remembered_default(self):
        config = self.root / ".config/yt-recs/launcher.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"chatgpt":true}')
        with patch("builtins.input", side_effect=["invalid", "h", ""]):
            args = start.launch_options([])
        self.assertEqual(args, ["--chatgpt"])
        for flag in (
            "--local",
            "--chatgpt",
            "--prepare",
            "--offline",
            "--update",
            "--remember",
            "--database",
            "--keep-backups",
            "--configure-chatgpt",
            "--forget-chatgpt-key",
        ):
            self.assertIn(flag, self.output.getvalue())

    def test_menu_and_explicit_commands(self):
        with patch("builtins.input") as choose:
            for number, flags in enumerate(
                (
                    ["--local"],
                    ["--chatgpt"],
                    ["--update", "--local"],
                    ["--update", "--chatgpt"],
                    ["--offline"],
                    ["--prepare", "--local"],
                    ["--prepare", "--chatgpt"],
                    ["--configure-chatgpt"],
                    ["--forget-chatgpt-key"],
                ),
                1,
            ):
                choose.return_value = str(number)
                self.assertEqual(start.launch_options([]), flags)
            choose.reset_mock()
            self.assertEqual(start.launch_options(["--local"]), ["--local"])
            os.environ["_YT_RECS_LOCK_FD"] = "3"
            self.assertEqual(start.launch_options([]), [])
            choose.assert_not_called()

    def test_quit_without_setup_or_database(self):
        result = subprocess.run(
            [sys.executable, str(start.ROOT / "start.py")],
            input="q\n",
            text=True,
            capture_output=True,
            env={"HOME": str(self.root)},
            timeout=5,
            check=True,
        )
        self.assertIn("--chatgpt", result.stdout)
        self.assertFalse(list(self.root.iterdir()))

    def test_menu_update_survives_reexec_without_reopening(self):
        with (
            patch.object(sys, "argv", ["start.py"]),
            patch("builtins.input", return_value="4") as choose,
            patch("start.checkout_lock", side_effect=RuntimeError("stop")),
            contextlib.chdir(Path.cwd()),
        ):
            with self.assertRaisesRegex(RuntimeError, "stop"):
                start.main()
            with patch("os.execve") as execute:
                start.restart(5)
            self.assertEqual(execute.call_args.args[1][2:], ["--chatgpt"])
            choose.assert_called_once()


class KeyringTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}, clear=True))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch("chatgpt_setup.choose_client", return_value=setup.MANAGED))
        self.saved = self.home / ".config/yt-recs/tunnel-id"
        self.saved.parent.mkdir(parents=True)
        self.saved.write_text(ID)
        self.runner = Mock()
        self.store = {}
        self.calls = []

        def service(command, **kwargs):
            action, tunnel = command[1], command[-1]
            self.calls.append((action, tunnel))
            self.assertNotIn(KEY, repr(command))
            self.assertNotIn(KEY, repr(os.environ))
            self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
            if action == "store":
                self.store[tunnel] = kwargs["input"]
            elif action == "clear":
                self.store.pop(tunnel, None)
            elif tunnel not in self.store:
                return subprocess.CompletedProcess(command, 1, b"")
            return subprocess.CompletedProcess(command, 0, self.store.get(tunnel, b""))

        self.enterContext(patch("tunnel_keys.SECRET_TOOL", Path(sys.executable)))
        self.service = self.enterContext(patch("tunnel_keys.subprocess.run", side_effect=service))

    def test_store_after_local_check_then_reuse_without_input(self):
        with (
            patch("getpass.getpass", return_value=KEY) as prompt,
            patch("builtins.input", side_effect=["y"]) as answer,
        ):
            self.runner.side_effect = lambda *a, **kw: self.assertEqual(self.store, {})
            setup.configure(3, self.runner, False)
            self.assertEqual(self.store, {ID: KEY.encode()})
            self.runner.side_effect = None
            command, env = setup.configure(3, self.runner, False)
            self.assertEqual(env[setup.KEY], KEY)
            self.assertIn(ID, command)
            prompt.assert_called_once()
            answer.assert_called_once()
        self.assertNotIn(KEY, self.output.getvalue() + repr(command))
        self.assertEqual(list(self.saved.parent.iterdir()), [self.saved])
        self.assertEqual(self.saved.read_text(), ID)

    def test_unavailable_keyring_or_declined_storage_keeps_key_temporary(self):
        for failure in (OSError(), subprocess.TimeoutExpired("secret-tool", 1), None):
            with (
                self.subTest(failure=failure),
                patch("getpass.getpass", return_value=KEY),
                patch("builtins.input", return_value="n"),
            ):
                if failure:
                    self.service.side_effect = failure
                else:
                    self.service.side_effect = None
                    self.service.return_value = subprocess.CompletedProcess([], 1, b"")
                _, env = setup.configure(3, self.runner, False)
                self.assertEqual(env[setup.KEY], KEY)
                self.assertEqual(self.store, {})
                self.assertNotIn(KEY, self.output.getvalue() + self.saved.read_text())

    def test_change_and_forget_are_scoped_to_the_selected_tunnel(self):
        self.store[ID] = b"sk-previous"
        with (
            patch("builtins.input", side_effect=[SECOND, "y"]),
            patch("getpass.getpass", return_value=KEY),
        ):
            setup.configure(3, self.runner, True, change=True)
        self.assertEqual(self.saved.read_text().strip(), SECOND)
        self.assertEqual(self.store, {ID: b"sk-previous", SECOND: KEY.encode()})
        with (
            patch.object(sys, "argv", ["start.py", "--forget-chatgpt-key"]),
            patch("builtins.input", return_value="y"),
            patch("start.prepare_python") as install,
            patch("launch_guard.preferences") as preferences,
        ):
            start.main()
            install.assert_not_called()
            preferences.assert_not_called()
        self.assertEqual(self.store, {ID: b"sk-previous"})
        self.assertEqual(self.saved.read_text().strip(), SECOND)

    def test_failed_check_does_not_replace_existing_key(self):
        self.store[ID] = b"sk-previous"
        self.runner.side_effect = subprocess.CalledProcessError(1, ["doctor"])
        with (
            patch("builtins.input", side_effect=[""]),
            patch("getpass.getpass", return_value=KEY),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            setup.configure(3, self.runner, True, change=True)
        self.assertEqual(self.store, {ID: b"sk-previous"})
        self.assertNotIn(KEY, self.output.getvalue())

    def test_bad_keyring_value_and_failed_save_do_not_leak_or_replace(self):
        self.store[ID] = b"sk-invalid\ncredential"
        self.service.side_effect = [
            subprocess.CompletedProcess([], 0, self.store[ID]),
            subprocess.CompletedProcess([], 1, KEY.encode()),
        ]
        with patch("getpass.getpass", return_value=KEY), patch("builtins.input", return_value="y"):
            _, env = setup.configure(3, self.runner, False)
        self.assertEqual(env[setup.KEY], KEY)
        self.assertIn("Could not confirm keyring storage", self.output.getvalue())
        self.assertNotIn("sk-", self.output.getvalue() + self.saved.read_text())

    def test_replacement_uses_same_id_and_forget_requires_confirmation(self):
        self.store[ID] = b"sk-old"
        with (
            patch("getpass.getpass", return_value=KEY),
            patch("builtins.input", side_effect=["", "y", "n"]),
        ):
            setup.configure(3, self.runner, True, change=True)
            setup.forget_key()
        self.assertEqual(self.store, {ID: KEY.encode()})
        self.assertEqual(self.calls, [("store", ID)])

    def test_unreadable_key_is_not_reported_as_removed(self):
        self.service.side_effect = OSError("unavailable")
        with (
            patch("builtins.input", return_value="y"),
            self.assertRaisesRegex(SystemExit, "could not remove"),
        ):
            setup.forget_key()
