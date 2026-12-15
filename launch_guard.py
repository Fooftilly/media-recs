"""Local launch preferences, private status and pre-update recovery points."""

import hashlib
import json
import os
import re
import signal
import sqlite3
import stat
import tempfile
import time
from collections import deque
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from typing import NamedTuple


class DatabaseSelection(NamedTuple):
    path: Path
    must_exist: bool


@contextmanager
def directory_lock(directory, *, blocking=True):
    """Serialize writers across checkouts, even when files are replaced."""
    import fcntl

    lock = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        yield
    finally:
        os.close(lock)


def write_json(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        staged = Path(temp) / "new"
        staged.touch(mode=0o600)
        staged.write_text(json.dumps(data))
        staged.replace(path)


def read_preferences(config):
    return json.loads(config.read_text()) if config.is_file() else {}


def trusted_directory(path: Path, *, create: bool, allow_missing=False) -> Path:
    """Walk from the root so each directory entry is protected before we use it."""
    current = Path(path.anchor)
    pending = deque(path.parts)
    links = 0
    while pending:
        part = pending.popleft()
        if part == "..":
            current = current.parent
            continue
        candidate = current / part
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            if allow_missing:
                # Select a new path without creating directories before setup.
                current = candidate
                continue
            if not create:
                raise
            candidate.mkdir(mode=0o700, exist_ok=True)
            info = candidate.lstat()
        if info.st_uid not in (0, os.geteuid()):
            raise PermissionError(f"Untrusted owner in database path: {candidate}")
        if stat.S_ISLNK(info.st_mode):
            links += 1
            if links > 40:
                raise ValueError("Too many symbolic links in database path")
            pending.extendleft(reversed(candidate.readlink().parts))
            continue
        if not stat.S_ISDIR(info.st_mode):
            raise NotADirectoryError(candidate)
        # A sticky directory (e.g. /tmp) protects entries owned by us or root.
        if info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX:
            raise PermissionError(f"Group or public write access in database path: {candidate}")
        current = candidate
    return current


def selected_database(database=None, saved=None) -> DatabaseSelection:
    pinned = os.getenv("_YT_RECS_SAVED_DB")
    override = database or os.getenv("YT_RECS_DB")
    remembered = pinned
    if not override and not remembered:
        if saved is None:
            config = Path.home() / ".config/yt-recs/launcher.json"
            saved = read_preferences(config)
        remembered = saved.get("database")

    raw = Path(override or remembered or "~/.yt-recs/library.sqlite3").expanduser().absolute()
    inherited = pinned is not None and raw == Path(pinned)
    required = inherited or (not override and bool(remembered))
    if required and not raw.is_file():
        raise SystemExit(
            f"Saved library missing at {raw}. Check the mount, set YT_RECS_DB "
            "or use ./start.py --database PATH."
        )
    # Resolve directory links before publishing the path to the launcher,
    # its re-exec arguments, preferences and all future tunnel children.
    path = raw
    if os.name == "posix":
        path = trusted_directory(raw.parent, create=False, allow_missing=not required) / raw.name
        if inherited and path != raw:
            raise SystemExit(f"Saved library directory changed at {raw}. Check the mount.")
    return DatabaseSelection(path, required or path.exists() or path.is_symlink())


def require_existing(path):
    """After setup, even a newly created library must survive every retry."""
    os.environ.pop("YT_RECS_DB", None)
    os.environ["_YT_RECS_SAVED_DB"] = str(path)


def preferences(args):
    config = Path.home() / ".config/yt-recs/launcher.json"
    saved = read_preferences(config)
    selection = selected_database(args.database, saved)
    path = selection.path
    if selection.must_exist:
        require_existing(path)
    else:
        os.environ.pop("_YT_RECS_SAVED_DB", None)
        os.environ["YT_RECS_DB"] = str(path)
    if args.chatgpt is None:
        args.chatgpt = bool(saved.get("chatgpt")) and not args.offline
    keep = args.keep_backups if args.keep_backups is not None else saved.get("keep", 5)
    if type(keep) is not int or not 1 <= keep <= 100:
        raise SystemExit("Choose --keep-backups between 1 and 100.")

    def remember():
        if not args.remember and args.keep_backups is None:
            return
        config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with directory_lock(config.parent):
            if args.remember:
                data = dict(database=str(path), chatgpt=args.chatgpt, keep=keep)
            else:
                data = {**read_preferences(config), "keep": keep}
            write_json(config, data)

    return selection, keep, remember


def backup_directory(path, *, manual=False):
    # This entry point runs inside the checkout's installed Python environment.
    from library import _check_private_file

    directory = trusted_directory(path.parent, create=False)
    if directory.stat().st_uid != os.geteuid() or directory.stat().st_mode & 0o022:
        raise PermissionError("Use a private library directory.")
    path = directory / path.name
    for suffix in ("", "-wal", "-shm", "-journal"):
        f = Path(str(path) + suffix)
        if not suffix or f.exists() or f.is_symlink():
            _check_private_file(f)
    prefix = hashlib.sha256(str(path).encode()).hexdigest()[:20]
    folder = directory / ((".yt-recs-manual-" if manual else ".yt-recs-backups-") + prefix)
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_uid != os.geteuid() or folder.stat().st_mode & 0o077:
        raise PermissionError("Use a private backup directory.")
    return path, folder


def before_update(path, keep, incoming):
    path, folder = backup_directory(path)
    # The checkout lock does not cover other checkouts using this library.
    # Order the copies as well as publication so a slow older copy cannot
    # finish last and evict a more recent snapshot.
    with directory_lock(folder):
        _snapshot_and_prune(path, folder, keep)
    if incoming.strip() != Path("schema.version").read_text().strip():
        raise ValueError(
            "Incoming database format differs. Update stopped before changing the checkout."
        )


@contextmanager
def _snapshot_stage(folder):
    # The caller holds this library's backup lock. Only these reserved
    # SQLite names can belong to a writer killed before it could clean up.
    stage = folder / ".yt-recs-stage.sqlite3"

    def discard():
        for suffix in ("-journal", "-wal", "-shm", ""):
            with suppress(FileNotFoundError):
                os.unlink(str(stage) + suffix)

    discard()
    try:
        stage.touch(mode=0o600, exist_ok=False)
        yield stage
    finally:
        discard()


def _snapshot_and_prune(path, folder, keep):
    from library import check_schema

    target = folder / f"update-{time.time_ns()}.sqlite3"
    with _snapshot_stage(folder) as stage:
        with (
            closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(stage)) as copy,
        ):
            src.backup(copy)
            if (
                copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                or copy.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise ValueError("Database integrity check failed. Update cancelled.")
            check_schema(copy)
        os.link(stage, target)
    print(f"Verified backup saved to {target}", flush=True)
    backups = sorted(
        (
            p
            for p in folder.iterdir()
            if re.fullmatch(r"update-[0-9]{19}\.sqlite3", p.name)
            and p != target
            and not p.is_symlink()
        ),
        reverse=True,
    )
    for old in backups[keep - 1 :]:
        old.unlink()


def status():
    path = os.getenv("YT_RECS_STATUS")
    if not path:
        return {"state": "Local only"}
    try:
        result = json.loads(Path(path).read_text())
        if time.time() - result["checked"] > 35:
            result["state"] = "Unknown · monitor stale"
        return result
    except (OSError, ValueError, KeyError):
        return {"state": "Unknown · monitor unavailable"}


if __name__ == "__main__":
    import sys

    def cancel(signum, _frame):
        # Unwind SQLite connections and the staging context on launcher shutdown.
        signal.signal(signum, signal.SIG_IGN)
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, cancel)
    try:
        before_update(selected_database().path, int(sys.argv[1]), sys.argv[2])
    except (OSError, ValueError, sqlite3.Error) as error:
        sys.exit(
            f"{error}\nKeep your database. Start the compatible checkout without --update, export JSON in Library tools, then run ./start.py --update --database /path/to/unused.sqlite3 --remember and choose Replace from archive."
        )
