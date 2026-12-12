"""Opt-in Linux Secret Service storage for a tunnel's runtime key."""

import os
import subprocess
from pathlib import Path

# Use the system helper, independent of PATH and checkout-local programs.
SECRET_TOOL = Path("/usr/bin/secret-tool")


def available():
    return SECRET_TOOL.is_file() and os.access(SECRET_TOOL, os.X_OK)


def _request(action, tunnel, secret=b""):
    command = [SECRET_TOOL, action]
    if action == "store":
        command.append("--label=ChatGPT tunnel for yt-recs")
    command.extend(["application", "yt-recs", "purpose", "openai-tunnel", "tunnel", tunnel])
    try:
        return subprocess.run(
            command,
            input=secret,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        # Helper output and exception objects may contain sensitive data.
        return None


def lookup(tunnel):
    if not available():
        return None
    result = _request("lookup", tunnel)
    if result is None or result.returncode:
        return None
    try:
        return result.stdout.decode("ascii")
    except UnicodeDecodeError:
        return None


def save(tunnel, key):
    result = _request("store", tunnel, key.encode("ascii"))
    return result is not None and result.returncode == 0


def forget(tunnel):
    # The helper clears unlocked matches. Request the matching item first
    # so the desktop can unlock it, and never claim success on a failed read.
    if not lookup(tunnel):
        return False
    result = _request("clear", tunnel)
    return result is not None and result.returncode == 0
