#!/usr/bin/env python3
"""Prepare yt-recs and start the local owner interface."""

import argparse
import fcntl
import hashlib
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager, suppress
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PYTHON = ".venv/bin/python"
SHUTDOWN_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def checkout_lock():
    # A self-update must keep the same open file description through exec.
    inherited = os.environ.pop("_YT_RECS_LOCK_FD", None)
    if inherited is None:
        lock = os.open(".", os.O_RDONLY | os.O_DIRECTORY)
    else:
        lock = int(inherited)
        if not os.path.samestat(os.fstat(lock), os.stat(".")):
            sys.exit("The inherited lock does not belong to this checkout.")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("yt-recs is already running from this checkout.")
    os.set_inheritable(lock, True)
    return lock


@contextmanager
def process(lock, *args, capture=False, env=None):
    # Keep the lock even if the supervisor dies. Isolate each command so a
    # cancelled npm build also stops the shell and Vite processes it started.
    with subprocess.Popen(
        args,
        pass_fds=(lock,),
        start_new_session=True,
        stdout=subprocess.PIPE if capture else None,
        text=True,
        env=env,
    ) as child:
        try:
            yield child
        except BaseException:
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGTERM)
            with suppress(subprocess.TimeoutExpired):
                child.wait(timeout=2)
            # A wrapper may have exited while its children are still running.
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            child.wait()
            raise


def run(lock, *args, capture=False, timeout=None, env=None):
    with process(lock, *args, capture=capture, env=env) as child:
        output, _ = child.communicate(timeout=timeout)
        if child.returncode:
            raise subprocess.CalledProcessError(child.returncode, args)
        if capture:
            return output.strip()


def check_source(lock, update):
    def git(*args):
        return run(lock, "git", *args, capture=True)

    if not Path(".git").exists() or not shutil.which("git"):
        if update:
            sys.exit("Updating requires Git and a checkout with an origin remote.")
        print("No Git checkout or Git executable. Using the local files.")
        return
    print("Checking origin/main…", flush=True)
    try:
        run(
            lock,
            "git",
            "fetch",
            "--quiet",
            "--no-tags",
            "origin",
            "refs/heads/main:refs/remotes/origin/main",
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            timeout=15,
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
        run(lock, "git", "merge", "--ff-only", target)
        if Path("start.py").read_bytes() != launcher:
            restart(lock)


def restart(lock):
    # Run updated setup rules without applying another update.
    args = [arg for arg in sys.argv[1:] if arg != "--update"]
    os.execve(
        sys.executable,
        [sys.executable, "start.py", *args],
        {**os.environ, "_YT_RECS_LOCK_FD": str(lock)},
    )


def prepare_python(lock):
    if not Path(".venv").exists():
        run(lock, "uv", "venv", "--python", "3.12", ".venv")
    if not Path(".venv/pyvenv.cfg").is_file() or not Path(PYTHON).is_file():
        sys.exit("Incomplete .venv. Check the environment before trying again.")
    version = run(lock, PYTHON, "--version", capture=True)
    if not version.startswith("Python 3.12."):
        sys.exit(f"Expected Python 3.12 in .venv. Found {version}.")
    run(lock, "uv", "pip", "install", "--python", PYTHON, "-r", "requirements.txt")
    run(lock, "uv", "pip", "check", "--python", PYTHON)


def fingerprint(*paths):
    digest = hashlib.sha256()
    for path in paths:
        files = sorted(path.rglob("*")) if path.is_dir() else [path]
        for file in files:
            if "node_modules" not in file.parts and file.is_file():
                digest.update(os.fsencode(file) + b"\0")
                digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def prepare_ui(lock):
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
    run(lock, "npm", "ci", "--include=dev", "--ignore-scripts")
    run(lock, "npm", "run", "build")
    stamp.write_text(inputs + fingerprint(dist))


@contextmanager
def owner_service(lock):
    # The owner joins its worker, which reaps lookups in their own sessions.
    # Keep the lock until that shutdown finishes, as in standalone mode.
    with subprocess.Popen([PYTHON, "app.py"], pass_fds=(lock,), start_new_session=True) as owner:
        try:
            yield owner
        finally:
            if owner.poll() is None:
                owner.terminate()
                with suppress(OSError):  # The terminal may have closed on SIGHUP.
                    print("Stopping the owner UI. Waiting for any active metadata lookup…")
                owner.wait()


def chatgpt(lock, prepare):
    import chatgpt_setup

    cmd, env = chatgpt_setup.configure(lock, run, prepare)
    if prepare:
        return
    print("Starting the owner UI and private tunnel. Waiting for the first OpenAI poll…")
    with tempfile.TemporaryDirectory() as folder:
        url = Path(folder) / "health.url"
        with (
            owner_service(lock) as owner,
            process(lock, *cmd, "--health.url-file", url, env=env) as tunnel,
        ):
            verified = False
            report_at = time.monotonic() + 60
            while True:
                for name, child in (("Owner UI", owner), ("Tunnel", tunnel)):
                    if child.poll() is not None:
                        sys.exit(f"{name} exited with status {child.returncode}. Stopping both.")
                if not verified:
                    if chatgpt_setup.connected(url):
                        chatgpt_setup.instructions()
                        verified = True
                    elif time.monotonic() >= report_at:
                        print(
                            "No successful poll yet. Check the tunnel ID, key, access and network."
                        )
                        report_at = time.monotonic() + 60
                time.sleep(0.5)


def interrupted(signum, _frame):
    # The first signal starts unwinding the launcher. Further signals must
    # not interrupt waits for the tunnel, owner and its metadata worker.
    for sig in SHUTDOWN_SIGNALS:
        signal.signal(sig, signal.SIG_IGN)
    raise SystemExit(128 + signum)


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
    parser.add_argument(
        "--chatgpt", action="store_true", help="guide private tunnel setup and launch with the UI"
    )
    args = parser.parse_args()
    if args.chatgpt:
        if args.offline:
            parser.error("--chatgpt needs network access. Omit --offline.")
        if not sys.stdin.isatty():
            parser.error("--chatgpt requires an interactive terminal.")
        os.environ.pop("CONTROL_PLANE_API_KEY", None)
    os.chdir(ROOT)
    lock = checkout_lock()
    for signum in SHUTDOWN_SIGNALS:
        signal.signal(signum, interrupted)
    for command in ("uv", "node", "npm"):
        if not shutil.which(command):
            sys.exit(f"Missing {command}. Install it and run ./start.py again.")
    if args.offline:
        os.environ.update(UV_OFFLINE="1", npm_config_offline="true")
    else:
        check_source(lock, args.update)
    prepare_python(lock)
    prepare_ui(lock)
    run(lock, PYTHON, "manage.py", "doctor")
    if args.chatgpt:
        chatgpt(lock, args.prepare)
    elif not args.prepare:
        os.execv(PYTHON, [PYTHON, "app.py"])


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(f"Startup stopped. {exc.cmd[0]} exited with status {exc.returncode}.")
    except subprocess.TimeoutExpired as exc:
        sys.exit(f"Startup stopped. {exc.cmd[0]} timed out.")
    except OSError as exc:
        sys.exit(f"Startup stopped. {exc}")
