"""Interactive OpenAI Secure MCP Tunnel setup for the Linux launcher."""

import getpass
import hashlib
import http.client
import io
import json
import os
import platform
import re
import sys
import tempfile
import time
import warnings
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

import tunnel_keys

TUNNEL_ID = re.compile(r"tunnel_(?:[a-z0-9]{4}_)?[a-z0-9]{32}")
REPO = "openai/tunnel-client"
MANAGED = Path(".venv/bin/tunnel-client")
SETTINGS = "https://platform.openai.com/settings/organization/tunnels"
KEY = "CONTROL_PLANE_API_KEY"
TRANSPORT = ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "CA_BUNDLE")
# start.py runs in the checkout root, even when the path contains spaces.
# Keep the runtime key and any proxy credentials out of the stdio child.
MCP_COMMAND = (
    "/usr/bin/env "
    + " ".join(f"-u {name}" for name in (KEY, *TRANSPORT))
    + " .venv/bin/python agents.py"
)


def download(url, limit):
    with urlopen(url, timeout=30) as response:
        if not response.geturl().startswith("https://"):
            sys.exit("Expected HTTPS for the tunnel client download.")
        data = response.read(limit + 1)
    if len(data) > limit:
        sys.exit("Tunnel client download exceeded its size limit.")
    return data


def replace_file(path, data, mode):
    # Only publish a complete file. Keep any previous installation on failure.
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        staged = Path(folder) / path.name
        staged.write_bytes(data)
        staged.chmod(mode)
        staged.replace(path)


def install_client():
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine())
    if not arch or sys.platform != "linux":
        sys.exit("Install the official tunnel-client in ~/.local/bin for this platform.")
    print("Checking the latest OpenAI tunnel-client release…")
    release = download(f"https://api.github.com/repos/{REPO}/releases/latest", 2_000_000)
    tag = json.loads(release).get("tag_name")
    if not isinstance(tag, str) or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        sys.exit("Unexpected tunnel-client release tag.")
    base = f"https://github.com/{REPO}/releases/download/{tag}"
    name = f"tunnel-client-{tag}-linux-{arch}.zip"
    print(f"Downloading {name} and checking SHA-256…")
    sums = download(f"{base}/SHA256SUMS.txt", 3_000_000).decode()
    matches = re.findall(rf"^([a-f0-9]{{64}})[ \t]+\*?{re.escape(name)}$", sums, re.M)
    if len(matches) != 1:
        sys.exit("Expected one published checksum for the tunnel client.")
    data = download(f"{base}/{name}", 120_000_000)
    if hashlib.sha256(data).hexdigest() != matches[0]:
        sys.exit("Tunnel client checksum mismatch. Nothing installed.")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if archive.namelist().count("tunnel-client") != 1:
            sys.exit("Missing or ambiguous tunnel-client in release.")
        with archive.open("tunnel-client") as member:
            binary = member.read(100_000_001)
    if not 0 < len(binary) <= 100_000_000:
        sys.exit("Unexpected tunnel-client binary size.")
    replace_file(MANAGED, binary, 0o700)


def choose_client(prepare):
    for client in (
        MANAGED,
        Path.home() / ".local/bin/tunnel-client",
        Path("/usr/bin/tunnel-client"),
    ):
        if client.is_file() and os.access(client, os.X_OK):
            print(f"Using {client}")
            if (
                client == MANAGED
                and prepare
                and confirm("Refresh from the latest official release?")
            ):
                install_client()
            return client
    if not confirm(f"Install OpenAI's tunnel-client from GitHub into {MANAGED}?"):
        sys.exit("Setup cancelled. Run ./start.py to use the library locally.")
    install_client()
    return MANAGED


def confirm(question):
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def tunnel_id(previous):
    print(f"Open {SETTINGS}")
    print("Create a dedicated media-recs tunnel and associate your private ChatGPT workspace.")
    print("Anyone with access to this tunnel can read your library and add recommendations.")
    while True:
        default = f" [Enter to reuse {previous}]" if previous else ""
        value = input(f"Tunnel ID{default}: ").strip() or previous
        if TUNNEL_ID.fullmatch(value):
            return value
        print("Copy the complete ID starting with tunnel_ from OpenAI.")


def saved_tunnel():
    path = Path.home() / ".config/yt-recs/tunnel-id"
    value = path.read_text().strip() if path.is_file() else ""
    return path, value if TUNNEL_ID.fullmatch(value) else ""


def forget_key():
    _, selected = saved_tunnel()
    if not selected:
        sys.exit("No tunnel selected. Use --configure-chatgpt first.")
    if not confirm(f"Remove the saved runtime key for {selected} from the desktop keyring?"):
        return
    if not tunnel_keys.forget(selected):
        sys.exit(
            "No saved key found or the desktop keyring could not remove it. Unlock the keyring and check for duplicate entries."
        )
    print("Removed the saved key. The tunnel ID is still selected.")


def valid_key(key):
    return bool(
        key and key.startswith("sk-") and key.isascii() and key.isprintable() and " " not in key
    )


