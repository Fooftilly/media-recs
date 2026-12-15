"""Owner-only recovery points. Full replacement stays in the offline CLI."""

import os
import re
import shlex
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime
from itertools import islice

from fastapi import HTTPException

import launch_guard
import manage
from library import _check_private_file

MAX_BYTES = 1024**3
MAX_SECONDS = 60
MAX_COPIES = 5
NAME = re.compile(r"manual-[0-9]{19}\.sqlite3")


def copies(folder):
    with os.scandir(folder) as entries:
        names = list(islice((e.name for e in entries if NAME.fullmatch(e.name)), MAX_COPIES + 1))
    if len(names) > MAX_COPIES:
        raise ValueError(f"Move extra backups out of {folder} to leave at most {MAX_COPIES}.")
    return sorted(names, reverse=True)


def describe(path):
    _check_private_file(path)
    info = path.stat()
    return dict(
        name=path.name,
        path=str(path),
        bytes=info.st_size,
        created=datetime.fromtimestamp(info.st_mtime, UTC).isoformat(),
    )


def bounded_copy(source, dest):
    deadline = time.monotonic() + MAX_SECONDS
    page_size = source.execute("PRAGMA page_size").fetchone()[0]

    def check(pages):
        if time.monotonic() >= deadline:
            raise ValueError("Backup operation timed out. Use the offline commands.")
        if pages * page_size > MAX_BYTES:
            raise ValueError("Use the offline commands for backups larger than 1 GiB.")

    check(source.execute("PRAGMA page_count").fetchone()[0])
    source.backup(dest, pages=256, progress=lambda status, remaining, total: check(total))
    dest.set_progress_handler(lambda: int(time.monotonic() >= deadline), 10000)


def snapshot(library, folder, name=None):
    names = copies(folder)
    if name is None:
        if len(names) >= MAX_COPIES:
            raise ValueError(f"Move a backup out of {folder} before creating another.")
        target = folder / f"manual-{time.time_ns()}.sqlite3"
        with launch_guard._snapshot_stage(folder) as stage:
            with library.connect() as src, closing(sqlite3.connect(stage)) as dest:
                bounded_copy(src, dest)
                manage.verify_snapshot(dest)
                counts = manage.summary(dest)
            os.link(stage, target)
    else:
        if name not in names:
            raise ValueError("Select a listed full backup.")
        target = folder / name
        if describe(target)["bytes"] > MAX_BYTES:
            raise ValueError("Use the offline commands for backups larger than 1 GiB.")
        with manage.staged_restore(library.path, target, copy=bounded_copy) as staged:
            counts = manage.summary(staged)
    cmd = f"YT_RECS_DB={shlex.quote(str(library.path))} python manage.py"
    return dict(
        **describe(target),
        **counts,
        preview=f"{cmd} preview-restore {shlex.quote(str(target))}",
        restore=f"{cmd} restore {shlex.quote(str(target))} --replace",
    )


def routes(app, library):
    def run(operation):
        try:
            path, folder = launch_guard.backup_directory(library.path, manual=True)
            if path != library.path:
                raise ValueError("Library directory changed. Restart before backing up.")
            with launch_guard.directory_lock(folder, blocking=False):
                return operation(folder)
        except BlockingIOError as exc:
            raise HTTPException(409, "A backup operation is already running.") from exc
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(
                400, "Backup unavailable. Check the file, private permissions and free disk space."
            ) from exc

    @app.get("/backups")
    def listing():
        return run(lambda folder: [describe(folder / name) for name in copies(folder)])

    @app.post("/backups")
    def create():
        return run(lambda folder: snapshot(library, folder))

    @app.post("/backups/{name}/preview")
    def preview(name: str):
        return run(lambda folder: snapshot(library, folder, name))
