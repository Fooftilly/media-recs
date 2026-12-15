"""Offline snapshots, diagnostics and a dedicated tunnel configuration."""

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from packaging.version import Version

from access import MCP_PORT, OWNER_PORT, REMOTE_PORT
from launch_guard import selected_database
from library import Library, check_schema, prepare_database


def diagnostics(library):
    checks = {}
    with library.connect() as db:
        checks["SQLite"] = db.execute("PRAGMA quick_check").fetchone()[0]
        checks["FTS5"] = (
            str(db.execute("SELECT count(*) FROM library_fts").fetchone()[0]) + " indexed"
        )
    for line in Path(__file__).with_name("requirements.txt").read_text().splitlines():
        if not line.strip():
            continue
        name, want = line.split("==")
        try:
            installed = version(name)
            checks[name] = (
                installed
                if Version(installed) == Version(want)
                else f"Expected {want}, found {installed}"
            )
        except PackageNotFoundError:
            checks[name] = "Missing · install requirements.txt"
    checks["Vue"] = (
        "Installed"
        if Path(__file__).with_name("dist").joinpath("index.html").is_file()
        else "Missing · run npm ci --ignore-scripts && npm run build"
    )
    checks["Node"] = "Missing · install Node 22+"
    if shutil.which("node"):
        try:
            node = subprocess.check_output(
                ["node", "--version"], text=True, timeout=5, stderr=subprocess.PIPE
            ).strip()
            checks["Node"] = node if Version(node).major >= 22 else "Expected Node 22+"
        except (OSError, subprocess.SubprocessError, ValueError):
            checks["Node"] = "Expected a working Node 22+ executable. Check node --version."
    checks["Ports"] = f"Owner {OWNER_PORT}, MCP {MCP_PORT}, remote origin {REMOTE_PORT}"
    return checks


def verify_snapshot(db):
    check_schema(db)
    if (
        db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise ValueError("Invalid backup.")


def backup(library, target):
    # Publish only a complete copy. A hard link fails atomically if target exists.
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        staged = Path(folder) / "snapshot"
        staged.touch(mode=0o600)
        with library.connect() as source, closing(sqlite3.connect(staged)) as dest:
            source.backup(dest)
            verify_snapshot(dest)
        os.link(staged, target)


@contextmanager
def staged_restore(destination, path, *, copy=None):
    path = prepare_database(path.absolute(), must_exist=True)
    if not path.is_file() or (destination.exists() and path.samefile(destination)):
        raise ValueError("Choose a separate existing backup.")
    # Cleanup and validation happen only on a temporary copy.
    with closing(sqlite3.connect("")) as staged:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
            if copy is None:
                source.backup(staged)
            else:
                copy(source, staged)
        check_schema(staged)
        with staged:
            staged.execute("DELETE FROM browser_grants")
            staged.execute("DELETE FROM credentials")
            staged.execute("UPDATE runtime SET active=NULL,epoch=epoch+1")
        if (
            staged.execute("SELECT 1 FROM credentials LIMIT 1").fetchone()
            or staged.execute("SELECT 1 FROM browser_grants LIMIT 1").fetchone()
        ):
            raise ValueError("Credential cleanup failed.")
        verify_snapshot(staged)
        yield staged


def summary(db):
    return dict(
        format="SQLite",
        schema=Path(__file__).with_name("schema.version").read_text().strip(),
        items=db.execute("SELECT count(*) FROM items").fetchone()[0],
        queued=db.execute("SELECT count(*) FROM watch_later").fetchone()[0],
        views=db.execute("SELECT count(*) FROM saved_views").fetchone()[0],
        recycled=db.execute("SELECT count(*) FROM recycle").fetchone()[0],
        history=db.execute("SELECT count(*) FROM history").fetchone()[0],
    )


def restore(library, path):
    with staged_restore(library.path, path) as staged, library.connect() as dest:
        staged.backup(dest)


def restore_destination(path, must_exist):
    existing = path.exists()
    library = Library(path, must_exist=must_exist or existing)
    if existing:
        target = Path(str(path) + f".before-restore-{time.time_ns()}.sqlite3")
        backup(library, target)
        print(f"Verified backup saved to {target}", file=sys.stderr)
    return library


def tunnel(host, tunnel_id, credentials):
    if (
        not re.fullmatch(r"[a-zA-Z0-9.-]+", host)
        or "." not in host
        or not re.fullmatch(r"[a-fA-F0-9-]{36}", tunnel_id)
    ):
        raise ValueError("Provide the public hostname and tunnel UUID.")
    return {
        "tunnel": tunnel_id,
        "credentials-file": str(credentials.resolve()),
        "ingress": [
            {
                "hostname": host,
                "path": "^/mcp$",
                "service": f"http://127.0.0.1:{REMOTE_PORT}",
                "originRequest": {"httpHostHeader": f"127.0.0.1:{REMOTE_PORT}"},
            },
            {"service": "http_status:404"},
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor")
    commands.add_parser("backup").add_argument("file", type=Path)
    commands.add_parser("preview-restore").add_argument("file", type=Path)
    for command in ("restore", "restore-archive"):
        restore_cmd = commands.add_parser(command)
        restore_cmd.add_argument("file", type=Path)
        restore_cmd.add_argument("--replace", required=True, action="store_true")
    remote = commands.add_parser("tunnel")
    remote.add_argument("host")
    remote.add_argument("uuid")
    remote.add_argument("credentials", type=Path)
    args = parser.parse_args()
    if args.command == "tunnel":
        print(json.dumps(tunnel(args.host, args.uuid, args.credentials), indent=2))
    elif args.command == "doctor":
        try:
            report = diagnostics(Library())
        except ValueError as exc:
            sys.exit(
                f"{exc} Keep the original file. Use the matching build to export JSON, then choose --database with an unused path and Replace from archive in Library tools."
            )
        print(json.dumps(report, indent=2))
        sys.exit(
            int(
                report["SQLite"] != "ok"
                or any(v.startswith(("Expected", "Missing")) for v in report.values())
            )
        )
    elif args.command == "preview-restore":
        destination, _ = selected_database()
        with staged_restore(destination, args.file) as staged:
            print(json.dumps(summary(staged), indent=2))
            print(
                f"Compatible. Restore replaces {destination} and revokes named agent and browser keys. Stop all listeners and stdio clients first."
            )
    elif args.command == "backup":
        backup(Library(), args.file)
    else:
        path, must_exist = selected_database()
        if args.command == "restore-archive":
            from transfer import restore_file

            library = restore_destination(path, must_exist)
            print(json.dumps(restore_file(library, args.file)))
        else:
            # Reject bad input before even initializing the destination.
            with staged_restore(path, args.file) as staged:
                library = restore_destination(path, must_exist)
                with library.connect() as dest:
                    staged.backup(dest)
