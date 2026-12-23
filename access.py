"""Local settings and named MCP and companion credentials. The database stores digests only."""

import hashlib
import logging
import os
import secrets
import sqlite3
from contextvars import ContextVar
from functools import wraps
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError

OWNER_PORT = int(os.getenv("YT_RECS_OWNER_PORT", "8793"))
MCP_PORT = int(os.getenv("YT_RECS_MCP_PORT", "8792"))
REMOTE_PORT = int(os.getenv("YT_RECS_REMOTE_PORT", "8794"))
PORTS = (OWNER_PORT, MCP_PORT, REMOTE_PORT)
if len(set(PORTS)) != 3 or any(p == 8791 or not 1 <= p <= 65535 for p in PORTS):
    raise ValueError("Choose distinct ports between 1 and 65535. Port 8791 is reserved.")

credential = ContextVar("credential", default=None)
identity = ContextVar("agent", default="stdio")


def local_origin(port, host="127.0.0.1"):
    """Browsers omit the default HTTP port from Origin and Host."""
    return f"http://{host}" + (f":{port}" if port != 80 else "")


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


# MCP accepts only bare SHA-256 digests. Browser saves use a separate namespace.
COMPANION_PREFIX = "youtube:"
KeyKind = Literal["agent", "youtube", "capture"]
PREFIX = {"agent": "", "youtube": COMPANION_PREFIX, "capture": "capture:"}
BROWSER_TOKENS = {"youtube": "yt-recs", "capture": "media-capture"}
# Agent digests contain no colon. Keep each browser namespace separate.
KEY_NAMESPACE = "substr(digest,1,instr(digest,':'))"


def install_browser(db):
    db.execute("""CREATE TABLE browser_grants(
        credential_id INTEGER REFERENCES credentials ON DELETE CASCADE,
        scope TEXT NOT NULL,PRIMARY KEY(credential_id,scope))""")
    db.execute("""CREATE TABLE playback(
        item_id INTEGER PRIMARY KEY REFERENCES items ON DELETE CASCADE,
        seconds INTEGER NOT NULL, revision INTEGER NOT NULL)""")


def issue(library, name, *, kind: KeyKind = "agent", scopes=()):
    name = name.strip()
    if not 1 <= len(name) <= 80 or name.casefold() in {"stdio", "local"}:
        raise ValueError("Choose a unique key name (1–80 characters, excluding stdio and local).")
    token = secrets.token_urlsafe(32)
    if kind in BROWSER_TOKENS:
        token = f"{BROWSER_TOKENS[kind]}.{OWNER_PORT}.{token}"
    stored = PREFIX[kind] + digest(token)
    with library.connect() as db:
        key = db.execute(
            "INSERT INTO credentials(name,digest) VALUES(?,?)", (name, stored)
        ).lastrowid
        if kind == "youtube":
            db.executemany(
                "INSERT INTO browser_grants VALUES(?,?)", [(key, s) for s in set(scopes)]
            )
    return {"name": name, "token": token}


def companion_name(db, header, *, kind="youtube"):
    if not header.startswith(f"Bearer {BROWSER_TOKENS[kind]}."):
        return None
    row = db.execute(
        "SELECT name FROM credentials WHERE digest=?",
        (PREFIX[kind] + digest(header[7:]),),
    ).fetchone()
    return row[0] if row else None


def list_keys(db, *, kind: KeyKind = "agent"):
    keys = [
        dict(row)
        for row in db.execute(
            f"SELECT id,name,created FROM credentials WHERE {KEY_NAMESPACE}=? ORDER BY name",
            (PREFIX[kind],),
        )
    ]

    if kind == "youtube":
        grants = {}
        for key, scope in db.execute(
            "SELECT credential_id,scope FROM browser_grants ORDER BY scope"
        ):
            grants.setdefault(key, []).append(scope)
        for key in keys:
            key["scopes"] = grants.get(key["id"], [])
    return keys


def revoke(library, key_id, *, kind: KeyKind = "agent"):
    library.owner_change(
        f"DELETE FROM credentials WHERE id=? AND {KEY_NAMESPACE}=?",
        (key_id, PREFIX[kind]),
    )


def authenticate(library, header):
    if not header.startswith("Bearer "):
        return None
    with library.connect() as db:
        row = db.execute(
            "SELECT name FROM credentials WHERE digest=?", (digest(header[7:]),)
        ).fetchone()
        return row[0] if row else None


def record(db, operation, outcome):
    db.execute(
        "INSERT INTO history(agent,operation,outcome) VALUES(?,?,?)",
        (identity.get(), operation, outcome),
    )


def record_best_effort(library, operation, outcome):
    try:
        with library.connect() as db:
            record(db, operation, outcome)
    except sqlite3.Error:
        logging.getLogger(__name__).exception("Cannot record %s (%s)", operation, outcome)


def audited(library, *, mutation=False):
    def decorate(fn):
        operation = fn.__name__

        @wraps(fn)
        def call(*args, **kwargs):
            try:
                with library.transaction(write=mutation) as db:
                    if (
                        credential.get()
                        and not db.execute(
                            "SELECT 1 FROM credentials WHERE digest=? AND name=?",
                            (credential.get(), identity.get()),
                        ).fetchone()
                    ):
                        raise ValueError("Agent access revoked.")
                    result = fn(*args, **kwargs)
                    if mutation:
                        outcome = "ok"
                        if operation in ("recommend_videos", "recommend_media"):
                            added = sum(r["inserted"] for r in result)
                            blocked = sum("blocked" in r for r in result)
                            outcome = f"{added} added, {blocked} blocked"
                        record(db, operation, outcome)
            except Exception as exc:
                record_best_effort(library, operation, "failed")
                if isinstance(exc, ValueError):
                    raise ToolError(str(exc)) from exc
                raise
            if not mutation:
                record_best_effort(library, operation, "ok")
            return result

        return call

    return decorate
