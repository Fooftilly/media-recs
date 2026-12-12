import contextlib
import errno
import getpass
import hashlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

import chatgpt_setup as setup
import start
from launch_guard import write_json

ID = "tunnel_" + "a" * 32


class ChatGPTSetupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="test checkout ")))
        self.enterContext(contextlib.chdir(self.root))
        self.enterContext(patch.dict(os.environ, HOME=str(self.root)))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch("tunnel_keys.SECRET_TOOL", self.root / "absent-secret-tool"))
        self.saved = self.root / ".config/yt-recs/tunnel-id"
        setup.MANAGED.parent.mkdir(parents=True)

    @patch("platform.machine", return_value="x86_64")
    def test_verified_download_and_failed_refresh(self, _machine):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("tunnel-client", b"new client")
            z.writestr("other", b"unused")
        data = buf.getvalue()
        name = "tunnel-client-v1.2.3-linux-amd64.zip"
        sums = f"{hashlib.sha256(data).hexdigest()}  {name}\n".encode()
        release = b'{"tag_name":"v1.2.3"}'
        with patch("chatgpt_setup.download", side_effect=[release, sums, data]) as fetch:
            setup.install_client()
        self.assertEqual(
            fetch.call_args.args[0],
            f"https://github.com/openai/tunnel-client/releases/download/v1.2.3/{name}",
        )
        self.assertEqual(setup.MANAGED.read_bytes(), b"new client")
        self.assertEqual(setup.MANAGED.stat().st_mode & 0o777, 0o700)
        self.assertFalse((setup.MANAGED.parent / "other").exists())
        for responses in ([release, sums, b"invalid"], [release, sums * 2], [release, b""]):
            with (
                patch("chatgpt_setup.download", side_effect=responses),
                self.assertRaisesRegex(SystemExit, "checksum"),
            ):
                setup.install_client()
            self.assertEqual(setup.MANAGED.read_bytes(), b"new client")

    def test_declined_download_or_visible_key_prompt_stops(self):
        with (
            patch("pathlib.Path.is_file", return_value=False),
            patch("builtins.input", return_value="n"),
            patch("chatgpt_setup.download") as download,
            self.assertRaisesRegex(SystemExit, "cancelled"),
        ):
            setup.choose_client(False)
        download.assert_not_called()
        with (
            patch("getpass.getpass", side_effect=getpass.GetPassWarning),
            self.assertRaisesRegex(SystemExit, "Cannot hide"),
        ):
            setup.runtime_key()

    def test_guided_setup_reuses_id_and_keeps_credentials_out_of_files_and_agent(self):
        binary = self.root / ".local/bin/tunnel-client"
        binary.parent.mkdir(parents=True)
        binary.touch(mode=0o700)
        runner = Mock()
        secret = "sk-example-credential"
        transport = {
            "HTTP_PROXY": "http://proxy.example:8080",
            "HTTPS_PROXY": "http://proxy.example:8443",
            "NO_PROXY": "localhost,127.0.0.1",
            "CA_BUNDLE": "/etc/example/ca.pem",
        }
        with (
            patch.dict(
                os.environ,
                transport,
                CONTROL_PLANE_BASE_URL="ignored",
                TUNNEL_CLIENT_PROFILE="ignored",
                MCP_SERVER_URL="ignored",
                MCP_COMMAND="ignored",
                YT_RECS_DB="custom.sqlite",
                YT_RECS_AGENT_KEY="owner-only",
            ),
            patch("builtins.input", side_effect=["incorrect", ID]),
            patch("getpass.getpass", return_value=secret),
        ):
            setup.configure(3, runner, True)
            cmd, env = setup.configure(3, runner, False)
        self.assertEqual(self.saved.read_text().strip(), ID)
        self.assertEqual(self.saved.stat().st_mode & 0o777, 0o600)
        self.assertEqual(runner.call_args.args[:4], (3, binary, "doctor", "--explain"))
        self.assertEqual(cmd, [binary, "run", *runner.call_args.args[4:]])
        self.assertIn(ID, cmd)
        self.assertNotIn(secret, repr(cmd) + self.output.getvalue())
        self.assertEqual(env[setup.KEY], secret)
        blocked = {
            "MCP_SERVER_URL",
            "MCP_COMMAND",
            "CONTROL_PLANE_BASE_URL",
            "TUNNEL_CLIENT_PROFILE",
            "YT_RECS_AGENT_KEY",
        }
        for child_env in (env, *(call.kwargs["env"] for call in runner.call_args_list)):
            self.assertLessEqual(transport.items(), child_env.items())
            self.assertFalse(blocked & child_env.keys())
        # Run the actual configured command with a stand-in for the stdio server.
        Path(".venv/bin/python").symlink_to(sys.executable)
        Path("agents.py").write_text(
            "import os\nassert 'CONTROL_PLANE_API_KEY' not in os.environ\n"
            f"assert not {set(transport)!r} & os.environ.keys()\n"
            "assert os.environ['YT_RECS_DB']=='custom.sqlite'"
        )
        subprocess.run(cmd[cmd.index("--mcp.command") + 1].split(), check=True, env=env, timeout=5)

    def test_direct_connection_does_not_invent_network_settings(self):
        runner = Mock()
        with (
            patch.dict(os.environ, {"HOME": str(self.root)}, clear=True),
            patch("chatgpt_setup.choose_client", return_value=setup.MANAGED),
            patch("builtins.input", return_value=ID),
            patch("getpass.getpass", return_value="sk-example"),
        ):
            _, env = setup.configure(3, runner, False)
        self.assertEqual(env, {"HOME": str(self.root), setup.KEY: "sk-example"})
        self.assertEqual(runner.call_args.kwargs["env"], env)

    def test_failed_doctor_preserves_previous_id_and_never_launches(self):
        self.saved.parent.mkdir(parents=True)
        self.saved.write_text(ID)
        with (
            patch("chatgpt_setup.choose_client", return_value=setup.MANAGED),
            patch("builtins.input", return_value="tunnel_abcd_" + "b" * 32),
            patch("getpass.getpass", return_value="sk-example"),
            patch("start.run", side_effect=subprocess.CalledProcessError(1, ["doctor"])),
            patch("start.process") as process,
            self.assertRaises(subprocess.CalledProcessError),
        ):
            start.chatgpt(3, False, change=True)
        process.assert_not_called()
        self.assertEqual(self.saved.read_text(), ID)

    def test_no_network_or_owner_server_during_prepare_after_diagnostics(self):
        with (
            patch("chatgpt_setup.configure", return_value=([], {})),
            patch("start.process") as process,
        ):
            start.chatgpt(3, True)
        process.assert_not_called()

    def test_readiness_alone_does_not_prove_a_successful_poll(self):
        path = Path("health.url")
        with patch("http.client.HTTPConnection") as http:
            path.write_text("http://example.org:80")
            self.assertFalse(setup.poll_health(path).connected)
            http.assert_not_called()
            path.write_text("http://127.0.0.1:54321\n")
            response = http.return_value.getresponse.return_value
            response.status = 200
            response.read.side_effect = [
                b'{"details":{}}',
                *[
                    json.dumps(
                        {
                            "state": "idle",
                            "observed_at": datetime.now(UTC).isoformat(),
                            "details": {
                                "last_success": datetime.now(UTC).isoformat(),
                                "consecutive_failures": failures,
                            },
                        }
                    ).encode()
                    for failures in (1, 0)
                ],
            ]
            self.assertFalse(setup.poll_health(path).connected)
            self.assertFalse(setup.poll_health(path).connected)
            self.assertTrue(setup.poll_health(path).connected)
            http.assert_called_with("127.0.0.1", 54321, timeout=1)
            response.read.side_effect = [b'{"details":{"http_status":403}}']
            with self.assertRaisesRegex(SystemExit, "rejected"):
                setup.poll_health(path)
            response.status = 503
            self.assertFalse(setup.poll_health(path).connected)

    def supervise_polls(self, snapshot, until, wall=lambda t: t, *, first_exit=None):
        # Run the real supervisor and HTTP parser on a virtual clock.
        now = 0.0
        attempts = []
        reports = []

        def advance(seconds):
            nonlocal now
            now += seconds

        @contextlib.contextmanager
        def launch(*args, **kwargs):
            attempts.append(now)
            args[-1].write_text("http://127.0.0.1:54321")

            def poll():
                if len(attempts) == 1 and first_exit is not None and now >= first_exit:
                    return 5
                return None

            yield Mock(poll=poll, returncode=5)

        owner = Mock(poll=lambda: None if now < until else 0, returncode=0)
        with (
            patch("chatgpt_setup.configure", return_value=([], {})),
            patch("http.client.HTTPConnection") as http,
            patch("start.owner_service", return_value=contextlib.nullcontext(owner)) as ui,
            patch("start.process", launch),
            patch("time.monotonic", lambda: now),
            patch("time.time", lambda: wall(now)),
            patch("time.sleep", advance),
            patch("launch_guard.write_json", lambda _, state: reports.append((now, state.copy()))),
            self.assertRaisesRegex(SystemExit, "Owner UI exited"),
        ):
            response = http.return_value.getresponse.return_value
            response.status = 200
            response.read.side_effect = lambda: json.dumps(snapshot(now)).encode()
            start.chatgpt(3, False)
        ui.assert_called_once()
        return attempts, reports

    def test_exit_during_health_wait_starts_backoff_without_waiting_for_next_probe(self):
        attempts, reports = self.supervise_polls(lambda _: {}, 4, first_exit=0.1)
        self.assertEqual(len(attempts), 2)
        self.assertAlmostEqual(attempts[1], 1.4)
        self.assertTrue(any(s.get("error") == "Tunnel exited with status 5." for _, s in reports))

    def test_status_write_failure_does_not_restart_healthy_children(self):
        children = []
        spawn = subprocess.Popen
        published = []
        clock = Mock()
        clock.time.return_value = 100
        clock.monotonic.side_effect = range(100)

        def launch(args, **kwargs):
            child = spawn([sys.executable, "-c", "import time; time.sleep(60)"], **kwargs)
            children.append(child)
            return child

        def publish(path, state):
            if state["state"] == "Connected":
                self.assertEqual([child.poll() for child in children], [None, None])
                if state["last_success"] < 100:
                    raise OSError(errno.ENOSPC, "No space left on device")
            write_json(path, state)
            published.append(json.loads(path.read_text()))

        with (
            tempfile.TemporaryFile() as lock,
            patch("start.time", clock),
            patch("start.subprocess.Popen", launch),
            patch("chatgpt_setup.configure", return_value=(["test-tunnel"], {})),
            patch("chatgpt_setup.instructions"),
            patch(
                "chatgpt_setup.poll_health",
                side_effect=[
                    setup.PollHealth(98),
                    setup.PollHealth(99),
                    setup.PollHealth(100),
                    SystemExit("finished"),
                ],
            ),
            patch("launch_guard.write_json", publish),
            contextlib.redirect_stderr(io.StringIO()) as warnings,
            self.assertRaisesRegex(SystemExit, "finished"),
        ):
            start.chatgpt(lock.fileno(), False)
        self.assertEqual(len(children), 2)
        self.assertEqual([s["state"] for s in published], ["Starting", "Connecting", "Connected"])
        self.assertEqual(published[-1]["attempts"], 1)
        self.assertEqual(published[-1]["last_success"], 100)
        self.assertEqual(warnings.getvalue().count("No space left on device"), 1)

    def test_rate_limits_allow_scheduled_retry_and_poll_to_finish(self):
        def timestamp(t):
            return datetime.fromtimestamp(t, UTC).isoformat().replace("+00:00", "Z")

        def snapshot(now):
            if now < 30 or now >= 154:
                return {
                    "state": "idle",
                    "observed_at": timestamp(now),
                    "details": {"last_success": timestamp(now), "consecutive_failures": 0},
                }
            if 104 <= now < 124:
                return {}  # Miss the retry boundary without losing the last known schedule.
            details = {
                "consecutive_failures": 1 if now < 60 else 2,
                "http_status": 429,
                "deadline_seconds": 35,
                "last_success": timestamp(28),
            }
            if now < 120:
                details["next_retry"] = timestamp(60 if now < 60 else 120)
                return {"state": "backoff", "details": details}
            details["last_attempt"] = timestamp(120)
            return {"state": "polling", "details": details}

        attempts, reports = self.supervise_polls(snapshot, 158)
        self.assertEqual(attempts, [0])
        self.assertEqual(reports[-1][1]["state"], "Connected")
        self.assertTrue(all(s["state"] == "Interrupted" for t, s in reports if 30 <= t < 154))

    def test_frozen_success_expires_and_stopped_or_invalid_polls_do_not_connect(self):
        stamp = "1970-01-01T00:00:00Z"
        for state in ("idle", "backpressured", "stopped", "polling"):
            with self.subTest(state=state):
                snapshot = {
                    "state": state,
                    "observed_at": stamp,
                    "details": {
                        "last_success": stamp,
                        "consecutive_failures": 0,
                        "last_attempt": stamp,
                        "deadline_seconds": -1,
                    },
                }
                attempts, reports = self.supervise_polls(lambda _, value=snapshot: value, 65)
                self.assertEqual(attempts, [0, 61])
                connected = [s for _, s in reports if s["state"] == "Connected"]
                self.assertEqual(bool(connected), state in ("idle", "backpressured"))
                self.assertTrue(all(s["last_success"] == 0 for s in connected))

    def test_recent_success_without_optional_observation_time(self):
        for state in ("idle", "backpressured"):
            with self.subTest(state=state):

                def snapshot(now, state=state):
                    return {
                        "state": state,
                        "details": {
                            "last_success": datetime.fromtimestamp(min(now, 80), UTC).isoformat(),
                            "consecutive_failures": 0,
                        },
                    }

                attempts, reports = self.supervise_polls(snapshot, 145)
                self.assertEqual(attempts, [0, 141])
                self.assertEqual(reports[-1][1]["last_success"], 80)
                self.assertTrue(all(s["state"] == "Connected" for t, s in reports if 0 < t < 140))

    def test_backward_clock_step_cannot_extend_frozen_health(self):
        for state, restart in (
            ("idle", 61),
            ("backpressured", 61),
            ("polling", 97),
            ("backoff", 101),
        ):
            with self.subTest(state=state):
                stamp = "1970-01-01T00:00:00Z"
                frozen = {
                    "state": state,
                    "observed_at": stamp,
                    "details": {
                        "last_attempt": stamp,
                        "last_success": stamp,
                        "consecutive_failures": 0,
                        "deadline_seconds": 35 if state == "backoff" else 90,
                        "next_retry": "1970-01-01T00:01:00Z",
                    },
                }
                attempts, _ = self.supervise_polls(
                    lambda t, response=frozen: {} if t == 50 else response,
                    restart + 3,
                    wall=lambda t: t if t < 50 else t - 40,
                )
                self.assertEqual(attempts, [0, restart])

    def test_advancing_backpressure_is_progress_without_another_success(self):
        def snapshot(now):
            return {
                "state": "backpressured",
                "observed_at": datetime.fromtimestamp(now, UTC).isoformat(),
                "details": {"last_success": "1970-01-01T00:00:00Z", "consecutive_failures": 0},
            }

        attempts, reports = self.supervise_polls(snapshot, 180)
        self.assertEqual(attempts, [0])
        self.assertEqual(reports[-1][1]["state"], "Connected")
        self.assertEqual(reports[-1][1]["last_success"], 0)

    def test_stalled_tunnel_restarts_even_if_schedule_is_frozen(self):
        for health, restart in (
            ({}, 61),
            ({"state": "backoff", "details": {"next_retry": "invalid"}}, 61),
            ({"state": "backoff", "details": {"next_retry": "2099-01-01T00:00:00Z"}}, 61),
            (
                {
                    "state": "backoff",
                    "details": {"next_retry": "1970-01-01T00:01:00Z", "deadline_seconds": 35},
                },
                101,
            ),
            (
                {
                    "state": "polling",
                    "details": {"last_attempt": "1970-01-01T00:00:00Z", "deadline_seconds": 90},
                },
                97,
            ),
        ):
            with self.subTest(health=health):
                attempts, _ = self.supervise_polls(lambda _, value=health: value, restart + 3)
                self.assertEqual(attempts, [0, restart])

    def launch_supervisor(self, health=""):
        entry = f"""
import sys, signal
sys.path.insert(0, {str(start.ROOT)!r})
import start, chatgpt_setup
start.PYTHON = sys.executable
signal.signal(signal.SIGINT, start.interrupted)
signal.signal(signal.SIGTERM, start.interrupted)
chatgpt_setup.configure = lambda *args: ([sys.executable, 'tunnel.py'], {{'CONTROL_PLANE_API_KEY':'test'}})
{health}
start.chatgpt(start.checkout_lock(), False)
"""
        return subprocess.Popen(
            [sys.executable, "-c", entry],
            env={k: v for k, v in os.environ.items() if k != setup.KEY},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def test_interrupt_drains_active_metadata_before_unlocking(self):
        from library import Library
        from tests.support import VIDEO

        library = Library(self.root / "library.sqlite3")
        library.insert([(VIDEO, "Example", "")], source="owner")
        # Run the actual owner lifespan and queue. Replace only the external lookup.
        Path("app.py").write_text(f"""
import sys
sys.path.insert(0, {str(start.ROOT)!r})
import metadata, uvicorn
from app import owner_app
from library import Library

def fetch(item):
    result = metadata.run_bounded([sys.executable, "lookup.py"], timeout=10)
    result.check_returncode()
    return {{"title": result.stdout.strip()}}

metadata.fetch = fetch
uvicorn.run(owner_app(Library("library.sqlite3"), "test"), port=0)
""")
        Path("lookup.py").write_text("""
import os, time
from pathlib import Path
Path("lookup.pid").write_text(str(os.getpid()))
while not Path("release").exists():
    time.sleep(0.02)
print("Completed")
""")
        Path("tunnel.py").write_text("import signal; signal.pause()")
        with self.launch_supervisor() as supervisor:
            interrupted = False
            try:
                pid_file = Path("lookup.pid")
                deadline = time.monotonic() + 10
                while not pid_file.exists() or not pid_file.stat().st_size:
                    if supervisor.poll() is not None or time.monotonic() > deadline:
                        self.fail("Metadata lookup did not start")
                    time.sleep(0.02)
                lookup_pid = int(pid_file.read_text())
                self.assertEqual(os.getsid(lookup_pid), lookup_pid)
                supervisor.send_signal(signal.SIGINT)
                interrupted = True
                # Keep the separate lookup alive past the setup-command kill deadline.
                with self.assertRaises(subprocess.TimeoutExpired):
                    supervisor.wait(timeout=2.5)
                # Further interrupts must not cut the owner's cleanup short.
                for _ in range(2):
                    supervisor.send_signal(signal.SIGINT)
                    with self.assertRaises(subprocess.TimeoutExpired):
                        supervisor.wait(timeout=0.3)
                with self.assertRaisesRegex(SystemExit, "already running"):
                    start.checkout_lock()
            finally:
                Path("release").touch()
                if not interrupted and supervisor.poll() is None:
                    supervisor.terminate()
                supervisor.wait(timeout=10)
        self.assertEqual(supervisor.returncode, 128 + signal.SIGINT)
        with self.assertRaises(ProcessLookupError):
            os.kill(lookup_pid, 0)
        self.assertEqual(library.items()[0]["metadata"]["title"], "Completed")
        with library.connect() as db:
            self.assertIsNone(db.execute("SELECT active FROM runtime").fetchone()[0])
        os.close(start.checkout_lock())

    def test_owner_and_tunnel_stop_together_and_release_lock(self):
        # Exercise real process groups for an unexpected failure and SIGTERM.
        program = """
import os, pathlib, signal, sys, time
role = pathlib.Path(sys.argv[0]).stem
assert ('CONTROL_PLANE_API_KEY' in os.environ) == (role == 'tunnel')
pathlib.Path(role+'.pid').write_text(str(os.getpid()))
while not pathlib.Path('exit-'+role).exists():
    time.sleep(.02)
pathlib.Path('exit-'+role).unlink()
sys.exit(5)
"""
        for name in ("app", "tunnel"):
            Path(name + ".py").write_text(program)
        for failure in ("app", "tunnel", None):
            with self.subTest(failure=failure), self.launch_supervisor() as supervisor:
                files = [Path("app.pid"), Path("tunnel.pid")]
                try:
                    until = time.monotonic() + 5
                    while (
                        not all(f.exists() and f.stat().st_size for f in files)
                        and time.monotonic() < until
                    ):
                        time.sleep(0.02)
                    pids = [int(f.read_text()) for f in files]
                    with self.assertRaisesRegex(SystemExit, "already running"):
                        start.checkout_lock()
                    if failure == "tunnel":
                        Path("exit-tunnel").touch()
                        deadline = time.monotonic() + 5
                        while time.monotonic() < deadline and files[1].read_text().strip() in (
                            "",
                            str(pids[1]),
                        ):
                            time.sleep(0.02)
                        self.assertEqual(int(files[0].read_text()), pids[0])
                        new_pid = int(files[1].read_text())
                        self.assertNotEqual(new_pid, pids[1])
                        pids.append(new_pid)
                        supervisor.terminate()
                    elif failure:
                        Path("exit-" + failure).touch()
                    else:
                        supervisor.terminate()
                    output, _ = supervisor.communicate(timeout=6)
                    if failure:
                        self.assertIn("exited with status 5", output)
                    else:
                        self.assertEqual(supervisor.returncode, 128 + signal.SIGTERM)
                    for pid in pids:
                        with self.assertRaises(ProcessLookupError):
                            os.kill(pid, 0)
                    os.close(start.checkout_lock())
                finally:
                    if supervisor.poll() is None:
                        supervisor.terminate()
                        supervisor.wait(timeout=5)
                    for file in (*files, Path("exit-app"), Path("exit-tunnel")):
                        file.unlink(missing_ok=True)

    def test_shutdown_while_checking_health(self):
        for name in ("app.py", "tunnel.py"):
            Path(name).write_text("import time; time.sleep(20)")
        with self.launch_supervisor(
            "chatgpt_setup.poll_health=lambda _:start.interrupted(signal.SIGTERM,None)"
        ) as process:
            try:
                self.assertEqual(process.wait(timeout=6), 128 + signal.SIGTERM)
            finally:
                if process.poll() is None:
                    process.kill()
