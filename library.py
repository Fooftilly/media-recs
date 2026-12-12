"""One local library. All writes use short SQLite transactions."""

import json
import os
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, ValidationError

import catalog

HTTP = TypeAdapter(HttpUrl)
DEFAULT_DB = Path(
    os.getenv("YT_RECS_DB", Path.home() / ".yt-recs" / "library.sqlite3")
).expanduser()


class Group(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=80)


class Recommendation(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    url: str = Field(max_length=2083)
    title: str = Field(min_length=1, max_length=250)
    channel: str | None = Field(default=None, min_length=1, max_length=200)
    channel_id: str | None = Field(default=None, min_length=1, max_length=120)
    topics: list[str] = Field(default_factory=list, max_length=25)
    reason: str = Field(min_length=1, max_length=600)


def normalize(raw: str) -> tuple[str, str]:
    raw = raw.strip()
    if not re.match(r"^https?://", raw, re.IGNORECASE) or re.search(r"[\s\\\x00-\x1f]", raw):
        raise ValueError("Use a full http:// or https:// URL without spaces.")
    try:
        parsed = HTTP.validate_python(raw)
    except ValidationError:
        raise ValueError("Invalid web address.") from None
    if parsed.username or parsed.password:
        raise ValueError("Remove login information from the URL.")
    host = parsed.host.rstrip(".")
    short = host in {"youtu.be", "www.youtu.be"}
    if not short and host not in {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "www.youtube-nocookie.com",
        "youtube-nocookie.com",
    }:
        return str(parsed), "page"
    # Check the original path before URL normalization can collapse segments.
    parts = urlsplit(raw)
    if not parts.netloc or parsed.port != (443 if parsed.scheme == "https" else 80):
        raise ValueError("Use the standard YouTube port.")
    path = parts.path.removesuffix("/")
    if short:
        video = path.removeprefix("/")
    elif path == "/watch":
        ids = parse_qs(parts.query, keep_blank_values=True).get("v", [])
        video = ids[0] if len(ids) == 1 else ""
    elif match := re.fullmatch(r"/(?:shorts|embed|live|v)/([^/]+)", path):
        video = match[1]
    else:
        raise ValueError("Use a direct YouTube video link.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        raise ValueError("Invalid YouTube video ID.")
    return video, "video"


WATCH_PREFIX = "https://www.youtube.com/watch?v="


def link(key, kind):
    return WATCH_PREFIX + key if kind == "video" else key


def tag_name(value):
    name = unicodedata.normalize("NFC", " ".join(value.split()))
    if not 1 <= len(name) <= 60 or "," in name or "\x00" in name:
        raise ValueError("Each tag needs 1–60 characters without commas.")
    return name


def insert_tags(db, item_id, tags, source):
    if not 1 <= len(tags) <= 25:
        raise ValueError("Send 1–25 tags at a time.")
    added = []
    for value in tags:
        name = tag_name(value)
        result = db.execute(
            """INSERT INTO item_tags(item_id,tag_key,name,source)
                             VALUES (?,?,?,?) ON CONFLICT(item_id,tag_key) DO NOTHING""",
            (item_id, name.casefold(), name, source),
        )
        if result.rowcount:
            added.append(name)
    return added


def initialize(db):
    initialize_items(db)
    columns = {row["name"] for row in db.execute("PRAGMA table_info(items)")}
    if "user_comment" not in columns:
        db.execute("ALTER TABLE items ADD COLUMN user_comment TEXT NOT NULL DEFAULT ''")
    db.execute("""CREATE TABLE IF NOT EXISTS item_tags (
        item_id INTEGER NOT NULL REFERENCES items ON DELETE CASCADE,
        tag_key TEXT NOT NULL,
        name TEXT NOT NULL,
        source TEXT NOT NULL CHECK(source IN ('owner','agent')),
        PRIMARY KEY(item_id,tag_key)
    )""")


def initialize_items(db):
    # Rebuild the original URL-only table atomically, retaining membership IDs.
    db.execute("PRAGMA foreign_keys=OFF")
    db.execute("BEGIN IMMEDIATE")
    columns = {row["name"] for row in db.execute("PRAGMA table_info(items)")}
    if "youtube_id" in columns:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS topics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE COLLATE NOCASE NOT NULL
    )""")
    db.execute("""CREATE TABLE new_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        youtube_id TEXT UNIQUE,
        url TEXT UNIQUE,
        kind TEXT NOT NULL CHECK(kind IN ('video','page')),
        title TEXT NOT NULL,
        reason TEXT NOT NULL,
        source TEXT NOT NULL CHECK(source IN ('owner','agent')),
        rating TEXT CHECK(rating IN ('like','neutral','dislike')),
        created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        metadata TEXT NOT NULL DEFAULT '{}',
        metadata_status TEXT NOT NULL DEFAULT 'queued',
        last_attempt INTEGER,
        refreshed_at INTEGER,
        next_refresh INTEGER NOT NULL DEFAULT 0,
        CHECK((kind='video' AND youtube_id IS NOT NULL AND length(youtube_id)=11 AND url IS NULL)
           OR (kind='page' AND youtube_id IS NULL AND url IS NOT NULL))
    )""")
    if columns:
        # Keep the oldest identity, latest explicit rating and first nonempty text.
        seen = {}
        has_memberships = db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='memberships'"
        ).fetchone()
        for row in db.execute("SELECT * FROM items ORDER BY id"):
            key, kind = normalize(row["url"])
            if kind != row["kind"]:
                raise ValueError("Could not migrate link type.")
            if key in seen:
                keep = seen[key]
                db.execute(
                    """UPDATE new_items SET rating=coalesce(?,rating),
                    title=coalesce(nullif(title,''),?), reason=coalesce(nullif(reason,''),?)
                    WHERE id=?""",
                    (row["rating"], row["title"], row["reason"], keep),
                )
                if has_memberships:
                    db.execute(
                        """INSERT OR IGNORE INTO memberships(item_id,group_id)
                        SELECT ?,group_id FROM memberships WHERE item_id=?""",
                        (keep, row["id"]),
                    )
                    db.execute("DELETE FROM memberships WHERE item_id=?", (row["id"],))
                continue
            seen[key] = row["id"]
            db.execute(
                """INSERT INTO new_items
                (id,youtube_id,url,kind,title,reason,source,rating,created)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    row["id"],
                    key if kind == "video" else None,
                    key if kind == "page" else None,
                    kind,
                    row["title"],
                    row["reason"],
                    row["source"],
                    row["rating"],
                    row["created"],
                ),
            )
        db.execute("""UPDATE sqlite_sequence SET seq=MAX(seq,
            (SELECT seq FROM sqlite_sequence WHERE name='items')) WHERE name='new_items'""")
        db.execute("DROP TABLE items")
    db.execute("ALTER TABLE new_items RENAME TO items")
    db.execute("CREATE INDEX refresh_order ON items(next_refresh)")
    db.execute("""CREATE TABLE IF NOT EXISTS memberships (
        item_id INTEGER REFERENCES items ON DELETE CASCADE,
        group_id INTEGER REFERENCES topics ON DELETE CASCADE,
        PRIMARY KEY(item_id,group_id)
    )""")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Migration found invalid topic memberships.")