def runtime_key():
    print("Open https://platform.openai.com/settings/organization/api-keys")
    print("Use a runtime key with Tunnels Read and Use. Keep the owner key private.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            key = getpass.getpass("Runtime API key (hidden): ").strip()
        except getpass.GetPassWarning:
            sys.exit("Cannot hide key input. Run setup in an interactive terminal.")
    if not valid_key(key):
        sys.exit("Expected an OpenAI runtime key starting with sk- and no spaces.")
    return key


def configure(lock, run, prepare, change=False):
    print("\nChatGPT setup • Ctrl+C to cancel")
    try:
        client = choose_client(prepare and not change)
        path, previous = saved_tunnel()
        selected = tunnel_id(previous) if change or not previous else previous
        saved_key = None if change else tunnel_keys.lookup(selected)
        reuse = valid_key(saved_key)
        if reuse:
            print("Using the saved tunnel key. Use --configure-chatgpt to change it.")
        elif not tunnel_keys.available():
            print("Key storage unavailable. Install secret-tool and busctl to save a key.")
        elif not change:
            print("No usable key found. Check that your desktop keyring is unlocked.")
        # Do not load other tunnel profiles, extra MCP targets or endpoint overrides.
        allowed = ("HOME", "PATH", "LANG", "YT_RECS_DB", "_YT_RECS_SAVED_DB", *TRANSPORT)
        env = {k: os.environ[k] for k in allowed if k in os.environ}
        env[KEY] = saved_key if reuse else runtime_key()
    except EOFError:
        sys.exit("Setup cancelled. Run ./start.py --chatgpt in a terminal.")
    except (ValueError, zipfile.BadZipFile, http.client.HTTPException) as error:
        sys.exit(f"Could not read setup data. {error}")
    options = [
        "--control-plane.tunnel-id",
        selected,
        "--health.listen-addr",
        "127.0.0.1:0",
        "--mcp.command",
        MCP_COMMAND,
    ]
    run(lock, client, "doctor", "--explain", *options, env=env, timeout=45)
    if previous != selected:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        replace_file(path, (selected + "\n").encode(), 0o600)
    if not reuse and tunnel_keys.available():
        try:
            store = confirm("Save or replace this tunnel's runtime key in your desktop keyring?")
        except EOFError:
            store = False
        if store:
            if tunnel_keys.save(selected, env[KEY]):
                print("Runtime key saved in the desktop keyring.")
            else:
                print(
                    "Could not confirm keyring storage. Check for duplicates or an entry outside the default keyring."
                )
        elif change:
            print("Any existing keyring entry is unchanged.")
    print("Local configuration checked. A live ChatGPT tool call still needs testing.")
    if prepare:
        print("Run ./start.py --chatgpt to start both processes.")
    return [client, "run", *options], env


class Rejected(SystemExit):
    """The control plane rejected this connection."""


@dataclass(frozen=True)
class PollHealth:
    last_success: float | None = None
    activity: tuple[str, float, float] | None = None

    @property
    def connected(self):
        return self.last_success is not None


class PollWatchdog:
    """Convert a client event to a monotonic deadline once per tunnel process."""

    def __init__(self):
        self.activity = None
        self.restart_at = self.active_until = time.monotonic() + 60

    def update(self, health):
        now = time.monotonic()
        # Keep the previous event across missing probes. A clock adjustment
        # must not buy more time for the same frozen response.
        if health.activity is not None and health.activity != self.activity:
            self.activity = health.activity
            _, stamp, window = self.activity
            self.active_until = now + (stamp + window - time.time())
            self.restart_at = max(self.restart_at, self.active_until)
        return health.connected and now < self.active_until


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        when = datetime.fromisoformat(value)
        return when.timestamp() if when.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def observation(status, details):
    # Only client activity advances the watchdog. The HTTP response's
    # snapshot time changes even if the polling loop has stopped.
    state = status.get("state")
    now = time.time()
    success = timestamp(details.get("last_success"))
    if (
        state == "backoff"
        or details.get("consecutive_failures") != 0
        or (success is not None and success > now)
    ):
        success = None
    if state in ("idle", "backpressured"):
        # observed_at is optional. Only a successful client poll can stand
        # in for it, never the time the HTTP response was received.
        stamp = timestamp(status["observed_at"]) if "observed_at" in status else success
        window = 60
    elif state in ("backoff", "polling"):
        stamp = timestamp(details.get("next_retry" if state == "backoff" else "last_attempt"))
        # tunnel-client allows a one-minute Retry-After and ten-minute polls.
        deadline = details.get("deadline_seconds", 35)
        if type(deadline) not in (int, float) or not 0 < deadline <= 600:
            return PollHealth()
        window = deadline + 5  # Allow one more probe after the poll finishes.
    else:
        return PollHealth()

    if stamp is None or stamp > now + (60 if state == "backoff" else 0) or stamp + window <= now:
        return PollHealth()
    return PollHealth(success, (state, stamp, window))


def poll_health(url_file):
    # The client can report readiness before the first successful OpenAI poll.
    try:
        url = url_file.read_text().strip()
    except FileNotFoundError:
        return PollHealth()
    match = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})", url)
    if not match or not 1 <= int(match[1]) <= 65535:
        return PollHealth()
    for path in ("/readyz", "/health/control-plane"):
        connection = http.client.HTTPConnection("127.0.0.1", int(match[1]), timeout=1)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            if response.status != 200:
                return PollHealth()
            if path == "/health/control-plane":
                status = json.load(response)
                details = status.get("details") if isinstance(status, dict) else None
                if not isinstance(details, dict):
                    return PollHealth()
                if details.get("http_status") in (401, 403, 404):
                    raise Rejected(
                        "OpenAI rejected this tunnel. Check permissions or run ./start.py --configure-chatgpt."
                    )
                return observation(status, details)
        except (OSError, http.client.HTTPException, ValueError):
            return PollHealth()
        finally:
            connection.close()


def instructions():
    print("""
OpenAI polling confirmed. Keep this terminal running.
1. Open https://chatgpt.com/plugins and choose + → Add custom MCP server.
2. Name it media-recs. Select Tunnel and choose your dedicated tunnel.
3. Choose No authentication for stdio. Keep the plugin private, create it and install it.
4. In ChatGPT, select @media-recs and ask it to call list_groups without making changes.
5. Verify list_groups under Agents → Latest operations in the owner UI (actor stdio).
Press Ctrl+C here to stop the tunnel and owner UI.
""")
