#!/usr/bin/env python3
"""Prepare media-recs and start the local owner interface."""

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
        sys.exit("media-recs is already running from this checkout.")
    os.set_inheritable(lock, True)
    return lock


@contextmanager
def process(lock, *args, capture=False, env=None, cleanup_group=False):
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
            if cleanup_group or child.poll() is None:
                stop_process(child)
        except BaseException:
            stop_process(child)
            raise


def stop_process(child):
    with suppress(ProcessLookupError):
        os.killpg(child.pid, signal.SIGTERM)
    with suppress(subprocess.TimeoutExpired):
        child.wait(timeout=2)
    # A wrapper may have exited while its children are still running.
    with suppress(ProcessLookupError):
        os.killpg(child.pid, signal.SIGKILL)
    child.wait()


def run(lock, *args, capture=False, timeout=None, env=None):
    with process(lock, *args, capture=capture, env=env) as child:
        output, _ = child.communicate(timeout=timeout)
        if child.returncode:
            raise subprocess.CalledProcessError(child.returncode, args)
        if capture:
            return output.strip()


def check_source(lock, update, preflight=None):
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
        if preflight:
            preflight(target, git)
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
        try:
            run(lock, "uv", "venv", "--no-project", "--python", "3.12", ".venv")
        except subprocess.CalledProcessError:
            sys.exit(
                "Could not create .venv. Install Python 3.12 or run ./start.py --prepare online."
            )
    if not Path(".venv/pyvenv.cfg").is_file() or not Path(PYTHON).is_file():
        sys.exit("Incomplete .venv. Check the environment before trying again.")
    version = run(lock, PYTHON, "--version", capture=True)
    if not version.startswith("Python 3.12."):
        sys.exit(f"Expected Python 3.12 in .venv. Found {version}.")
    if not all(Path(name).is_file() for name in ("pyproject.toml", "uv.lock")):
        sys.exit("Restore pyproject.toml and uv.lock from the same checkout, then retry setup.")
    # Keep optional developer tools and never redirect setup to a different environment.
    try:
        run(
            lock,
            "uv",
            "sync",
            "--locked",
            "--no-dev",
            "--inexact",
            "--python",
            PYTHON,
            env={**os.environ, "UV_PROJECT_ENVIRONMENT": ".venv"},
        )
    except subprocess.CalledProcessError:
        sys.exit(
            "Locked Python setup failed. Check the uv error above. Restore matching "
            "pyproject.toml and uv.lock files. If the cache is incomplete, run ./start.py --prepare online."
        )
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
def owner_service(lock, desktop=False):
    # The owner joins its worker, which reaps lookups in their own sessions.
    # Keep the lock until that shutdown finishes, as in standalone mode.
    command = [PYTHON, "app.py"]
    if desktop:
        command.append("desktop")
    with subprocess.Popen(command, pass_fds=(lock,), start_new_session=True) as owner:
        try:
            yield owner
        finally:
            if owner.poll() is None:
                owner.terminate()
                with suppress(OSError):  # The terminal may have closed on SIGHUP.
                    print("Stopping the owner UI. Waiting for any active metadata lookup…")
                owner.wait()


def chatgpt(lock, prepare, change=False, *, desktop=False):
    import chatgpt_setup

    cmd, env = chatgpt_setup.configure(lock, run, prepare, change)
    if prepare:
        return
    print("Starting the owner UI and private tunnel. Waiting for the first OpenAI poll…")
    from launch_guard import write_json

    with tempfile.TemporaryDirectory() as folder:
        url = Path(folder) / "health.url"
        monitor = Path(folder) / "status.json"
        os.environ["YT_RECS_STATUS"] = str(monitor)
        state = {"attempts": 0}
        publication_failed = False

        def report(label, error=None):
            nonlocal publication_failed
            if error:
                state["error"] = error
                state["error_at"] = int(time.time())
                print(error, flush=True)
            state.update(state=label, checked=int(time.time()))
            # The optional dashboard must never decide either child's lifetime.
            try:
                write_json(monitor, state)
            except OSError as exc:
                if not publication_failed:
                    with suppress(OSError):
                        print(
                            f"Cannot write tunnel status ({exc.strerror}). Retrying.",
                            file=sys.stderr,
                        )
                publication_failed = True
            else:
                publication_failed = False

        def wait(owner, seconds, tunnel=None):
            until = time.monotonic() + seconds
            while True:
                if owner.poll() is not None:
                    sys.exit(f"Owner UI exited with status {owner.returncode}. Stopping tunnel.")
                # Notice a dead tunnel on the same cadence as owner exit.
                # Only live clients need to wait for the next health probe.
                if tunnel is not None and tunnel.poll() is not None:
                    return
                remaining = until - time.monotonic()
                if remaining <= 0:
                    return
                time.sleep(min(0.4, remaining))

        report("Starting")
        with owner_service(lock, desktop) as owner:
            delay = 1
            announced = False
            while True:
                url.unlink(missing_ok=True)
                state["attempts"] += 1
                report("Connecting")
                try:
                    with process(
                        lock, *cmd, "--health.url-file", url, env=env, cleanup_group=True
                    ) as tunnel:
                        watchdog = chatgpt_setup.PollWatchdog()
                        while tunnel.poll() is None:
                            try:
                                health = chatgpt_setup.poll_health(url)
                            except chatgpt_setup.Rejected as exc:
                                report("Access rejected", str(exc))
                                break
                            if watchdog.update(health):
                                if not announced:
                                    chatgpt_setup.instructions()
                                    announced = True
                                state["last_success"] = int(health.last_success)
                                report("Connected")
                                delay = 1
                            else:
                                if time.monotonic() >= watchdog.restart_at:
                                    report(
                                        "Retrying", "OpenAI polling stalled. Restarting the tunnel."
                                    )
                                    break
                                if state["state"] == "Connected":
                                    report("Interrupted", "Tunnel health check failed.")
                                else:
                                    report(state["state"])
                            wait(owner, 2, tunnel)
                        else:
                            report("Retrying", f"Tunnel exited with status {tunnel.returncode}.")
                except OSError as exc:
                    report("Retrying", f"Tunnel could not start ({exc.strerror}).")
                if state["state"] == "Access rejected":
                    while True:
                        report("Access rejected")
                        wait(owner, 10)
                wait(owner, delay)
                delay = min(delay * 2, 16)