class Library:
    def __init__(self, path=DEFAULT_DB):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.connect() as db:
            initialize(db)
            catalog.install(db)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def groups(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM topics ORDER BY name")]

    def create_group(self, group: Group):
        with self.connect() as db:
            db.execute("INSERT INTO topics(name) VALUES (?) ON CONFLICT DO NOTHING", (group.name,))
            return dict(db.execute("SELECT * FROM topics WHERE name=?", (group.name,)).fetchone())

    def attach(self, item_id, group_id):
        with self.connect() as db:
            try:
                result = db.execute(
                    "INSERT INTO memberships VALUES (?,?) ON CONFLICT DO NOTHING",
                    (item_id, group_id),
                )
            except sqlite3.IntegrityError:
                raise ValueError("Unknown item or group.") from None
            return {"added": bool(result.rowcount)}

    def add_tags(self, item_id, tags, *, source):
        with self.connect() as db:
            try:
                return {"added": insert_tags(db, item_id, tags, source)}
            except sqlite3.IntegrityError:
                raise ValueError("Unknown item.") from None

    def insert(
        self,
        entries,
        *,
        source,
        rating=None,
        group_id=None,
        tags=None,
        agent=None,
        candidates=None,
        skip_known=False,
    ):
        """Owner imports may re-rate known URLs. Agent duplicates are strict no-ops."""
        results = []
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if (
                group_id is not None
                and not db.execute("SELECT 1 FROM topics WHERE id=?", (group_id,)).fetchone()
            ):
                raise ValueError("Unknown group.")
            policy = catalog.rules(db)
            group = db.execute("SELECT name FROM topics WHERE id=?", (group_id,)).fetchone()
            for index, (raw, title, reason) in enumerate(entries, 1):
                try:
                    key, kind = normalize(raw)
                except ValueError as exc:
                    raise ValueError(f"Link {index}: {exc}") from None
                if source == "agent" and (kind != "video" or rating is not None):
                    raise ValueError("Agents can only recommend unrated YouTube videos.")
                column = "youtube_id" if kind == "video" else "url"
                candidate = candidates[index - 1] if candidates else None
                if candidate:
                    block = catalog.excluded(
                        policy,
                        key,
                        [candidate.channel, candidate.channel_id],
                        [title, reason, group[0] if group else "", *candidate.topics],
                        True,
                    )
                    if block:
                        results.append(
                            {"url": link(key, kind), "inserted": False, "blocked": block}
                        )
                        continue
                result = db.execute(
                    f"""
                    INSERT INTO items({column},kind,title,reason,source,rating,agent,channel_hint,channel_id_hint)
                    VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT({column}) DO NOTHING
                """,
                    (
                        key,
                        kind,
                        title,
                        reason,
                        source,
                        rating,
                        agent,
                        candidate.channel if candidate else None,
                        candidate.channel_id if candidate else None,
                    ),
                )
                added = bool(result.rowcount)
                item_id = db.execute(f"SELECT id FROM items WHERE {column}=?", (key,)).fetchone()[0]
                if added and candidate and candidate.topics:
                    insert_tags(db, item_id, candidate.topics, "agent")
                if not added and skip_known:
                    results.append({"id": item_id, "url": link(key, kind), "inserted": False})
                    continue
                if not added and source == "owner":
                    db.execute("UPDATE items SET rating=? WHERE id=?", (rating, item_id))
                if group_id is not None and (added or source == "owner"):
                    db.execute(
                        "INSERT INTO memberships VALUES (?,?) ON CONFLICT DO NOTHING",
                        (item_id, group_id),
                    )
                if tags and (added or source == "owner"):
                    insert_tags(db, item_id, tags, source)
                results.append({"id": item_id, "url": link(key, kind), "inserted": added})
        return results

    def items(
        self,
        *,
        sample=None,
        group_id=None,
        url=None,
        tag=None,
        filters=None,
        query_text=None,
        limit=None,
        offset=0,
        item_id=None,
        full=True,
    ):
        filters = filters or catalog.Filters()
        group_id = group_id if group_id is not None else filters.group_id
        tag = tag or filters.tag
        conditions, args = catalog.criteria(filters, query_text)
        if item_id is not None:
            conditions.append("id=?")
            args.append(item_id)
        if group_id is not None:
            conditions.append("id IN (SELECT item_id FROM memberships WHERE group_id=?)")
            args.append(group_id)
        if tag is not None:
            conditions.append("id IN (SELECT item_id FROM item_tags WHERE tag_key=?)")
            args.append(tag_name(tag).casefold())
        if url is not None:
            key, kind = normalize(url)
            conditions.append("youtube_id=?" if kind == "video" else "url=?")
            args.append(key)
        if sample is not None:
            conditions.append("(rating IS NOT NULL OR user_comment != '')")
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        projection = (
            "*"
            if full
            else """id,youtube_id,url,kind,title,reason,source,rating,created,
            metadata,metadata_status,last_attempt,refreshed_at,user_comment,status,agent,channel_hint,
            channel_id_hint,corrections,failure,transcript IS NOT NULL AS has_transcript"""
        )
        query = f"SELECT {projection} FROM items" + where + " ORDER BY id DESC"
        if sample is not None:
            # Round-robin across ratings so sparse negative feedback stays visible.
            query = f"""
                SELECT {projection} FROM items JOIN (
                  SELECT id AS sampled_id, row_number() OVER (PARTITION BY rating ORDER BY random()) AS ordinal
                  FROM items {where} ORDER BY ordinal, random() LIMIT ?
                ) picked ON items.id=picked.sampled_id ORDER BY ordinal, random()
            """
            args.append(sample)
        elif limit is not None:
            query += " LIMIT ? OFFSET ?"
            args.extend([limit, offset])
        with self.connect() as db:
            db.execute("BEGIN")
            policy = catalog.rules(db)
            groups = {g["id"]: g["name"] for g in db.execute("SELECT * FROM topics")}
            rows = [dict(row) for row in db.execute(query, args)]
            for row in rows:
                row.pop("ordinal", None)
                row.pop("sampled_id", None)
                row.pop("next_refresh", None)
                row["metadata"] = json.loads(row["metadata"])
                row["corrections"] = json.loads(row["corrections"])
                meta = row["metadata"]
                if row["channel_hint"]:
                    meta["channel"] = meta.get("channel") or row["channel_hint"]
                if row["channel_id_hint"]:
                    meta["channel_id"] = meta.get("channel_id") or row["channel_id_hint"]
                meta.update(row["corrections"])
                if row["youtube_id"]:
                    row["url"] = link(row["youtube_id"], "video")
                row["tags"] = [
                    r[0]
                    for r in db.execute(
                        "SELECT name FROM item_tags WHERE item_id=? ORDER BY tag_key", (row["id"],)
                    )
                ]
                row["groups"] = [
                    r[0]
                    for r in db.execute(
                        "SELECT group_id FROM memberships WHERE item_id=?", (row["id"],)
                    )
                ]
                row["excluded"] = catalog.excluded(
                    policy,
                    row["youtube_id"],
                    [
                        meta.get("channel"),
                        meta.get("channel_id"),
                        row["channel_hint"],
                        row["channel_id_hint"],
                    ],
                    [
                        row["title"],
                        row["reason"],
                        meta.get("title"),
                        *row["tags"],
                        *(meta.get("tags") or []),
                        *(groups[i] for i in row["groups"]),
                    ],
                )
            return rows

    def owner_change(self, sql, args):
        with self.connect() as db:
            if not db.execute(sql, args).rowcount:
                raise ValueError("Entry no longer exists. Refresh the library.")
