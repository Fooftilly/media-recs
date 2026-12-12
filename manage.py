"""Offline snapshots, diagnostics and a dedicated tunnel configuration."""

import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from access import MCP_PORT, OWNER_PORT, REMOTE_PORT
from library import DEFAULT_DB, Library, check_schema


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
            checks[name] = installed if installed == want else f"Expected {want}, found {installed}"
        except PackageNotFoundError:
            checks[name] = "Missing · install requirements.txt"
    checks["Vue"] = (
        "Installed"
        if Path(__file__)
        .with_name("node_modules")
        .joinpath("vue/dist/vue.global.prod.js")
        .is_file()
        else "Missing · run npm ci --ignore-scripts"
    )
    checks["Node"] = "Missing · install Node 22+"
    if shutil.which("node"):
        node = subprocess.check_output(["node", "--version"], text=True, timeout=5).strip()
        checks["Node"] = node if int(node.lstrip("v").split(".")[0]) >= 22 else "Expected Node 22+"
    checks["Ports"] = f"Owner {OWNER_PORT}, MCP {MCP_PORT}, remote origin {REMOTE_PORT}"
    return checks


def backup(library, target):
    with target.open("xb"):
        target.chmod(0o600)
    with library.connect() as source:
        dest = sqlite3.connect(target)
        try:
            source.backup(dest)
        finally:
            dest.close()


def restore(library, path):
    if not path.is_file() or path.resolve() == library.path.resolve():
        raise ValueError("Choose a separate existing backup.")
    # A SQLite backup commits independently. Only copy a sanitized snapshot
    # into the live database, so an interrupted cleanup cannot revive old keys.
    with closing(sqlite3.connect("")) as staged:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as source:
            source.backup(staged)
        check_schema(staged)
        with staged:
            staged.execute("DELETE FROM credentials")
            staged.execute("UPDATE runtime SET active=NULL,epoch=epoch+1")
        if (
            staged.execute("SELECT 1 FROM credentials LIMIT 1").fetchone()
            or staged.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or staged.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise ValueError("Invalid backup.")
        with library.connect() as dest:
            staged.backup(dest)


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
    restore_cmd = commands.add_parser("restore")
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
        report = diagnostics(Library())
        print(json.dumps(report, indent=2))
        sys.exit(
            int(
                report["SQLite"] != "ok"
                or any(v.startswith(("Expected", "Missing")) for v in report.values())
            )
        )
    elif args.command == "backup":
        backup(Library(), args.file)
    else:
        if DEFAULT_DB.exists():
            backup(Library(), Path(str(DEFAULT_DB) + f".before-restore-{time.time_ns()}.sqlite3"))
        restore(Library(), args.file)