def interrupted(signum, _frame):
    # The first signal starts unwinding the launcher. Further signals must
    # not interrupt waits for the tunnel, owner and its metadata worker.
    for sig in SHUTDOWN_SIGNALS:
        signal.signal(sig, signal.SIG_IGN)
    raise SystemExit(128 + signum)


def argument_parser():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--install-desktop",
        action="store_true",
        help="install the Linux application shortcut for this user",
    )
    parser.add_argument(
        "--desktop", action="store_true", help="start in a terminal and pair the local browser"
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--update", action="store_true", help="fast-forward a clean main first")
    source.add_argument(
        "--offline", action="store_true", help="skip Git and use local package caches"
    )
    parser.add_argument(
        "--prepare", action="store_true", help="finish setup without starting the server"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--chatgpt", action="store_true", default=None, help="launch the private tunnel with the UI"
    )
    mode.add_argument(
        "--local", dest="chatgpt", action="store_false", help="launch only the owner UI"
    )
    parser.add_argument("--database", type=Path, help="choose a library file")
    parser.add_argument(
        "--remember", action="store_true", help="remember this database and launch mode"
    )
    parser.add_argument(
        "--keep-backups", type=int, help="retain 1–100 pre-update snapshots per library"
    )
    mode.add_argument(
        "--configure-chatgpt",
        action="store_true",
        help="change the tunnel ID or runtime key, check setup and exit",
    )
    mode.add_argument(
        "--forget-chatgpt-key",
        action="store_true",
        help="remove the selected tunnel's key from the desktop keyring and exit",
    )
    mode.add_argument(
        "--configure-tmdb",
        action="store_true",
        help="save a TMDB API Read Access Token in the desktop keyring",
    )
    mode.add_argument(
        "--forget-tmdb-key",
        action="store_true",
        help="remove the TMDB token from the desktop keyring",
    )
    return parser


def launch_options(argv):
    # An update can re-exec with no remaining flags. Continue that selection.
    if argv or "_YT_RECS_LOCK_FD" in os.environ:
        return argv
    from launch_guard import read_preferences

    saved = read_preferences(Path.home() / ".config/yt-recs/launcher.json")
    default = "2" if saved.get("chatgpt") else "1"
    actions = [
        ("Start the local library", ["--local"]),
        ("Start with ChatGPT", ["--chatgpt"]),
        ("Update and start locally", ["--update", "--local"]),
        ("Update and start with ChatGPT", ["--update", "--chatgpt"]),
        ("Start locally with cached packages", ["--offline"]),
        ("Prepare the local library and exit", ["--prepare", "--local"]),
        ("Check ChatGPT setup and exit", ["--prepare", "--chatgpt"]),
        ("Change the ChatGPT tunnel or key", ["--configure-chatgpt"]),
        ("Forget the saved ChatGPT key", ["--forget-chatgpt-key"]),
        ("Configure TMDB metadata", ["--configure-tmdb"]),
        ("Forget the saved TMDB token", ["--forget-tmdb-key"]),
    ]
    while True:
        print("\nLibrary launcher\n")
        for number, (name, flags) in enumerate(actions, 1):
            print(f"  {number}  {name:<40} {' '.join(flags)}")
        print("  H  Show all options, including --database, --remember and --keep-backups")
        print("  Q  Quit")
        try:
            choice = input(f"Choose an option [Enter for {default}] > ").strip().lower() or default
        except (EOFError, KeyboardInterrupt):
            print()
            raise SystemExit(0) from None
        if choice in ("0", "q", "quit"):
            raise SystemExit(0)
        if choice in ("h", "?", "help"):
            argument_parser().print_help()
        elif choice in {str(i) for i in range(1, len(actions) + 1)}:
            return actions[int(choice) - 1][1]
        else:
            print("Choose a listed number, H or Q.")


def main():
    parser = argument_parser()
    # Preserve both the menu selection and resolved database for self-update.
    sys.argv[1:] = launch_options(sys.argv[1:])
    args = parser.parse_args()
    if (args.install_desktop or args.desktop) and len(sys.argv) != 2:
        parser.error("Use --install-desktop or --desktop on its own.")
    if args.install_desktop:
        from desktop import install

        print(f"Installed {install(ROOT)}")
        return
    if args.desktop and not (sys.stdin.isatty() and sys.stdout.isatty()):
        parser.error("Desktop pairing requires a terminal. Use --local for manual sign-in.")
    if args.configure_tmdb or args.forget_tmdb_key:
        if len(sys.argv) != 2:
            parser.error("Use the TMDB option on its own.")
        from tmdb_setup import configure

        try:
            configure(forget=args.forget_tmdb_key)
        except (EOFError, KeyboardInterrupt):
            sys.exit("Cancelled.")
        return
    if args.forget_chatgpt_key:
        if len(sys.argv) != 2:
            parser.error("Use --forget-chatgpt-key on its own.")
        from chatgpt_setup import forget_key

        try:
            forget_key()
        except (EOFError, KeyboardInterrupt):
            sys.exit("Cancelled.")
        return
    if args.configure_chatgpt:
        args.chatgpt = args.prepare = True
    from launch_guard import preferences, require_existing

    os.environ.pop("YT_RECS_STATUS", None)
    selection, keep, remember = preferences(args)
    database = selection.path
    # Argparse uses the last occurrence. Preserve that selection across
    # re-exec from the checkout, even when a wrapper supplied a default.
    if args.database is not None:
        for i, value in enumerate(sys.argv[1:], start=1):
            if value == "--database":
                sys.argv[i + 1] = str(database)
            elif value.startswith("--database="):
                sys.argv[i] = "--database=" + str(database)
    os.chdir(ROOT)
    lock = checkout_lock()
    if args.chatgpt:
        if args.offline:
            parser.error("--chatgpt needs network access. Omit --offline.")
        if not sys.stdin.isatty():
            parser.error("--chatgpt requires an interactive terminal.")
        os.environ.pop("CONTROL_PLANE_API_KEY", None)
    for signum in SHUTDOWN_SIGNALS:
        signal.signal(signum, interrupted)
    for command in ("uv", "node", "npm"):
        if not shutil.which(command):
            sys.exit(f"Missing {command}. Install it and run ./start.py again.")
    if args.offline:
        os.environ.update(UV_OFFLINE="1", npm_config_offline="true")
    else:

        def preflight(target, git):
            if selection.must_exist or database.exists() or database.is_symlink():
                require_existing(database)
                if not Path(PYTHON).is_file():
                    prepare_python(lock)
                run(
                    lock,
                    PYTHON,
                    "launch_guard.py",
                    str(keep),
                    git("show", target + ":schema.version"),
                )

        check_source(lock, args.update, preflight)
    prepare_python(lock)
    prepare_ui(lock)
    run(lock, PYTHON, "manage.py", "doctor")
    require_existing(database)
    remember()
    if args.chatgpt:
        chatgpt(lock, args.prepare, args.configure_chatgpt, desktop=args.desktop)
    elif args.desktop:
        with owner_service(lock, desktop=True) as owner:
            if owner.wait():
                sys.exit(
                    "The owner app stopped. Check the messages above or run ./start.py --local."
                )
    elif not args.prepare:
        os.execv(PYTHON, [PYTHON, "app.py"])


def entry_point():
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(f"Startup stopped. {exc.cmd[0]} exited with status {exc.returncode}.")
    except subprocess.TimeoutExpired as exc:
        sys.exit(f"Startup stopped. {exc.cmd[0]} timed out.")
    except (OSError, ValueError) as exc:
        sys.exit(f"Startup stopped. {exc}")


if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    try:
        entry_point()
    except SystemExit as exc:
        if (
            sys.argv[1:] != ["--desktop"]
            or not sys.stdin.isatty()
            or isinstance(exc.code, int)
            and exc.code >= 128
        ):
            raise
        print(exc, file=sys.stderr)
        with suppress(EOFError, KeyboardInterrupt):
            input(
                "Startup stopped. Press Enter to close. Run ./start.py --local for manual sign-in. "
            )
        sys.exit(1)
