"""Opt-in Linux Secret Service storage for the tunnel and TMDB credentials."""

import json
import os
import subprocess
from pathlib import Path

# Use the system helper, independent of PATH and checkout-local programs.
SECRET_TOOL = Path("/usr/bin/secret-tool")
BUSCTL = Path("/usr/bin/busctl")
ROOT = "/org/freedesktop/secrets"


def available():
    return all(path.is_file() and os.access(path, os.X_OK) for path in (SECRET_TOOL, BUSCTL))


# A separate identity keeps TMDB independent of every tunnel, including its name.
TMDB = object()


def _attributes(tunnel):
    if tunnel is TMDB:
        return ["application", "yt-recs", "purpose", "metadata", "provider", "tmdb"]
    return ["application", "yt-recs", "purpose", "openai-tunnel", "tunnel", tunnel]


def _request(action, tunnel, secret=b""):
    command = [SECRET_TOOL, action]
    if action == "store":
        name = "TMDB" if tunnel is TMDB else "ChatGPT tunnel"
        command.append(f"--label={name} for media-recs")
    command.extend(_attributes(tunnel))
    return _run(command, secret)


def _run(command, secret=b"", *, timeout=30):
    try:
        return subprocess.run(
            command,
            input=secret,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        # Helper output and exception objects may contain sensitive data.
        return None


def _matches(tunnel, *, default=False, timeout=30):
    # SearchItems returns object paths only. The service lists unlocked and
    # locked items separately. The default collection returns one list.
    if not available():
        return None
    interface = "Collection" if default else "Service"
    result = _run(
        [
            BUSCTL,
            "--user",
            "--json=short",
            "call",
            "org.freedesktop.secrets",
            ROOT + "/aliases/default" if default else ROOT,
            f"org.freedesktop.Secret.{interface}",
            "SearchItems",
            "a{ss}",
            "3",
            *_attributes(tunnel),
        ],
        timeout=timeout,
    )
    if result is None or result.returncode:
        return None
    try:
        reply = json.loads(result.stdout)
    except ValueError:
        return None
    signature = "ao" if default else "aoao"
    if not isinstance(reply, dict) or reply.get("type") != signature:
        return None
    groups = reply.get("data")
    if not isinstance(groups, list) or len(groups) != len(signature) // 2:
        return None
    if not all(isinstance(group, list) for group in groups):
        return None
    return [path for group in groups for path in group]


def tmdb_configuration(*, timeout=30):
    # SearchItems includes locked entries. Never retrieve or unlock one for a status read.
    matches = _matches(TMDB, timeout=timeout)
    if matches is None:
        return "unavailable"
    if not matches:
        return "not_configured"
    return "configured" if len(matches) == 1 else "ambiguous"


def tmdb_configured():
    return tmdb_configuration() == "configured"


def lookup(tunnel):
    matches = _matches(tunnel)
    if not matches or len(matches) != 1:
        return None
    result = _request("lookup", tunnel)
    if result is None or result.returncode:
        return None
    try:
        return result.stdout.decode("ascii")
    except UnicodeDecodeError:
        return None


def save(tunnel, key):
    # Store replaces only in the default collection. Never create a second
    # copy when the desktop default has changed.
    matches = _matches(tunnel)
    if matches is None or len(matches) > 1:
        return False
    if matches and _matches(tunnel, default=True) != matches:
        return False
    result = _request("store", tunnel, key.encode("ascii"))
    return result is not None and result.returncode == 0 and lookup(tunnel) == key


def forget(tunnel):
    # Let the desktop unlock a unique item. A successful read is sufficient
    # even if its contents are malformed. Clear skips locked items.
    matches = _matches(tunnel)
    if not matches or len(matches) != 1:
        return False
    read = _request("lookup", tunnel)
    if read is None or read.returncode:
        return False
    result = _request("clear", tunnel)
    return result is not None and result.returncode == 0 and _matches(tunnel) == []
