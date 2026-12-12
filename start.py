#!/usr/bin/env python3
"""Prepare yt-recs and start the local owner interface."""

import argparse
import fcntl
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PYTHON = ".venv/bin/python"


def run(*args):
    subprocess.run(args, check=True)


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def check_source(update):
    if not Path(".git").exists() or not shutil.which("git"):
        if update:
            sys.exit("Updating requires Git and a checkout with an origin remote.")
        print("No Git checkout or Git executable. Using the local files.")
        return
    print("Checking origin/main…", flush=True)
    try:
        subprocess.run(
            [
                "git",
                "fetch",
                "--quiet",
                "--no-tags",
                "origin",
                "refs/heads/main:refs/remotes/origin/main",
            ],
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            timeout=15,
            check=True,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        if update:
            sys.exit("Could not fetch origin/main. Update cancelled.")
        print("Could not check for updates. Using the local checkout.", file=sys.stderr)
        return

    if update and (git("branch", "--show-current") != "main" or git("status", "--porcelain")):
        sys.exit("Update requires a clean main branch. Save your changes and switch to main.")
    target = git("rev-parse", "refs/remotes/origin/main")
    ahead, behind = map(int, git("rev-list", "--left-right", "--count", f"HEAD...{target}").split())
    if not ahead and not behind:
        print("Current commit matches origin/main.")
    elif not update:
        print(f"Compared with origin/main, HEAD is {behind} behind and {ahead} ahead.")
        if behind:
            print("To update, run ./start.py --update on a clean main branch.")
    elif ahead:
        sys.exit("Local commits found. Resolve the differences with origin/main before updating.")
    else:
        launcher = Path("start.py").read_bytes()
        run("git", "merge", "--ff-only", target)
        if Path("start.py").read_bytes() != launcher:
            # Run updated setup rules without applying another update.
            args = [arg for arg in sys.argv[1:] if arg != "--update"]
            os.execv(sys.executable, [sys.executable, "start.py", *args])


def prepare_python():
    if not Path(".venv").exists():
        run("uv", "venv", "--python", "3.12", ".venv")
    if not Path(".venv/pyvenv.cfg").is_file() or not Path(PYTHON).is_file():
        sys.exit("Incomplete .venv. Check the environment before trying again.")
    version = subprocess.check_output([PYTHON, "--version"], text=True).strip()
    if not version.startswith("Python 3.12."):
        sys.exit(f"Expected Python 3.12 in .venv. Found {version}.")
    run("uv", "pip", "install", "--python", PYTHON, "-r", "requirements.txt")
    run("uv", "pip", "check", "--python", PYTHON)


def fingerprint(*paths):
    digest = hashlib.sha256()
    for path in paths:
        files = sorted(path.rglob("*")) if path.is_dir() else [path]
        for file in files:
            if "node_modules" not in file.parts and file.is_file():
                digest.update(os.fsencode(file) + b"\0")
                digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def prepare_ui():
    stamp = Path(".venv/ui-build")
    inputs = fingerprint(
        Path("package.json"), Path("package-lock.json"), Path("vite.config.js"), Path("web")
    )
    dist = Path("dist")
    if (
        stamp.is_file()
        and (dist / "index.html").is_file()
        and stamp.read_text() == inputs + fingerprint(dist)
    ):
        print("Web interface is up to date.")
        return
    print("Preparing the web interface…", flush=True)
    run("npm", "ci", "--include=dev", "--ignore-scripts")
    run("npm", "run", "build")
    stamp.write_text(inputs + fingerprint(dist))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--update", action="store_true", help="fast-forward a clean main first")
    source.add_argument(
        "--offline", action="store_true", help="skip Git and use local package caches"
    )
    parser.add_argument(
        "--prepare", action="store_true", help="finish setup without starting the server"
    )
    args = parser.parse_args()
    os.chdir(ROOT)
    # Keep the checkout locked through setup and the owner server's lifetime.
    lock = os.open(".", os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("yt-recs is already running from this checkout.")
    for command in ("uv", "node", "npm"):
        if not shutil.which(command):
            sys.exit(f"Missing {command}. Install it and run ./start.py again.")
    if args.offline:
        os.environ.update(UV_OFFLINE="1", npm_config_offline="true")
    else:
        check_source(args.update)
    prepare_python()
    prepare_ui()
    run(PYTHON, "manage.py", "doctor")
    if not args.prepare:
        os.set_inheritable(lock, True)
        os.execv(PYTHON, [PYTHON, "app.py"])


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(f"Startup stopped. {exc.cmd[0]} exited with status {exc.returncode}.")
    except OSError as exc:
        sys.exit(f"Startup stopped. {exc}")
    except KeyboardInterrupt:
        sys.exit(130)
