"""Local launch preferences, private status and pre-update recovery points."""

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import NamedTuple


class DatabaseSelection(NamedTuple):
    path: Path
    must_exist: bool


@contextmanager
def directory_lock(directory):
    """Serialize writers across checkouts, even when files are replaced."""
    import fcntl

    lock = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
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


def selected_database(database=None, saved=None) -> DatabaseSelection:
    pinned = os.getenv("_YT_RECS_SAVED_DB")
    override = database or os.getenv("YT_RECS_DB")
    if override:
        path = Path(override).expanduser().absolute()
        # An explicit argument survives self-reexec. It must not override
        # the existing-file requirement for the same selected path.
        if pinned and path == Path(pinned):
            return existing_selection(path)
        return DatabaseSelection(path, path.exists() or path.is_symlink())
    # Pin the launcher's selection across re-exec and tunnel retries, even if
    # another launcher changes the preferences while this one is running.
    remembered = pinned
    if not remembered:
        if saved is None:
            config = Path.home() / ".config/yt-recs/launcher.json"
            saved = read_preferences(config)
        remembered = saved.get("database")
    path = Path(remembered or "~/.yt-recs/library.sqlite3").expanduser().absolute()
    if remembered:
        return existing_selection(path)
    return DatabaseSelection(path, path.exists() or path.is_symlink())


def existing_selection(path):
    if not path.is_file():
        raise SystemExit(
            f"Saved library missing at {path}. Check the mount, set YT_RECS_DB "
            "or use ./start.py --database PATH."
        )
    return DatabaseSelection(path, True)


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


def before_update(path, keep, incoming):
    # This entry point runs inside the checkout's installed Python environment.
    from library import _check_private_file, _trusted_directory

    directory = _trusted_directory(path.parent, create=False)
    if directory.stat().st_uid != os.geteuid() or directory.stat().st_mode & 0o022:
        raise PermissionError("Use a private library directory.")
    path = directory / path.name
    for suffix in ("", "-wal", "-shm", "-journal"):
        f = Path(str(path) + suffix)
        if not suffix or f.exists() or f.is_symlink():
            _check_private_file(f)
    prefix = hashlib.sha256(str(path).encode()).hexdigest()[:20]
    folder = directory / (".yt-recs-backups-" + prefix)
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_uid != os.geteuid() or folder.stat().st_mode & 0o077:
        raise PermissionError("Use a private backup directory.")
    # The checkout lock does not cover other checkouts using this library.
    # Order the copies as well as publication so a slow older copy cannot
    # finish last and evict a more recent snapshot.
    with directory_lock(folder):
        _snapshot_and_prune(path, folder, keep)
    if incoming.strip() != Path("schema.version").read_text().strip():
        raise ValueError(
            "Incoming database format differs. Update stopped before changing the checkout."
        )


def _snapshot_and_prune(path, folder, keep):
    from library import check_schema

    target = folder / f"update-{time.time_ns()}.sqlite3"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp) / "backup"
        stage.touch(mode=0o600)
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
        return {"state": "Starting"}


if __name__ == "__main__":
    import sys

    try:
        before_update(selected_database().path, int(sys.argv[1]), sys.argv[2])
    except (OSError, ValueError, sqlite3.Error) as error:
        sys.exit(
            f"{error}\nKeep your database. Start the compatible checkout without --update, export JSON in Library tools, then run ./start.py --update --database /path/to/unused.sqlite3 --remember and choose Replace from archive."
        )
